import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

test('filterSettings matches keywords and synonyms', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const dark = mod.filterSettings('dark mode', { hideTodo: true, group: null });
	assert.ok(dark.keyword.some((s) => s.id === 'theme'));

	const broken = mod.filterSettings('missing files', { hideTodo: true, group: null });
	assert.ok(broken.keyword.some((s) => s.id === 'hide_broken_links'));

	const sync = mod.filterSettings('writeback rekordbox', { hideTodo: false, group: null });
	assert.ok(sync.keyword.some((s) => s.id === 'auto_sync'));
});

test('settingRowVisible hideTodo drops an unimplemented row and keeps a built one', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	// In-test fixture: the shipped catalog has no todo row (SETSTUB-01).
	const row = {
		id: 'fixture.todo',
		label: 'x',
		group: 'advanced',
		keywords: [],
		title: 'x',
		detail: 'x',
		implemented: false,
		control: { kind: 'boolean' }
	};
	assert.equal(mod.settingRowVisible(row, { hideTodo: true }), false);
	assert.equal(mod.settingRowVisible(row, { hideTodo: false }), true);
	assert.equal(mod.settingRowVisible({ ...row, implemented: true }, { hideTodo: true }), true);
});

test('SETSTUB-01 hideTodo changes nothing on the shipped catalog, which has no todo row', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const all = mod.filterSettings('', { hideTodo: false, group: null });
	const slim = mod.filterSettings('', { hideTodo: true, group: null });
	assert.ok(all.all.length > 30, `control: catalog rows listed (${all.all.length})`);
	assert.deepEqual(
		slim.all.map((s) => s.id),
		all.all.map((s) => s.id)
	);
	assert.ok(all.all.every((s) => s.implemented));
});

test('searching quantize finds the Quantize on new decks setting', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const r = mod.filterSettings('quantize', { hideTodo: true, group: null });
	assert.ok(r.keyword.some((s) => s.id === 'deck_default_quantize'));
});

test('filterSettings appends AI ids without duplicates', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const r = mod.filterSettings('theme', {
		hideTodo: true,
		group: null,
		aiIds: ['theme', 'beat_sync_max', 'nope']
	});
	assert.ok(r.keyword.some((s) => s.id === 'theme'));
	assert.ok(r.aiExtra.some((s) => s.id === 'beat_sync_max'));
	assert.equal(r.all.filter((s) => s.id === 'theme').length, 1, 'theme must not duplicate');
});

test('filterSettings finds DECKUX-02 jog radial waveform setting', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const hits = mod.filterSettings('radial jog waveform', { hideTodo: true, group: null });
	const def = hits.keyword.find((s) => s.id === 'jog_radial_waveform');
	assert.ok(def, 'jog_radial_waveform must be searchable');
	assert.equal(def.implemented, true);
	assert.equal(def.control.kind, 'boolean');
});

test('filterSettings finds pin 862cd3 deck layout settings, implemented via existing controls', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');

	const layout = mod.filterSettings('more less deck layout', { hideTodo: true, group: null });
	const layoutDef = layout.keyword.find((s) => s.id === 'deck_layout');
	assert.ok(layoutDef, 'deck_layout must be searchable by "more less deck layout"');
	assert.equal(layoutDef.implemented, true);
	assert.equal(layoutDef.control.kind, 'enum');

	const animate = layout.keyword.find((s) => s.id === 'deck_layout_animate');
	assert.ok(animate, 'deck_layout_animate must be searchable alongside deck_layout');
	assert.equal(animate.implemented, true);
	assert.equal(animate.control.kind, 'boolean');

	const duration = mod.filterSettings('duration transition', { hideTodo: true, group: null });
	const durationDef = duration.keyword.find((s) => s.id === 'deck_layout_duration_ms');
	assert.ok(durationDef, 'deck_layout_duration_ms must be searchable by "duration transition"');
	assert.equal(durationDef.implemented, true);
	assert.equal(durationDef.control.kind, 'enum');
});

test('perf_tier is searchable under tier and performance', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const tier = mod.filterSettings('tier', { hideTodo: true, group: null });
	assert.ok(tier.keyword.some((s) => s.id === 'perf_tier'));
	const perf = mod.filterSettings('performance', { hideTodo: true, group: 'performance' });
	assert.ok(perf.keyword.some((s) => s.id === 'perf_tier'));
});

test('app_posture is searchable under gig and prep', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const gig = mod.filterSettings('gig', { hideTodo: true, group: null });
	assert.ok(gig.keyword.some((s) => s.id === 'app_posture'));
	const prep = mod.filterSettings('prep', { hideTodo: true, group: null });
	assert.ok(prep.keyword.some((s) => s.id === 'app_posture'));
});

// requirement: CSUI-01
// if CloudSync catalog link rows drift or lose their hrefs then broken
test('filterSettings returns three implemented CloudSync link rows', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	const found = mod.filterSettings('cloudsync', { hideTodo: true, group: 'cloudsync' });
	// The group also holds the Cloud offload credentials row (OFFLOAD-16557), which is not a link.
	const hits = { all: found.all.filter((s) => s.control.kind === 'link') };
	const ids = hits.all.map((s) => s.id);
	assert.deepEqual(ids, ['cloudsync.machines', 'cloudsync.playlist_pins', 'cloudsync.overview']);
	for (const def of hits.all) {
		assert.equal(def.implemented, true);
		assert.equal(def.control.kind, 'link');
	}
	const hrefs = hits.all.map((s) => s.control.href);
	assert.deepEqual(hrefs, [
		'/cloudsync?tab=policies',
		'/cloudsync?tab=pins',
		'/cloudsync?tab=overview'
	]);
	assert.match(hits.all[0].label, /machines & asset policy/);
	assert.match(hits.all[1].label, /playlist pins/);
	assert.match(hits.all[2].label, /fleet overview/);
});

test('keyboard helpers move and toggle booleans', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/keyboard.ts');
	assert.equal(mod.moveSelection(0, 1, 3), 1);
	assert.equal(mod.moveSelection(2, 1, 3), 2);
	assert.equal(mod.moveSelection(2, 1, 3, true), 0);
	assert.equal(mod.booleanKeyAction(' '), 'toggle');
	assert.equal(mod.booleanKeyAction('ArrowRight'), 'on');
	assert.equal(mod.booleanKeyAction('ArrowLeft'), 'off');
	assert.equal(mod.applyBooleanAction(false, 'toggle'), true);
	assert.equal(mod.applyBooleanAction(true, 'off'), false);
});

/** NEWUSER #16209: Settings search for OJ by any of the words a new user tries. */
test('if settings search for oj, assistant, ai or chat misses the OJ row then broken', async () => {
	const mod = await loadTypeScriptModule('src/lib/settings/search.ts');
	for (const query of ['oj', 'OJ', 'assistant', 'ai', 'chat']) {
		const hit = mod.filterSettings(query, { hideTodo: true, group: null, showDev: false });
		assert.ok(
			hit.keyword.some((s) => s.id === 'assistant.oj'),
			`query ${query}`
		);
	}
});
