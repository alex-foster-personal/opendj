// Issue #15312: ignored MIDI port names are persisted and disk-authoritative.
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { after, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://midi-ignored.example.test';
const RECORDING_SINK = fileURLToPath(new URL('./fake-setting-save-errors.mjs', import.meta.url));
let prefs;
let originalFetch;

function installStorage(raw = null) {
	const values = new Map(raw === null ? [] : [['mdt.rb.ui-prefs.v1', raw]]);
	const originalWindow = globalThis.window;
	globalThis.window = {
		localStorage: {
			getItem: (key) => values.get(key) ?? null,
			setItem: (key, value) => values.set(key, value),
			removeItem: (key) => values.delete(key)
		}
	};
	return {
		values,
		restore: () => {
			if (originalWindow === undefined) delete globalThis.window;
			else globalThis.window = originalWindow;
		}
	};
}

function jsonResponse(body = {}) {
	return new Response(
		JSON.stringify({
			key_notation: 'camelot',
			library_hidden_columns: [],
			library_key_filter: [],
			...body
		}),
		{ status: 200, headers: { 'content-type': 'application/json' } }
	);
}

before(async () => {
	prefs = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', { viteApiBase: API_BASE });
	originalFetch = globalThis.fetch;
});

after(() => {
	globalThis.fetch = originalFetch;
	delete globalThis.window;
});

beforeEach(() => {
	prefs.uiPrefs.midi_ignored_ports = [];
	globalThis.fetch = async (input, init) => {
		const url = typeof input === 'string' ? input : input.url;
		const method = init?.method ?? (typeof input === 'object' ? input.method : 'GET');
		if (String(url).includes('/api/v1/ui-prefs') && method === 'PUT') {
			return jsonResponse(
				await (typeof input === 'string' ? new Request(input, init) : input).clone().json()
			);
		}
		return jsonResponse();
	};
});

test('setMidiPortIgnored adds, removes, preserves exact names, and saves the full list', async () => {
	const bodies = [];
	globalThis.fetch = async (input, init) => {
		const request = typeof input === 'string' ? new Request(input, init) : input;
		if (request.method === 'PUT') bodies.push(await request.clone().json());
		return jsonResponse();
	};

	prefs.setMidiPortIgnored(' Port X ', true);
	prefs.setMidiPortIgnored(' Port X ', true);
	await new Promise((resolve) => setTimeout(resolve, 20));
	assert.deepEqual(prefs.uiPrefs.midi_ignored_ports, [' Port X ']);
	assert.deepEqual(bodies, [{ midi_ignored_ports: [' Port X '] }]);

	prefs.setMidiPortIgnored(' Port X ', false);
	await new Promise((resolve) => setTimeout(resolve, 20));
	assert.deepEqual(prefs.uiPrefs.midi_ignored_ports, []);
	assert.deepEqual(bodies.at(-1), { midi_ignored_ports: [] });
});

test('setMidiPortIgnored rejects blank names and non-boolean flags', () => {
	assert.throws(() => prefs.setMidiPortIgnored(' ', true), /non-empty/);
	assert.throws(() => prefs.setMidiPortIgnored('X', 'yes'), /boolean/);
});

test('ignored port list survives localStorage reload and filters invalid stored members', async () => {
	const storage = installStorage(
		JSON.stringify({
			hide_broken_links: false,
			midi_ignored_ports: ['X', 'X', 1, '', ' ', '\t', ' Y ']
		})
	);
	try {
		const reloaded = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', {
			viteApiBase: API_BASE
		});
		assert.deepEqual(reloaded.uiPrefs.midi_ignored_ports, ['X', ' Y ']);
		reloaded.setMidiPortIgnored('Z', true);
		assert.deepEqual(JSON.parse(storage.values.get('mdt.rb.ui-prefs.v1')).midi_ignored_ports, [
			'X',
			' Y ',
			'Z'
		]);
	} finally {
		storage.restore();
	}
});

test('a refused ignored-port save reaches the settings save-error sink', async () => {
	globalThis.__recordedSettingSaveErrors = [];
	const refused = await loadTypeScriptModule('src/lib/rb/prefs.svelte.ts', {
		viteApiBase: API_BASE,
		alias: { '$lib/settings/setting-save-errors': RECORDING_SINK }
	});
	globalThis.fetch = async () =>
		new Response(JSON.stringify({ detail: 'ui-prefs store unavailable' }), { status: 503 });
	refused.setMidiPortIgnored('Refused Port', true);
	await new Promise((resolve) => setTimeout(resolve, 20));
	assert.equal(globalThis.__recordedSettingSaveErrors.length, 1);
	assert.match(
		globalThis.__recordedSettingSaveErrors[0].message,
		/Could not save MIDI ignored port/
	);
});

test('disk hydration clears stale local ignored ports and replaces a different list', async () => {
	prefs.uiPrefs.midi_ignored_ports = ['local-only'];
	globalThis.fetch = async () => jsonResponse({ midi_ignored_ports: [] });
	await prefs.hydrateConfirmPrefsFromDisk();
	assert.deepEqual(prefs.uiPrefs.midi_ignored_ports, []);

	prefs.uiPrefs.midi_ignored_ports = ['stale'];
	globalThis.fetch = async () => jsonResponse({ midi_ignored_ports: ['disk-port', 'disk-port'] });
	await prefs.hydrateConfirmPrefsFromDisk();
	assert.deepEqual(prefs.uiPrefs.midi_ignored_ports, ['disk-port']);
});
