/**
 * Shell command poll: desktop-shell only, apply-update dispatch (issue #2924).
 */
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FAKE_UPDATE_CHANNEL = fileURLToPath(
	new URL('./fake-shell-apply-update.mjs', import.meta.url)
);
const FAKE_REFUSED = fileURLToPath(new URL('./fake-shell-apply-refused.mjs', import.meta.url));

let shellCommands;
let fetchCalls;

function installGlobals({ shell = false } = {}) {
	globalThis.__shellApplyCalls = 0;
	fetchCalls = [];
	const win = {
		location: { pathname: '/' },
		OPENDJ_ENGINE_ORIGIN: shell ? 'http://127.0.0.1:8685' : undefined
	};
	Object.defineProperty(globalThis, 'window', {
		value: win,
		configurable: true,
		writable: true,
		enumerable: true
	});
	let nextPolls = 0;
	globalThis.fetch = async (url, init) => {
		fetchCalls.push({ url, init });
		if (url.endsWith('/api/v1/commands/next?consumer=shell')) {
			nextPolls += 1;
			if (nextPolls > 1) {
				return { ok: true, json: async () => null };
			}
			return {
				ok: true,
				json: async () => ({
					id: 'cmd-apply-1',
					kind: 'shell',
					command: { type: 'apply-update', available_version: '0.1.1' }
				})
			};
		}
		if (url.endsWith('/api/v1/commands/cmd-apply-1/result')) {
			return { ok: true, json: async () => ({ accepted: true }) };
		}
		throw new Error(`unexpected fetch ${url}`);
	};
}

before(async () => {
	shellCommands = await loadTypeScriptModule('src/lib/rb/shell-commands.ts', {
		alias: { '$lib/rb/update-channel': FAKE_UPDATE_CHANNEL }
	});
});

afterEach(() => {
	delete globalThis.window;
	delete globalThis.fetch;
	delete globalThis.__shellApplyCalls;
});

test('installShellCommandPoll is a no-op in browser tabs', () => {
	installGlobals({ shell: false });
	const teardown = shellCommands.installShellCommandPoll();
	teardown();
	assert.equal(fetchCalls.length, 0);
});

test('desktop shell polls apply-update, invokes applyUpdate, and posts result', async () => {
	installGlobals({ shell: true });
	const teardown = shellCommands.installShellCommandPoll();
	await new Promise((resolve) => setTimeout(resolve, 1100));
	teardown();
	assert.ok(fetchCalls.some((call) => call.url.endsWith('/api/v1/commands/next?consumer=shell')));
	assert.equal(globalThis.__shellApplyCalls, 1);
	const resultPost = fetchCalls.find((call) =>
		call.url.endsWith('/api/v1/commands/cmd-apply-1/result')
	);
	assert.ok(resultPost);
	assert.equal(resultPost.init?.method, 'POST');
	assert.deepEqual(JSON.parse(resultPost.init?.body), {
		status: 'succeeded',
		outcome: 'installed'
	});
});

test('applyUpdate refused posts failed result with error text', async () => {
	const mod = await loadTypeScriptModule('src/lib/rb/shell-commands.ts', {
		alias: { '$lib/rb/update-channel': FAKE_REFUSED }
	});
	const body = await mod.dispatchShellCommand({
		id: 'x',
		kind: 'shell',
		command: { type: 'apply-update', available_version: '0.1.1' }
	});
	assert.deepEqual(body, {
		status: 'failed',
		outcome: 'refused',
		error: 'signature mismatch'
	});
});

// ----- INSTALL-40: restart to update from a local build ----------------------
test('install-local-update hands the manifest URL to the shell installer', async () => {
	const calls = [];
	const body = await shellCommands.dispatchShellCommand(
		{
			id: 'y',
			kind: 'shell',
			command: {
				type: 'install-local-update',
				manifest_url: 'http://127.0.0.1:8685/api/v1/app-update/manifest.json'
			}
		},
		{
			applyUpdate: async () => assert.fail('the release apply must not run'),
			installLocalUpdate: async (url) => {
				calls.push(url);
				return { kind: 'refused', reason: 'signature verification failed' };
			}
		}
	);
	assert.deepEqual(calls, ['http://127.0.0.1:8685/api/v1/app-update/manifest.json']);
	assert.deepEqual(body, {
		status: 'failed',
		outcome: 'refused',
		error: 'signature verification failed'
	});
});

test('install-local-update without a manifest URL is refused, nothing installed', async () => {
	const body = await shellCommands.dispatchShellCommand(
		{ id: 'z', kind: 'shell', command: { type: 'install-local-update' } },
		{
			applyUpdate: async () => assert.fail('no install'),
			installLocalUpdate: async () => assert.fail('no install')
		}
	);
	assert.equal(body.status, 'failed');
	assert.match(body.error, /manifest_url/);
});

// ----- window capture (opendj capture still|frames) ---------------------------
const NO_INSTALL = {
	applyUpdate: async () => assert.fail('no install'),
	installLocalUpdate: async () => assert.fail('no install')
};

test('[if] a capture-still command arrives [then] the shell capture gets it and its record is posted as captured', async () => {
	const seen = [];
	const record = {
		kind: 'captured',
		mode: 'still',
		path: '/Users/x/a.png',
		width: 3456,
		height: 2234,
		scale: 2
	};
	const command = { type: 'capture-still', mode: 'still', out_path: '/Users/x/a.png', scale: 2 };
	const body = await shellCommands.dispatchShellCommand(
		{ id: 'c1', kind: 'shell', command },
		{ ...NO_INSTALL, capture: async (request) => (seen.push(request), record) }
	);
	assert.deepEqual(seen, [command]);
	assert.deepEqual(body, { status: 'succeeded', outcome: 'captured', capture: record });
});

test('[if] the main process refuses a capture [then] the result is refused with its reason', async () => {
	const body = await shellCommands.dispatchShellCommand(
		{
			id: 'c2',
			kind: 'shell',
			command: { type: 'capture-frames', mode: 'frames', out_dir: '/etc/x', seconds: 2, fps: 5 }
		},
		{
			...NO_INSTALL,
			capture: async () => ({
				kind: 'refused',
				reason: 'refusing to write outside the home folder'
			})
		}
	);
	assert.deepEqual(body, {
		status: 'failed',
		outcome: 'refused',
		error: 'refusing to write outside the home folder'
	});
});

test('[if] no Electron shell hosts the page [then] a capture is refused, never silently dropped', async () => {
	const body = await shellCommands.dispatchShellCommand(
		{
			id: 'c3',
			kind: 'shell',
			command: { type: 'capture-still', mode: 'still', out_path: '/Users/x/a.png' }
		},
		{ ...NO_INSTALL, capture: () => null }
	);
	assert.equal(body.status, 'failed');
	assert.match(body.error, /Electron app/);
});

test('[if] an sc-browser step is browsed [then] the result carries the window answer (SC-16798)', async () => {
	const seen = [];
	const record = {
		kind: 'browsed',
		op: 'snapshot',
		url: 'https://soundcloud.com/upload',
		controls: []
	};
	const command = { type: 'sc-browser', op: 'snapshot', url: null, selector: null, text: null };
	const body = await shellCommands.dispatchShellCommand(
		{ id: 's1', kind: 'shell', command },
		{ ...NO_INSTALL, soundcloudBrowser: async (request) => (seen.push(request), record) }
	);
	assert.deepEqual(seen, [command]);
	assert.deepEqual(body, { status: 'succeeded', outcome: 'browsed', browser: record });
});

test('[if] the SoundCloud window refuses a step or no Electron shell hosts the page [then] it is refused with a reason', async () => {
	const command = { type: 'sc-browser', op: 'type', selector: '#password', text: 'x' };
	const refusedBody = await shellCommands.dispatchShellCommand(
		{ id: 's2', kind: 'shell', command },
		{
			...NO_INSTALL,
			soundcloudBrowser: async () => ({
				kind: 'refused',
				reason: 'refusing to type into a password field'
			})
		}
	);
	assert.deepEqual(refusedBody, {
		status: 'failed',
		outcome: 'refused',
		error: 'refusing to type into a password field'
	});
	const noShell = await shellCommands.dispatchShellCommand(
		{ id: 's3', kind: 'shell', command },
		{ ...NO_INSTALL, soundcloudBrowser: () => null }
	);
	assert.equal(noShell.status, 'failed');
	assert.match(noShell.error, /Electron app/);
});

test('typed set-notes pad commands use the injected store handler and report applied state', async () => {
	const calls = [];
	const deps = {
		...NO_INSTALL,
		setNotesPad: async (command) => {
			calls.push(command);
			return command.type === 'set-notes-pad-open'
				? { open: command.open, dark: false }
				: { open: true, dark: command.dark };
		}
	};
	assert.deepEqual(
		await shellCommands.dispatchShellCommand(
			{ id: 'pad-open', kind: 'shell', command: { type: 'set-notes-pad-open', open: true } },
			deps
		),
		{ status: 'succeeded', outcome: 'applied', applied: { open: true, dark: false } }
	);
	assert.deepEqual(
		await shellCommands.dispatchShellCommand(
			{ id: 'pad-dark', kind: 'shell', command: { type: 'set-notes-dark-paper', dark: false } },
			deps
		),
		{ status: 'succeeded', outcome: 'applied', applied: { open: true, dark: false } }
	);
	assert.deepEqual(calls, [
		{ type: 'set-notes-pad-open', open: true },
		{ type: 'set-notes-dark-paper', dark: false }
	]);
});

test('typed set-notes pad commands preserve explicit false and true values', async () => {
	const calls = [];
	const body = await shellCommands.dispatchShellCommand(
		{ id: 'pad-bools', kind: 'shell', command: { type: 'set-notes-pad-open', open: false } },
		{
			...NO_INSTALL,
			setNotesPad: async (command) => {
				calls.push(command);
				return { open: false, dark: true };
			}
		}
	);
	assert.deepEqual(body, {
		status: 'succeeded',
		outcome: 'applied',
		applied: { open: false, dark: true }
	});
	const dark = await shellCommands.dispatchShellCommand(
		{ id: 'pad-bools-2', kind: 'shell', command: { type: 'set-notes-dark-paper', dark: true } },
		{
			...NO_INSTALL,
			setNotesPad: async (command) => {
				calls.push(command);
				return { open: false, dark: true };
			}
		}
	);
	assert.deepEqual(dark.applied, { open: false, dark: true });
	assert.deepEqual(calls, [
		{ type: 'set-notes-pad-open', open: false },
		{ type: 'set-notes-dark-paper', dark: true }
	]);
});

test('typed set-notes pad commands reject malformed fields and dependency failures', async () => {
	const noCall = {
		...NO_INSTALL,
		setNotesPad: async () => assert.fail('invalid command reached the pad store')
	};
	for (const command of [
		{ type: 'set-notes-pad-open' },
		{ type: 'set-notes-pad-open', open: 'yes' },
		{ type: 'set-notes-dark-paper', dark: true, extra: true }
	]) {
		const body = await shellCommands.dispatchShellCommand(
			{ id: 'bad', kind: 'shell', command },
			noCall
		);
		assert.equal(body.status, 'failed');
		assert.equal(body.outcome, 'refused');
	}
	const refused = await shellCommands.dispatchShellCommand(
		{ id: 'refused', kind: 'shell', command: { type: 'set-notes-pad-open', open: false } },
		{
			...NO_INSTALL,
			setNotesPad: async () => {
				throw new Error('localStorage denied');
			}
		}
	);
	assert.deepEqual(refused, { status: 'failed', outcome: 'refused', error: 'localStorage denied' });
});
