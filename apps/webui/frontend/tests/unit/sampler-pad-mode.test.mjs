/**
 * requirement: SAMPLER-15649
 *
 * Sampler pad mode (issue #9991): [if] the eight pads do not play slots 1-8 or 9-16 of the active bank with press and release sent as held true and false, the bank, page and volume are not typed commands an agent can send and read back, a lit pad does not follow playing, or the catalog still marks sampler unbuilt [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadRuneModule } from './load-rune-module.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const read = (path) => readFileSync(new URL(`../../src/lib/${path}`, import.meta.url), 'utf8');
const deckSvelte = read('components/rb/Deck.svelte');
const padsSvelte = read('components/rb/deck/SamplerPads.svelte');

const ENTRY = [
	"export * from '$lib/player/sampler/classic-sampler.svelte';",
	"export { applyClassicSamplerCommand } from '$lib/player/sampler/classic-sampler-ipc';"
].join('\n');

let pads;
let guards;
let mirror;
let catalog;

before(async () => {
	pads = await loadTypeScriptModule('src/lib/rb/sampler-pads.ts');
	guards = await loadTypeScriptModule('src/lib/player/sampler/classic-sampler-ipc-guards.ts');
	mirror = await loadTypeScriptModule('src/lib/player/sampler/classic-sampler-mirror.ts');
	catalog = await loadTypeScriptModule('src/lib/rb/pad-mode-catalog.ts');
});

function banksServer() {
	const calls = [];
	let stored = {
		v: 1,
		active_bank: 0,
		banks: Array.from({ length: 4 }, () => Array(16).fill(null))
	};
	stored.banks[1][10] = {
		path: '/b11.wav',
		mode: 'gate',
		gain_db: 0,
		title: 'Horn',
		missing: false
	};
	const fetchFn = async (_url, init) => {
		calls.push(init.method);
		if (init.method === 'PUT') stored = { ...JSON.parse(init.body) };
		return new Response(JSON.stringify(stored), { status: 200 });
	};
	return { calls, fetchFn, stored: () => stored };
}

test('page 0 plays slots 1-8 and page 1 slots 9-16 of the active bank', () => {
	assert.deepEqual(
		mirror.samplerPadAddresses(2, 0).map((a) => [a.bank, a.slot]),
		[0, 1, 2, 3, 4, 5, 6, 7].map((slot) => [2, slot])
	);
	assert.deepEqual(
		mirror.samplerPadAddresses(2, 1).map((a) => a.slot),
		[8, 9, 10, 11, 12, 13, 14, 15]
	);
	assert.equal(pads.samplerPageLabel(0), '1-8');
	assert.equal(pads.samplerPageLabel(1), '9-16');
});

test('a pad is labelled with its slot title, or its number when empty', () => {
	assert.equal(pads.samplerPadLabel(null, { bank: 0, slot: 4 }), '5');
	assert.equal(pads.samplerPadLabel({ title: 'Horn' }, { bank: 0, slot: 4 }), 'Horn');
});

test('press sends held true, release held false; bank, page and volume are typed commands', () => {
	const a = { bank: 1, slot: 10 };
	assert.deepEqual(pads.samplerPadCommand(a, true), {
		type: 'sampler_unit_trigger',
		bank: 1,
		slot: 10,
		held: true
	});
	assert.equal(pads.samplerPadCommand(a, false).held, false);
	assert.deepEqual(pads.samplerBankCommand(3), { type: 'sampler_unit_bank', bank: 3 });
	assert.deepEqual(pads.samplerPageToggleCommand(0), { type: 'sampler_unit_page', page: 1 });
	assert.deepEqual(pads.samplerPageToggleCommand(1), { type: 'sampler_unit_page', page: 0 });
	assert.deepEqual(pads.samplerVolumeCommand(-12), {
		type: 'sampler_unit_master_gain',
		gain_db: -12
	});
	for (const cmd of [
		pads.samplerPadCommand(a, true),
		pads.samplerBankCommand(3),
		pads.samplerPageToggleCommand(0)
	]) {
		assert.deepEqual(guards.parseClassicSamplerCommand(cmd), cmd);
	}
	assert.throws(
		() => guards.parseClassicSamplerCommand({ type: 'sampler_unit_bank', bank: 4 }),
		/bank must be 0..3/
	);
	assert.throws(
		() => guards.parseClassicSamplerCommand({ type: 'sampler_unit_page', page: 2 }),
		/page must be 0/
	);
	assert.throws(
		() => guards.parseClassicSamplerCommand({ type: 'sampler_unit_page', page: 1, bank: 0 }),
		/unexpected fields: bank/
	);
});

test('the pad menu loads the deck track, clears the slot, or sets one of the three modes', () => {
	const a = { bank: 0, slot: 2 };
	const deck = { stable_id: 't9', title: 'Night Drive', duration_ms: 240_000 };
	assert.deepEqual(pads.samplerPadMenuCommand(a, { kind: 'load' }, deck), {
		type: 'sampler_unit_load',
		bank: 0,
		slot: 2,
		stable_id: 't9',
		title: 'Night Drive',
		duration_ms: 240_000
	});
	assert.equal(
		pads.samplerPadMenuCommand(
			a,
			{ kind: 'load' },
			{ stable_id: null, title: null, duration_ms: null }
		),
		null
	);
	assert.deepEqual(pads.samplerPadMenuCommand(a, { kind: 'clear' }, deck), {
		type: 'sampler_unit_load',
		bank: 0,
		slot: 2
	});
	assert.deepEqual(
		pads.SAMPLER_PAD_MODES.map(
			(mode) => pads.samplerPadMenuCommand(a, { kind: 'mode', mode }, deck).mode
		),
		['one_shot', 'loop', 'gate']
	);
});

test('agent parity: bank and page commands set the store the pads read; the bank is saved', async () => {
	const S = await loadRuneModule(ENTRY);
	const server = banksServer();
	S.setClassicSamplerPorts({ fetchFn: server.fetchFn });
	assert.equal(S.classicSampler.page, 0);
	await S.applyClassicSamplerCommand({ type: 'sampler_unit_page', page: 1 });
	assert.equal(S.classicSampler.page, 1);
	assert.deepEqual(server.calls, [], 'a page switch writes nothing');
	await S.applyClassicSamplerCommand({ type: 'sampler_unit_bank', bank: 1 });
	assert.equal(S.classicSampler.unit.active_bank, 1);
	await S.flushClassicBanks();
	assert.deepEqual(server.calls, ['GET', 'PUT']);
	assert.equal(server.stored().active_bank, 1);
});

test('the sampler_unit mirror reports bank, page, gain and the eight pads with playing', () => {
	const unit = {
		active_bank: 1,
		banks: Array.from({ length: 4 }, () => Array(16).fill(null))
	};
	unit.banks[1][10] = { title: 'Horn', mode: 'gate' };
	unit.banks[1][11] = { title: 'Rise', mode: 'loop' };
	const playing = (a) => (a.bank === 1 && a.slot === 10 ? 'playing' : 'free');
	const out = mirror.buildClassicSamplerMirror(
		{ unit, loaded: true, master_gain_db: -6, page: 1 },
		playing
	);
	assert.deepEqual([out.bank, out.page, out.master_gain_db], [1, 1, -6]);
	assert.equal(out.pads.length, 8);
	assert.deepEqual(out.pads[2], {
		slot: 10,
		label: 'B11',
		title: 'Horn',
		mode: 'gate',
		playing: true
	});
	assert.deepEqual(out.pads[3].playing, false);
	assert.deepEqual(out.pads[0], { slot: 8, label: 'B9', title: null, mode: null, playing: false });
	assert.doesNotThrow(() => JSON.stringify(out));
});

test('the bus parses sampler_unit_bank and sampler_unit_page without a deck queue', async () => {
	const ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		await assert.rejects(
			ipc.dispatchPerformanceCommand({ type: 'sampler_unit_page', page: 3 }),
			/page must be 0/
		);
		assert.equal(ipc.performanceCommandQueueScopes({ type: 'sampler_unit_page', page: 1 }), null);
		assert.equal(ipc.performanceCommandQueueScopes({ type: 'sampler_unit_bank', bank: 1 }), null);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('Sampler is a built pad mode and the deck shows SamplerPads for it', () => {
	const entry = catalog.PAD_MODE_CATALOG.find((e) => e.id === 'sampler');
	assert.equal(entry.built, true);
	assert.equal(catalog.padModeMenuLabel(entry), 'Sampler');
	assert.match(
		deckSvelte,
		/padModeFor\(deckId\) === 'sampler'\}\s*<SamplerPads \{deck\} \{pending\} onPress=\{runPerformanceCommandFromUi\} \/>/
	);
	assert.match(padsSvelte, /onpointerdown=\{\(ev\) => down\(pad\.a, pad\.filled, ev\)\}/);
	assert.match(padsSvelte, /onpointerup=\{\(ev\) => up\(pad\.a, pad\.filled, ev\)\}/);
	assert.match(padsSvelte, /class:lit=\{pad\.lit\}/);
	assert.match(padsSvelte, /lit: slot !== null && classicSlotPhase\(a\) === 'playing'/);
});
