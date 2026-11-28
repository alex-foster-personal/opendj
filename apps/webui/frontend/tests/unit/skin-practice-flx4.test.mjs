// requirement: SKINREG-8871
// The FLX4 practice skin is registered as a ui_skin on the manifest's palette.
//
//   if practice-ddj-flx4 is not a parseable ui_skin or has no layout preset then broken
//   if its user-facing label carries a vendor trademark then broken
//   if its theme block does not define every token Green Room defines then a light value leaks in
//   if its theme tokens differ from the manifest's colors then the app and the replica disagree

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const THEME = readFileSync(new URL('../../src/lib/rb/theme.css', import.meta.url), 'utf8');
const MANIFEST = JSON.parse(
	readFileSync(
		new URL('../../../../../data/skins/practice-ddj-flx4/skin.json', import.meta.url),
		'utf8'
	)
);

function tokens(selector) {
	const start = THEME.indexOf(`${selector} {`);
	assert.ok(start >= 0, `${selector} block missing`);
	const body = THEME.slice(start, THEME.indexOf('}', start));
	return new Map(
		[...body.matchAll(/(--rb-[a-z0-9-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()])
	);
}

test('practice-ddj-flx4 is a registered skin with a layout preset and a plain label', async () => {
	const skin = await loadTypeScriptModule('src/lib/rb/ui-skin.ts');
	const layout = await loadTypeScriptModule('src/lib/rb/skin-layout.ts');
	assert.equal(skin.parseUiSkin('practice-ddj-flx4'), 'practice-ddj-flx4');
	assert.equal(layout.libraryLayoutFor('practice-ddj-flx4'), 'crate-desk');
	assert.equal(layout.performanceLayoutFor('practice-ddj-flx4'), 'replica-desk');
	const label = skin.UI_SKIN_LABELS['practice-ddj-flx4'];
	assert.equal(label, 'Practice deck');
	assert.doesNotMatch(label, /pioneer|alphatheta|ddj|flx|rekordbox/i);
	assert.equal(skin.effectiveWaveScheme('light', 'practice-ddj-flx4'), 'dark');
});

test('practice theme block covers every Green Room token and uses the manifest palette', () => {
	const green = tokens("html[data-skin='green-room'] .perf-root");
	const practice = tokens("html[data-skin='practice-ddj-flx4'] .perf-root");
	assert.deepEqual([...practice.keys()].sort(), [...green.keys()].sort());
	const c = MANIFEST.tokens.color;
	assert.equal(practice.get('--rb-panel'), c.panel);
	assert.equal(practice.get('--rb-panel-raised'), c.control);
	assert.equal(practice.get('--rb-text'), c.label);
	assert.equal(practice.get('--rb-text-dim'), c.inert_label);
	assert.equal(practice.get('--rb-accent'), c.accent);
});
