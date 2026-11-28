/**
 * Window capture through the real Electron shell (`opendj capture still|frames`).
 *
 * The whole route, nothing stubbed: an agent's POST to the engine's
 * /api/v1/shell/capture is queued on the shell command bus, the page the shell
 * loaded claims it, the preload bridge hands it to the main process, and the
 * main process captures its own window with webContents.capturePage() and
 * writes the PNG. The test reads the file back from disk.
 *
 * Electron only: a browser tab has no main process to capture with, so under
 * any browser config this file skips itself.
 *
 * Requirements (AGENT capture):
 * - [if] a still is requested inside the shell's home [then] a real PNG of the
 *   window is written there and the status reports its size [else stop]
 * - [if] a still is requested outside the shell's home [then] the capture
 *   fails with the guard's reason and no file appears [else stop]
 * - [if] frames are requested for 1 s at 5 fps [then] five numbered PNGs and a
 *   frames.json manifest appear [else stop]
 */
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

import type {
	ElectronApplication,
	PlaywrightTestArgs,
	PlaywrightTestOptions,
	PlaywrightWorkerArgs,
	PlaywrightWorkerOptions,
	TestType
} from '@playwright/test';

import { expect, SHELL_ENV, test } from './support/shell-test';

/** Under the Electron config the shared `test` carries the shell fixture; say so to the type checker. */
const electronTest = test as unknown as TestType<
	PlaywrightTestArgs & PlaywrightTestOptions & { electronApp: ElectronApplication },
	PlaywrightWorkerArgs & PlaywrightWorkerOptions
>;

const CAPTURE = '/api/v1/shell/capture';
const PNG_MAGIC = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

type CaptureStatus = {
	state: 'pending' | 'claimed' | 'succeeded' | 'failed';
	error: string | null;
	capture: Record<string, unknown> | null;
};

test.skip(process.env[SHELL_ENV] !== 'electron', 'window capture needs the Electron shell');

async function captureAndWait(
	request: import('@playwright/test').APIRequestContext,
	body: Record<string, unknown>
): Promise<CaptureStatus> {
	const accepted = await request.post(CAPTURE, { data: body });
	expect(accepted.status()).toBe(202);
	const { command_id: commandId } = (await accepted.json()) as { command_id: string };
	let current: CaptureStatus = { state: 'pending', error: null, capture: null };
	await expect
		.poll(
			async () => {
				current = (await (await request.get(`${CAPTURE}/${commandId}`)).json()) as CaptureStatus;
				return current.state;
			},
			{ timeout: 30_000, intervals: [250] }
		)
		.toMatch(/succeeded|failed/);
	return current;
}

electronTest(
	'window capture writes real PNGs inside home and refuses outside it',
	async ({ page, electronApp }) => {
		const home = await electronApp.evaluate(({ app }) => app.getPath('home'));
		await page.waitForLoadState('load');

		const still = join(home, 'captures', 'still.png');
		const done = await captureAndWait(page.request, { mode: 'still', out_path: still });
		expect(done.error).toBeNull();
		expect(done.state).toBe('succeeded');
		expect(done.capture?.path).toBe(still);
		expect(Number(done.capture?.width)).toBeGreaterThan(0);
		expect(readFileSync(still).subarray(0, 8).equals(PNG_MAGIC)).toBe(true);

		const outside = '/tmp/odj-capture-e2e-outside.png';
		const refused = await captureAndWait(page.request, { mode: 'still', out_path: outside });
		expect(refused.state).toBe('failed');
		expect(refused.error).toContain('outside the home folder');
		expect(existsSync(outside)).toBe(false);

		const clip = join(home, 'captures', 'clip');
		const frames = await captureAndWait(page.request, {
			mode: 'frames',
			out_dir: clip,
			seconds: 1,
			fps: 5,
			scale: 1
		});
		expect(frames.state).toBe('succeeded');
		expect(frames.capture?.frames).toBe(5);
		expect(readdirSync(clip).sort()).toEqual([
			'frame-00001.png',
			'frame-00002.png',
			'frame-00003.png',
			'frame-00004.png',
			'frame-00005.png',
			'frames.json'
		]);
	}
);
