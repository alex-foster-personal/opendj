// OJ's SoundCloud window policy and step runner (SC-16798).
// if a non-SoundCloud URL loads then broken
// if OJ can type into a password field then broken
// if set_file accepts a path outside home or a non-audio file then broken
// The Electron window itself (soundcloud-window.ts) needs a live shell; see the PR's not-verified list.
// -Claude
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';

import {
	type BrowserSurface,
	SOUNDCLOUD_TRACKS_URL,
	guardUploadPath,
	isSoundcloudUrl,
	parseBrowserRequest,
	runBrowserStep,
	typeScript
} from '../src/soundcloud-browser';

/** A recording surface: our own interface, so the runner's sequencing is checked without Electron. */
class RecordingSurface implements BrowserSurface {
	open_ = false;
	url: string | null = null;
	calls: string[] = [];
	answers: unknown[] = [];
	isOpen(): boolean {
		return this.open_;
	}
	async open(url: string): Promise<void> {
		this.open_ = true;
		this.url = url;
		this.calls.push(`open ${url}`);
	}
	async load(url: string): Promise<void> {
		this.url = url;
		this.calls.push(`load ${url}`);
	}
	currentUrl(): string | null {
		return this.url;
	}
	title(): string | null {
		return 'SoundCloud';
	}
	async exec(script: string): Promise<unknown> {
		this.calls.push(`exec ${script.length}`);
		return this.answers.shift() ?? { ok: true };
	}
	async setFileInput(selector: string, filePath: string): Promise<void> {
		this.calls.push(`file ${selector} ${filePath}`);
	}
	close(): void {
		this.open_ = false;
		this.calls.push('close');
	}
}

function scratchHome(): { home: string; outside: string } {
	const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'odj-sc-')));
	const home = path.join(root, 'home');
	const outside = path.join(root, 'outside');
	fs.mkdirSync(home);
	fs.mkdirSync(outside);
	return { home, outside };
}

test('[if] a URL is not https SoundCloud [then] it is not a SoundCloud URL', () => {
	assert.equal(isSoundcloudUrl('https://soundcloud.com/upload'), true);
	assert.equal(isSoundcloudUrl('https://secure.soundcloud.com/signin'), true);
	assert.equal(isSoundcloudUrl('http://soundcloud.com/'), false);
	assert.equal(isSoundcloudUrl('https://soundcloud.com.evil.example/'), false);
	assert.equal(isSoundcloudUrl('https://accounts.google.com/'), false);
	assert.equal(isSoundcloudUrl('not a url'), false);
});

test('[if] a step names an unknown op, a foreign URL or lacks its field [then] it is refused', () => {
	assert.throws(() => parseBrowserRequest({ op: 'eval', text: 'x' }), /unknown SoundCloud browser op/);
	assert.throws(() => parseBrowserRequest({ op: 'navigate', url: 'https://example.com/' }), /non-SoundCloud/);
	assert.throws(() => parseBrowserRequest({ op: 'click' }), /needs selector/);
	assert.deepEqual(parseBrowserRequest({ op: 'open', url: null }), { op: 'open', url: null });
});

test('[if] an upload path is outside home, missing or not audio [then] it is refused', () => {
	const { home, outside } = scratchHome();
	const good = path.join(home, 'set.wav');
	fs.writeFileSync(good, 'RIFF');
	assert.equal(guardUploadPath(good, home), good);
	const foreign = path.join(outside, 'set.wav');
	fs.writeFileSync(foreign, 'RIFF');
	assert.throws(() => guardUploadPath(foreign, home), /outside the home folder/);
	const link = path.join(home, 'link.wav');
	fs.symlinkSync(foreign, link);
	assert.throws(() => guardUploadPath(link, home), /outside the home folder/);
	const secrets = path.join(home, 'id_rsa');
	fs.writeFileSync(secrets, 'key');
	assert.throws(() => guardUploadPath(secrets, home), /non-audio/);
	assert.throws(() => guardUploadPath(path.join(home, 'gone.wav'), home), /does not exist/);
	assert.throws(() => guardUploadPath('set.wav', home), /absolute/);
});

test('[if] the type script meets a password field [then] it refuses in the page', () => {
	const script = typeScript('#password', 'hunter2');
	assert.match(script, /refusing to type into a password field/);
	assert.match(script, /type === 'password'/);
});

test('[if] set_file runs [then] the window opens the upload page, waits for the input and sets the real file', async () => {
	const { home } = scratchHome();
	const wav = path.join(home, 's1.wav');
	fs.writeFileSync(wav, 'RIFF');
	const surface = new RecordingSurface();
	const outcome = await runBrowserStep(
		surface,
		{ op: 'set_file', url: 'https://soundcloud.com/upload', selector: 'input[type="file"]', path: wav },
		home
	);
	assert.equal(outcome.kind, 'browsed', JSON.stringify(outcome));
	assert.equal(surface.calls.length, 3);
	assert.equal(surface.calls[0], 'open https://soundcloud.com/upload');
	assert.match(surface.calls[1] ?? '', /^exec \d+$/);
	assert.equal(surface.calls[2], `file input[type="file"] ${wav}`);
});

test('[if] a step needs the window and it is closed [then] it is refused, not opened behind OJ', async () => {
	const surface = new RecordingSurface();
	const outcome = await runBrowserStep(surface, { op: 'click', selector: 'button' }, os.tmpdir());
	assert.deepEqual(outcome, { kind: 'refused', reason: 'the SoundCloud window is not open; open it first' });
	assert.deepEqual(surface.calls, []);
});

test('[if] the page refuses a step [then] the outcome is refused with the page reason', async () => {
	const surface = new RecordingSurface();
	await runBrowserStep(surface, { op: 'open', url: null }, os.tmpdir());
	surface.answers.push({ ok: false, reason: 'refusing to type into a password field: the user signs in himself' });
	const outcome = await runBrowserStep(surface, { op: 'type', selector: '#pw', text: 'x' }, os.tmpdir());
	assert.deepEqual(outcome, { kind: 'refused', reason: 'refusing to type into a password field: the user signs in himself' });
});

test('[if] read_tracks runs [then] it goes to /you/tracks and answers the rows', async () => {
	const surface = new RecordingSurface();
	surface.answers.push({ ok: true, rows: [{ title: 'Live set', permalink_url: 'https://soundcloud.com/a/b', playback_count: 3 }] });
	const outcome = await runBrowserStep(surface, { op: 'read_tracks' }, os.tmpdir());
	assert.equal(outcome.kind, 'browsed');
	assert.equal(surface.calls[0], `open ${SOUNDCLOUD_TRACKS_URL}`);
	assert.deepEqual((outcome as Record<string, unknown>).rows, [
		{ title: 'Live set', permalink_url: 'https://soundcloud.com/a/b', playback_count: 3 }
	]);
});
