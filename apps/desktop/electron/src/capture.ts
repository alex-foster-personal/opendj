// Window capture for agents (`opendj capture still|frames`).
//
// The main process saves what the app window shows with Electron's own
// `webContents.capturePage()`: no remote debugging port and no macOS screen
// capture, so it works in a packaged, signed build. The page relays the
// engine's shell command here over the origin-checked bridge; this module
// re-checks every argument, because the main process is the one that writes.
//
// Rules: an output path must be absolute, end in .png (a still) or name a
// missing or empty directory (frames), and sit inside the user's home after
// symlinks are resolved. Nothing is written anywhere else.

import * as fs from 'node:fs';
import * as path from 'node:path';

export const CAPTURE_SCALE_MIN = 0.25;
export const CAPTURE_SCALE_MAX = 4;
export const CAPTURE_SECONDS_MAX = 120;
export const CAPTURE_FPS_MAX = 30;
/** Frames are named frame-00001.png ... beside one manifest. */
export const FRAME_MANIFEST = 'frames.json';

export type CaptureRequest =
	| { mode: 'still'; outPath: string; scale: number | null }
	| { mode: 'frames'; outDir: string; seconds: number; fps: number; scale: number | null };

export type CaptureOutcome =
	| {
			kind: 'captured';
			mode: 'still';
			path: string;
			width: number;
			height: number;
			scale: number;
	  }
	| {
			kind: 'captured';
			mode: 'frames';
			dir: string;
			manifest: string;
			frames: number;
			width: number;
			height: number;
			scale: number;
			fps_requested: number;
			fps_achieved: number;
			seconds: number;
	  }
	| { kind: 'refused'; reason: string };

/** The subset of Electron's NativeImage the capture uses. */
export interface CapturedImage {
	isEmpty(): boolean;
	getSize(): { width: number; height: number };
	resize(options: { width: number; height: number; quality: 'good' }): CapturedImage;
	toPNG(): Buffer;
}

/** The window being captured: its page and its content size in points. */
export interface CaptureTarget {
	capturePage(): Promise<CapturedImage>;
	contentSize(): { width: number; height: number };
}

// ----- argument checks ------------------------------------------------------

function finiteNumber(raw: unknown, name: string): number {
	if (typeof raw !== 'number' || !Number.isFinite(raw)) throw new Error(`${name} must be a finite number`);
	return raw;
}

function parseScale(raw: unknown): number | null {
	if (raw === undefined || raw === null) return null;
	const scale = finiteNumber(raw, 'scale');
	if (scale < CAPTURE_SCALE_MIN || scale > CAPTURE_SCALE_MAX) {
		throw new Error(`scale must be between ${CAPTURE_SCALE_MIN} and ${CAPTURE_SCALE_MAX}, got ${scale}`);
	}
	return scale;
}

function requiredString(raw: unknown, name: string): string {
	if (typeof raw !== 'string' || raw.trim() === '') throw new Error(`${name} must be a non-empty path`);
	return raw;
}

/** The capture request the bridge received, checked; throws with the reason otherwise. */
export function parseCaptureRequest(raw: unknown): CaptureRequest {
	if (raw === null || typeof raw !== 'object') throw new Error('capture request must be an object');
	const body = raw as Record<string, unknown>;
	const scale = parseScale(body.scale);
	if (body.mode === 'still') {
		const outPath = requiredString(body.out_path, 'out_path');
		if (path.extname(outPath).toLowerCase() !== '.png') throw new Error(`out_path must end in .png, got ${outPath}`);
		return { mode: 'still', outPath, scale };
	}
	if (body.mode === 'frames') {
		const outDir = requiredString(body.out_dir, 'out_dir');
		const seconds = finiteNumber(body.seconds, 'seconds');
		if (seconds <= 0 || seconds > CAPTURE_SECONDS_MAX) {
			throw new Error(`seconds must be more than 0 and at most ${CAPTURE_SECONDS_MAX}, got ${seconds}`);
		}
		const fps = finiteNumber(body.fps, 'fps');
		if (!Number.isInteger(fps) || fps < 1 || fps > CAPTURE_FPS_MAX) {
			throw new Error(`fps must be a whole number from 1 to ${CAPTURE_FPS_MAX}, got ${fps}`);
		}
		return { mode: 'frames', outDir, seconds, fps, scale };
	}
	throw new Error(`capture mode must be still or frames, got ${String(body.mode)}`);
}

// ----- path guard -------------------------------------------------------------

function nearestExistingAncestor(target: string): string {
	let current = target;
	while (!fs.existsSync(current)) {
		const parent = path.dirname(current);
		if (parent === current) return current;
		current = parent;
	}
	return current;
}

function inside(root: string, candidate: string): boolean {
	const relative = path.relative(root, candidate);
	return relative !== '' && !relative.startsWith('..') && !path.isAbsolute(relative);
}

/**
 * The absolute output path when it lies inside `home`, symlinks resolved.
 * Throws for a relative path, a path outside home, or one whose existing
 * part is a symlink that leads out of home.
 */
export function guardOutputPath(target: string, home: string): string {
	if (!path.isAbsolute(target)) throw new Error(`output path must be absolute, got ${target}`);
	const resolved = path.resolve(target);
	const realHome = fs.realpathSync(home);
	if (!inside(path.resolve(home), resolved) && !inside(realHome, resolved)) {
		throw new Error(`refusing to write outside the home folder ${home}: ${resolved}`);
	}
	const existing = nearestExistingAncestor(resolved);
	const realExisting = fs.realpathSync(existing);
	const realTarget = path.join(realExisting, path.relative(existing, resolved));
	if (!inside(realHome, realTarget)) {
		throw new Error(`refusing to write outside the home folder ${home}: ${resolved} resolves to ${realTarget}`);
	}
	return resolved;
}

/** A still may replace an earlier PNG file, never a directory or a link. */
function prepareStillPath(outPath: string): void {
	const stat = fs.lstatSync(outPath, { throwIfNoEntry: false });
	if (stat !== undefined && !stat.isFile()) throw new Error(`${outPath} exists and is not a plain file`);
	fs.mkdirSync(path.dirname(outPath), { recursive: true });
}

/** Frames go into a new or empty directory, so no earlier file is overwritten. */
function prepareFramesDir(outDir: string): void {
	const stat = fs.lstatSync(outDir, { throwIfNoEntry: false });
	if (stat !== undefined) {
		if (!stat.isDirectory()) throw new Error(`${outDir} exists and is not a directory`);
		if (fs.readdirSync(outDir).length > 0) throw new Error(`${outDir} is not empty`);
	}
	fs.mkdirSync(outDir, { recursive: true });
}

export function frameFileName(index: number): string {
	return `frame-${String(index + 1).padStart(5, '0')}.png`;
}

// ----- capture ----------------------------------------------------------------

/** The image at the requested scale (points times scale), or as captured when none was asked. */
export function scaledSize(
	content: { width: number; height: number },
	captured: { width: number; height: number },
	scale: number | null
): { width: number; height: number; scale: number } {
	if (content.width <= 0 || content.height <= 0) throw new Error('the window has no content area to capture');
	if (scale === null) {
		return { width: captured.width, height: captured.height, scale: round3(captured.width / content.width) };
	}
	return { width: Math.round(content.width * scale), height: Math.round(content.height * scale), scale };
}

function round3(value: number): number {
	return Math.round(value * 1000) / 1000;
}

async function grab(target: CaptureTarget, scale: number | null): Promise<{ png: Buffer; width: number; height: number; scale: number }> {
	const image = await target.capturePage();
	if (image.isEmpty()) throw new Error('the window returned an empty image (hidden or not painted yet)');
	const size = scaledSize(target.contentSize(), image.getSize(), scale);
	const captured = image.getSize();
	const final = size.width === captured.width && size.height === captured.height
		? image
		: image.resize({ width: size.width, height: size.height, quality: 'good' });
	return { png: final.toPNG(), width: size.width, height: size.height, scale: size.scale };
}

function sleep(ms: number): Promise<void> {
	return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Run a checked request against the window; every failure comes back as a refusal with its reason. */
export async function runCapture(target: CaptureTarget, raw: unknown, home: string): Promise<CaptureOutcome> {
	try {
		const request = parseCaptureRequest(raw);
		if (request.mode === 'still') {
			const outPath = guardOutputPath(request.outPath, home);
			prepareStillPath(outPath);
			const shot = await grab(target, request.scale);
			fs.writeFileSync(outPath, shot.png);
			return { kind: 'captured', mode: 'still', path: outPath, width: shot.width, height: shot.height, scale: shot.scale };
		}
		const outDir = guardOutputPath(request.outDir, home);
		prepareFramesDir(outDir);
		const total = Math.max(1, Math.round(request.seconds * request.fps));
		const intervalMs = 1000 / request.fps;
		const started = Date.now();
		const frames: { file: string; t_ms: number }[] = [];
		let size = { width: 0, height: 0, scale: 0 };
		for (let index = 0; index < total; index += 1) {
			const wait = started + index * intervalMs - Date.now();
			if (wait > 0) await sleep(wait);
			const tMs = Date.now() - started;
			const shot = await grab(target, request.scale);
			size = shot;
			const file = frameFileName(index);
			await fs.promises.writeFile(path.join(outDir, file), shot.png);
			frames.push({ file, t_ms: tMs });
		}
		const elapsedS = Math.max((Date.now() - started) / 1000, 1 / request.fps);
		const fpsAchieved = round3(frames.length / elapsedS);
		const manifest = path.join(outDir, FRAME_MANIFEST);
		fs.writeFileSync(
			manifest,
			JSON.stringify(
				{ fps_requested: request.fps, fps_achieved: fpsAchieved, seconds: round3(elapsedS), width: size.width, height: size.height, scale: size.scale, frames },
				null,
				2
			) + '\n'
		);
		return {
			kind: 'captured',
			mode: 'frames',
			dir: outDir,
			manifest,
			frames: frames.length,
			width: size.width,
			height: size.height,
			scale: size.scale,
			fps_requested: request.fps,
			fps_achieved: fpsAchieved,
			seconds: round3(elapsedS)
		};
	} catch (error) {
		return { kind: 'refused', reason: error instanceof Error ? error.message : String(error) };
	}
}
