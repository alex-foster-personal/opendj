// OJ's built-in SoundCloud browser (SC-16798, private-path-redacted).
//
// The engine orders one step at a time over the shell command bus; the page relays it
// here over the origin-checked bridge. This file is the policy and the step runner,
// free of Electron so node:test covers it; soundcloud-window.ts is the Electron surface.
//
// Rules the main process enforces whatever the engine sends:
// - Only https SoundCloud hosts load (soundcloud.com and its subdomains, sign-in
//   included). Anything else is refused, never opened.
// - OJ never types into a password field and a snapshot never carries a field's value,
//   so OJ can neither enter nor read the user's password. The user signs in himself.
// - A file goes into a page only from `set_file`, which the engine sends with the joined
//   recording it resolved; the path must be an existing audio file inside the home folder.

import * as fs from 'node:fs';
import * as path from 'node:path';

export const SOUNDCLOUD_PARTITION = 'persist:soundcloud';
export const SOUNDCLOUD_HOME = 'https://soundcloud.com/';
export const SOUNDCLOUD_TRACKS_URL = 'https://soundcloud.com/you/tracks';
/** The most controls one snapshot hands to OJ. */
export const SNAPSHOT_MAX_CONTROLS = 150;
/** How long a step waits for a selector to appear in SoundCloud's single-page app. */
export const SELECTOR_WAIT_MS = 15_000;
export const UPLOAD_AUDIO_SUFFIXES: readonly string[] = ['.wav', '.flac', '.mp3', '.aac', '.aiff', '.ogg'];

export type BrowserRequest =
	| { op: 'open'; url: string | null }
	| { op: 'navigate'; url: string }
	| { op: 'snapshot' }
	| { op: 'click'; selector: string }
	| { op: 'type'; selector: string; text: string }
	| { op: 'set_file'; url: string; selector: string; path: string }
	| { op: 'read_tracks' }
	| { op: 'close' };

export type BrowserOutcome =
	| ({ kind: 'browsed'; op: BrowserRequest['op']; url: string | null; title: string | null } & Record<string, unknown>)
	| { kind: 'refused'; reason: string };

/** True for an https URL on soundcloud.com or one of its subdomains. */
export function isSoundcloudUrl(raw: string): boolean {
	let url: URL;
	try {
		url = new URL(raw);
	} catch {
		return false;
	}
	const host = url.hostname.toLowerCase();
	return url.protocol === 'https:' && (host === 'soundcloud.com' || host.endsWith('.soundcloud.com'));
}

function text(raw: Record<string, unknown>, key: string): string {
	const value = raw[key];
	if (typeof value !== 'string' || value === '') throw new Error(`${String(raw.op)} needs ${key}`);
	return value;
}

function soundcloudUrl(raw: Record<string, unknown>, key: string): string {
	const url = text(raw, key);
	if (!isSoundcloudUrl(url)) throw new Error(`refusing a non-SoundCloud URL: ${url}`);
	return url;
}

/** The step the engine asked for, checked; throws a plain reason on anything else. */
export function parseBrowserRequest(raw: unknown): BrowserRequest {
	if (raw === null || typeof raw !== 'object') throw new Error('a SoundCloud browser step must be an object');
	const r = raw as Record<string, unknown>;
	switch (r.op) {
		case 'open':
			return { op: 'open', url: r.url === null || r.url === undefined ? null : soundcloudUrl(r, 'url') };
		case 'navigate':
			return { op: 'navigate', url: soundcloudUrl(r, 'url') };
		case 'snapshot':
		case 'read_tracks':
		case 'close':
			return { op: r.op };
		case 'click':
			return { op: 'click', selector: text(r, 'selector') };
		case 'type':
			if (typeof r.text !== 'string') throw new Error('type needs text');
			return { op: 'type', selector: text(r, 'selector'), text: r.text };
		case 'set_file':
			return { op: 'set_file', url: soundcloudUrl(r, 'url'), selector: text(r, 'selector'), path: text(r, 'path') };
		default:
			throw new Error(`unknown SoundCloud browser op: ${String(r.op)}`);
	}
}

/** The real path of an existing audio file inside `home`; throws a reason otherwise. */
export function guardUploadPath(requested: string, home: string): string {
	if (!path.isAbsolute(requested)) throw new Error(`upload path must be absolute: ${requested}`);
	let real: string;
	try {
		real = fs.realpathSync(requested);
	} catch {
		throw new Error(`upload file does not exist: ${requested}`);
	}
	const realHome = fs.realpathSync(home);
	if (real !== realHome && !real.startsWith(realHome + path.sep)) {
		throw new Error(`refusing to upload a file outside the home folder: ${real}`);
	}
	if (!fs.statSync(real).isFile()) throw new Error(`upload path is not a file: ${real}`);
	if (!UPLOAD_AUDIO_SUFFIXES.includes(path.extname(real).toLowerCase())) {
		throw new Error(`refusing a non-audio upload: ${real}`);
	}
	return real;
}

// ----- page scripts (run in the SoundCloud page; they return JSON-safe data) -----------

/** Waits for `selector`, then runs `body` with `el` bound; answers {ok, reason?, ...}. */
function withElement(selector: string, body: string): string {
	return `(async () => {
	const selector = ${JSON.stringify(selector)};
	const deadline = Date.now() + ${SELECTOR_WAIT_MS};
	let el = document.querySelector(selector);
	while (el === null && Date.now() < deadline) {
		await new Promise((r) => setTimeout(r, 200));
		el = document.querySelector(selector);
	}
	if (el === null) return { ok: false, reason: 'no element matches ' + selector };
	const isPassword = (node) =>
		node instanceof HTMLInputElement &&
		(node.type === 'password' || /password/i.test(node.autocomplete || '') || /pass/i.test(node.name || ''));
	${body}
})()`;
}

export function clickScript(selector: string): string {
	return withElement(selector, `el.scrollIntoView({ block: 'center' }); el.click(); return { ok: true };`);
}

export function typeScript(selector: string, value: string): string {
	return withElement(
		selector,
		`if (isPassword(el)) return { ok: false, reason: 'refusing to type into a password field: the user signs in himself' };
	const value = ${JSON.stringify(value)};
	el.focus();
	if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
		const proto = el instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
		Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
	} else if (el.isContentEditable) {
		el.textContent = value;
	} else {
		return { ok: false, reason: 'not a text field: ' + selector };
	}
	el.dispatchEvent(new Event('input', { bubbles: true }));
	el.dispatchEvent(new Event('change', { bubbles: true }));
	return { ok: true };`
	);
}

export function waitForScript(selector: string): string {
	return withElement(selector, `return { ok: true };`);
}

/** Visible controls with a selector OJ can send back; never a field's value. */
export const SNAPSHOT_SCRIPT = `(() => {
	const nodes = document.querySelectorAll('a[href], button, input, textarea, select, [role="button"], [contenteditable="true"]');
	const esc = (s) => (window.CSS && CSS.escape ? CSS.escape(s) : s.replace(/[^a-zA-Z0-9_-]/g, '\\\\$&'));
	const selectorFor = (el) => {
		if (el.id) return '#' + esc(el.id);
		for (const attr of ['data-testid', 'name', 'aria-label']) {
			const v = el.getAttribute(attr);
			if (v) return el.tagName.toLowerCase() + '[' + attr + '="' + v.replace(/"/g, '\\\\"') + '"]';
		}
		const parts = [];
		let node = el;
		while (node && node.nodeType === 1 && parts.length < 6) {
			const parent = node.parentElement;
			const same = parent ? Array.from(parent.children).filter((c) => c.tagName === node.tagName) : [];
			const nth = same.length > 1 ? ':nth-of-type(' + (same.indexOf(node) + 1) + ')' : '';
			parts.unshift(node.tagName.toLowerCase() + nth);
			if (parent && parent.id) { parts.unshift('#' + esc(parent.id)); break; }
			node = parent;
		}
		return parts.join(' > ');
	};
	const controls = [];
	for (const el of nodes) {
		const box = el.getBoundingClientRect();
		const isFile = el instanceof HTMLInputElement && el.type === 'file';
		if (!isFile && (box.width === 0 || box.height === 0)) continue;
		const label = (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || el.innerText || '').trim().slice(0, 80);
		controls.push({
			selector: selectorFor(el),
			tag: el.tagName.toLowerCase(),
			type: el instanceof HTMLInputElement ? el.type : null,
			label,
			href: el instanceof HTMLAnchorElement ? el.href : null,
			disabled: el.disabled === true
		});
		if (controls.length >= ${SNAPSHOT_MAX_CONTROLS}) break;
	}
	const signedIn = document.querySelector('.header__userNavUsernameButton, a[href="/you/library"]') !== null;
	return { controls, signed_in: signedIn, truncated: controls.length >= ${SNAPSHOT_MAX_CONTROLS} };
})()`;

/** The user's own tracks from /you/tracks: title, link, plays. Markup is SoundCloud's; unverified until live. */
export const READ_TRACKS_SCRIPT = `(async () => {
	const deadline = Date.now() + ${SELECTOR_WAIT_MS};
	const items = () => document.querySelectorAll('.soundList__item, .trackList__item');
	while (items().length === 0 && Date.now() < deadline) await new Promise((r) => setTimeout(r, 300));
	const number = (s) => { const m = (s || '').replace(/[,.\\s]/g, '').match(/\\d+/); return m ? Number(m[0]) : null; };
	const rows = [];
	for (const item of items()) {
		const link = item.querySelector('a.soundTitle__title, a.trackItem__trackTitle');
		if (!link) continue;
		const plays = item.querySelector('.sc-ministats-plays');
		rows.push({
			title: link.innerText.trim(),
			permalink_url: link.href,
			playback_count: plays ? number(plays.getAttribute('title') || plays.innerText) : null,
			private: item.querySelector('.sc-label-private, .soundTitle__private') !== null
		});
	}
	return { ok: rows.length > 0 || items().length === 0, rows };
})()`;

// ----- the runner -----------------------------------------------------------------------

/** What the runner needs from the SoundCloud window (soundcloud-window.ts in production). */
export interface BrowserSurface {
	isOpen(): boolean;
	open(url: string): Promise<void>;
	load(url: string): Promise<void>;
	currentUrl(): string | null;
	title(): string | null;
	exec(script: string): Promise<unknown>;
	setFileInput(selector: string, filePath: string): Promise<void>;
	close(): void;
}

type ScriptAnswer = { ok?: unknown; reason?: unknown } & Record<string, unknown>;

async function execChecked(surface: BrowserSurface, script: string): Promise<ScriptAnswer> {
	const answer = (await surface.exec(script)) as ScriptAnswer | null;
	if (answer === null || typeof answer !== 'object') throw new Error('the page gave no answer');
	if (answer.ok === false) throw new Error(typeof answer.reason === 'string' ? answer.reason : 'the page refused');
	return answer;
}

async function ensureAt(surface: BrowserSurface, url: string): Promise<void> {
	if (!surface.isOpen()) await surface.open(url);
	else if (surface.currentUrl() !== url) await surface.load(url);
}

async function step(surface: BrowserSurface, request: BrowserRequest, home: string): Promise<Record<string, unknown>> {
	const needOpen = (): void => {
		if (!surface.isOpen()) throw new Error('the SoundCloud window is not open; open it first');
	};
	switch (request.op) {
		case 'open':
			if (surface.isOpen()) {
				if (request.url !== null) await surface.load(request.url);
			} else {
				await surface.open(request.url ?? SOUNDCLOUD_HOME);
			}
			return {};
		case 'navigate':
			await ensureAt(surface, request.url);
			return {};
		case 'snapshot':
			needOpen();
			return await execChecked(surface, SNAPSHOT_SCRIPT);
		case 'click':
			needOpen();
			await execChecked(surface, clickScript(request.selector));
			return { selector: request.selector };
		case 'type':
			needOpen();
			await execChecked(surface, typeScript(request.selector, request.text));
			return { selector: request.selector, chars: request.text.length };
		case 'set_file': {
			const real = guardUploadPath(request.path, home);
			await ensureAt(surface, request.url);
			await execChecked(surface, waitForScript(request.selector));
			await surface.setFileInput(request.selector, real);
			return { selector: request.selector, path: real };
		}
		case 'read_tracks': {
			await ensureAt(surface, SOUNDCLOUD_TRACKS_URL);
			const answer = await execChecked(surface, READ_TRACKS_SCRIPT);
			return { rows: answer.rows };
		}
		case 'close':
			surface.close();
			return {};
		default: {
			const unhandled: never = request;
			throw new Error(`Unhandled: ${JSON.stringify(unhandled)}`);
		}
	}
}

/** Run one checked step; every failure is a refusal with its reason, never a throw. */
export async function runBrowserStep(surface: BrowserSurface, raw: unknown, home: string): Promise<BrowserOutcome> {
	let request: BrowserRequest;
	try {
		request = parseBrowserRequest(raw);
	} catch (error) {
		return { kind: 'refused', reason: error instanceof Error ? error.message : String(error) };
	}
	try {
		const extra = await step(surface, request, home);
		const open = surface.isOpen();
		return {
			kind: 'browsed',
			op: request.op,
			url: open ? surface.currentUrl() : null,
			title: open ? surface.title() : null,
			...extra
		};
	} catch (error) {
		return { kind: 'refused', reason: error instanceof Error ? error.message : String(error) };
	}
}
