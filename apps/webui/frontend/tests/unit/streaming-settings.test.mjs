// NOWP-16433 (issue #15401): Settings > Performance > Streaming.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const FRONTEND = fileURLToPath(new URL('../..', import.meta.url));
const source = (rel) => readFileSync(join(FRONTEND, rel), 'utf8');

const SAVED = {
	file_path: '/tmp/now-playing.txt',
	obs_url: 'ws://127.0.0.1:4455',
	obs_input_name: 'Now Playing',
	password_set: true
};

let streaming;
let catalog;
let screens;
let ssr;

before(async () => {
	streaming = await loadTypeScriptModule('src/lib/settings/streaming.ts');
	catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	screens = await loadTypeScriptModule('src/lib/settings/customise-screens.ts');
	ssr = await loadSvelteSsrModule(
		[
			"export { default as StreamingSettings } from '$lib/components/settings/StreamingSettings.svelte';",
			"export { render } from 'svelte/server';"
		].join('\n')
	);
});

test('[if] the section renders Copy enabled or the saved fields before the config and URL load [then] broken.', () => {
	const { body } = ssr.render(ssr.StreamingSettings, { props: { label: 'Streaming' } });
	assert.match(body, /data-testid="streaming-settings"/);
	assert.match(body, /aria-label="Streaming"/);
	assert.match(body, /data-testid="streaming-overlay-url"[^>]*value=""/);
	assert.match(body, /<button[^>]*data-testid="streaming-overlay-copy"[^>]*disabled/);
	assert.match(body, />\s*Copy\s*</);
	assert.doesNotMatch(body, /streaming-save|streaming-file-path|streaming-obs-password/);
	assert.doesNotMatch(body, /role="alert"/);
});

test('[if] overlayUrl does not use the engine advertised host and port [then] broken.', () => {
	assert.equal(
		streaming.overlayUrl({ ui_url: 'http://opendj.localhost:8123/' }),
		'http://opendj.localhost:8123/api/v1/overlay/now-playing?style=bar'
	);
});

test('[if] Copy does not write the overlay URL to the clipboard [then] broken.', async () => {
	const written = [];
	const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
	Object.defineProperty(globalThis, 'navigator', {
		configurable: true,
		value: { clipboard: { writeText: async (text) => void written.push(text) } }
	});
	try {
		const url = streaming.overlayUrl({ ui_url: 'http://opendj.localhost:8123/' });
		await streaming.copyOverlayUrl(url);
		assert.deepEqual(written, [url]);
	} finally {
		if (original) Object.defineProperty(globalThis, 'navigator', original);
		else delete globalThis.navigator;
	}
	assert.match(
		source('src/lib/components/settings/StreamingSettings.svelte'),
		/copyOverlayUrl\(url\)/
	);
});

test('[if] editing only obs_input_name sends any other key [then] broken.', () => {
	const form = { ...streaming.formFromConfig(SAVED), obs_input_name: 'NP Text' };
	assert.deepEqual(streaming.changedFields(SAVED, form, false), { obs_input_name: 'NP Text' });
	assert.deepEqual(streaming.changedFields(SAVED, streaming.formFromConfig(SAVED), false), {});
	const cleared = { ...streaming.formFromConfig(SAVED), file_path: '  ' };
	assert.deepEqual(streaming.changedFields(SAVED, cleared, false), { file_path: null });
});

test('[if] Save sends more than one PUT, or a body other than the changed fields [then] broken.', () => {
	const svelte = source('src/lib/components/settings/StreamingSettings.svelte');
	assert.equal(svelte.match(/putStreamingConfig\(/g)?.length, 1);
	assert.match(svelte, /putStreamingConfig\(changes\)/);
});

test('[if] a stored password is shown, or the placeholder hides that one is saved [then] broken.', () => {
	assert.equal(streaming.formFromConfig(SAVED).password, '');
	assert.match(streaming.passwordPlaceholder(SAVED), /Saved/);
	assert.equal(streaming.passwordPlaceholder({ ...SAVED, password_set: false }), 'No password');
	const typed = { ...streaming.formFromConfig(SAVED), password: 'n3w' };
	assert.deepEqual(streaming.changedFields(SAVED, typed, false), { password: 'n3w' });
});

test('[if] Clear password does not send password: null [then] broken.', () => {
	assert.deepEqual(streaming.changedFields(SAVED, streaming.formFromConfig(SAVED), true), {
		password: null
	});
});

test('[if] the catalog has no Performance streaming row or SETTINGS_ONLY does not name it [then] broken.', () => {
	const row = catalog.SETTINGS_CATALOG.find((d) => d.id === 'streaming');
	assert.ok(row, 'streaming row missing');
	assert.equal(row.group, 'performance');
	assert.deepEqual(row.control, { kind: 'streaming' });
	assert.ok(
		screens.SETTINGS_ONLY.some((r) => r.id === 'streaming'),
		'streaming must sit in SETTINGS_ONLY'
	);
});

test('[if] SettingsOverlay has no streaming branch [then] broken.', () => {
	const overlay = source('src/lib/components/settings/SettingsOverlay.svelte');
	assert.match(overlay, /def\.control\.kind === 'streaming'/);
	assert.match(overlay, /import\('\.\/StreamingSettings\.svelte'\)/);
});

test('[if] the section reads anything an agent cannot read over HTTP [then] broken.', () => {
	const api = source('src/lib/settings/streaming-api.ts');
	assert.match(api, /api\.GET\('\/api\/v1\/now-playing\/config'\)/);
	assert.match(api, /api\.PUT\('\/api\/v1\/now-playing\/config'/);
	assert.match(api, /export \{ getUiUrl \} from '\$lib\/api'/);
	assert.match(source('src/lib/api.ts'), /api\.GET\('\/api\/v1\/ui-url'\)/);
});
