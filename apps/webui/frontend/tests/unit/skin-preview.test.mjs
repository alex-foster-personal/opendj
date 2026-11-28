// requirement: CHROME-15759
// [if] a skin is previewed [then] its tokens apply without touching the saved skin and restore puts the saved one back, [else stop].
// [if] warmAll runs twice or one warm rejects [then] each skin is warmed exactly once and the rest still warm, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let P;
let skin;
before(async () => {
	P = await loadTypeScriptModule('src/lib/rb/skin-preview.ts');
	skin = await loadTypeScriptModule('src/lib/rb/ui-skin.ts');
});

test('preview applies without changing the saved skin; restore re-applies it', () => {
	let saved = 'mono-dev';
	const applied = [];
	const p = P.createSkinPreview({
		saved: () => saved,
		apply: (s) => applied.push(s),
		warm: async () => {}
	});
	p.preview('light');
	assert.deepEqual(applied, ['light']);
	assert.equal(saved, 'mono-dev');
	p.restore();
	assert.deepEqual(applied, ['light', 'mono-dev']);
});

test('warmAll twice warms each skin choice exactly once', async () => {
	const calls = [];
	const p = P.createSkinPreview({
		saved: () => 'mono-dev',
		apply: () => {},
		warm: async (s) => void calls.push(s)
	});
	await p.warmAll();
	await p.warmAll();
	assert.deepEqual([...calls].sort(), [...skin.UI_SKIN_CHOICES].sort());
});

test('a rejected warm still resolves, warms the others, and the skin still previews', async () => {
	const calls = [];
	const applied = [];
	const p = P.createSkinPreview({
		saved: () => 'mono-dev',
		apply: (s) => applied.push(s),
		warm: async (s) => {
			calls.push(s);
			if (s === 'light') throw new Error('warm failed');
		}
	});
	await p.warmAll();
	assert.deepEqual([...calls].sort(), [...skin.UI_SKIN_CHOICES].sort());
	p.preview('light');
	assert.deepEqual(applied, ['light']);
});

test('the default apply sets data-skin on the document root', () => {
	globalThis.document = { documentElement: { dataset: {} } };
	try {
		const p = P.createSkinPreview({ saved: () => 'mono-dev', warm: async () => {} });
		p.preview('light');
		assert.equal(globalThis.document.documentElement.dataset.skin, 'light');
		p.restore();
		assert.equal(globalThis.document.documentElement.dataset.skin, 'mono-dev');
	} finally {
		delete globalThis.document;
	}
});
