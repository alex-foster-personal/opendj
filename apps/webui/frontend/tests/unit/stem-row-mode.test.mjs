// requirement: STEMPERF-11755
/**
 * Deck stem row MUTE / SOLO mode (src/lib/rb/stem-row-mode.ts).
 *
 * Regression lines:
 * - [if] MUTE mode click is not stem_mute or Shift+click is not non-exclusive stem_solo
 *   [then] legacy behaviour is broken, [else stop].
 * - [if] SOLO mode plain click does not exclusive-solo or clear the only solo on repeat
 *   [then] rekordbox-style SOLO is broken, [else stop].
 * - [if] roformer2 DRUMS returns a command [then] inert chips are broken, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let srm;

before(async () => {
	srm = await loadTypeScriptModule('src/lib/rb/stem-row-mode.ts');
});

const IDS = ['vocal', 'instrumental', 'drums', 'bass', 'other'];
const DEMUCS = IDS;
const ROFORMER = ['vocal', 'instrumental'];

function stems(available, over = {}) {
	const controls = {};
	for (const id of IDS)
		controls[id] = { muted: false, solo: false, gain: 0.5, ...(over[id] ?? {}) };
	return { available_controls: [...available], controls };
}

function applyCommand(state, command) {
	const next = structuredClone(state);
	if (command.type === 'stem_solo') {
		if (command.exclusive) {
			for (const id of IDS) next.controls[id].solo = false;
		}
		next.controls[command.stem].solo = command.solo;
	} else {
		next.controls[command.stem].muted = command.muted;
	}
	return next;
}

test('[if] MUTE mode plain click on VOCAL [then] stem_mute muted:true, [else stop].', () => {
	assert.deepStrictEqual(srm.stemRowClickCommand(1, 'mute', false, 'vocal', stems(DEMUCS)), {
		type: 'stem_mute',
		deck: 1,
		stem: 'vocal',
		muted: true
	});
});

test('[if] MUTE mode plain click on muted VOCAL [then] stem_mute muted:false, [else stop].', () => {
	assert.deepStrictEqual(
		srm.stemRowClickCommand(1, 'mute', false, 'vocal', stems(DEMUCS, { vocal: { muted: true } })),
		{ type: 'stem_mute', deck: 1, stem: 'vocal', muted: false }
	);
});

test('[if] MUTE mode Shift+click on VOCAL [then] stem_solo without exclusive, [else stop].', () => {
	assert.deepStrictEqual(srm.stemRowClickCommand(1, 'mute', true, 'vocal', stems(DEMUCS)), {
		type: 'stem_solo',
		deck: 1,
		stem: 'vocal',
		solo: true
	});
});

test('[if] MUTE mode Shift+click on soloed VOCAL [then] stem_solo solo:false, [else stop].', () => {
	assert.deepStrictEqual(
		srm.stemRowClickCommand(1, 'mute', true, 'vocal', stems(DEMUCS, { vocal: { solo: true } })),
		{ type: 'stem_solo', deck: 1, stem: 'vocal', solo: false }
	);
});

test('[if] SOLO mode plain click on VOCAL with no solos [then] exclusive solo, [else stop].', () => {
	assert.deepStrictEqual(srm.stemRowClickCommand(1, 'solo', false, 'vocal', stems(DEMUCS)), {
		type: 'stem_solo',
		deck: 1,
		stem: 'vocal',
		solo: true,
		exclusive: true
	});
});

test('[if] SOLO mode VOCAL the only live solo [then] plain click clears solo, [else stop].', () => {
	assert.deepStrictEqual(
		srm.stemRowClickCommand(1, 'solo', false, 'vocal', stems(DEMUCS, { vocal: { solo: true } })),
		{ type: 'stem_solo', deck: 1, stem: 'vocal', solo: false }
	);
});

test('[if] SOLO mode with DRUMS soloed [then] plain VOCAL is exclusive solo, [else stop].', () => {
	assert.deepStrictEqual(
		srm.stemRowClickCommand(1, 'solo', false, 'vocal', stems(DEMUCS, { drums: { solo: true } })),
		{ type: 'stem_solo', deck: 1, stem: 'vocal', solo: true, exclusive: true }
	);
});

test('[if] SOLO mode Shift+click on VOCAL [then] stem_mute toggle, [else stop].', () => {
	assert.deepStrictEqual(srm.stemRowClickCommand(1, 'solo', true, 'vocal', stems(DEMUCS)), {
		type: 'stem_mute',
		deck: 1,
		stem: 'vocal',
		muted: true
	});
});

test('[if] roformer2 DRUMS in either mode [then] null, [else stop].', () => {
	for (const shift of [false, true]) {
		for (const mode of ['mute', 'solo']) {
			assert.equal(srm.stemRowClickCommand(1, mode, shift, 'drums', stems(ROFORMER)), null);
		}
	}
});

test('[if] roformer2 VOCAL only live solo with stale drums.solo [then] solo:false, [else stop].', () => {
	assert.deepStrictEqual(
		srm.stemRowClickCommand(
			1,
			'solo',
			false,
			'vocal',
			stems(ROFORMER, { vocal: { solo: true }, drums: { solo: true } })
		),
		{ type: 'stem_solo', deck: 1, stem: 'vocal', solo: false }
	);
});

test('[if] applying SOLO VOCAL twice [then] no solos, [else stop].', () => {
	let state = stems(DEMUCS);
	state = applyCommand(state, srm.stemRowClickCommand(1, 'solo', false, 'vocal', state));
	state = applyCommand(state, srm.stemRowClickCommand(1, 'solo', false, 'vocal', state));
	assert.deepEqual(
		IDS.map((id) => state.controls[id].solo),
		[false, false, false, false, false]
	);
});

test('[if] SOLO VOCAL then DRUMS [then] only DRUMS soloed, [else stop].', () => {
	let state = stems(DEMUCS);
	state = applyCommand(state, srm.stemRowClickCommand(1, 'solo', false, 'vocal', state));
	state = applyCommand(state, srm.stemRowClickCommand(1, 'solo', false, 'drums', state));
	assert.deepEqual(
		IDS.map((id) => state.controls[id].solo),
		[false, false, true, false, false]
	);
});

test('[if] nextStemRowMode and isStemRowMode [then] flip and validate, [else stop].', () => {
	assert.equal(srm.nextStemRowMode('mute'), 'solo');
	assert.equal(srm.nextStemRowMode('solo'), 'mute');
	assert.equal(srm.isStemRowMode('mute'), true);
	assert.equal(srm.isStemRowMode('solo'), true);
	for (const bad of ['MUTE', '', undefined, true]) assert.equal(srm.isStemRowMode(bad), false);
	assert.equal(srm.stemRowClickHint('mute'), 'Click to mute, Shift+click to solo');
	assert.ok(srm.stemRowModeTip('solo').includes('Click to solo'));
	assert.ok(srm.stemRowModeTip('mute').includes('Click to mute'));
});
