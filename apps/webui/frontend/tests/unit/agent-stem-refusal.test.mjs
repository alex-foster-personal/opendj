// requirement: AGENT-17258
// [if] an agent's stem control on an empty deck or a deck with no stems succeeds silently [then] broken
// [if] the refused step carries no stable code, or the text names no next step [then] broken
// [if] a stem ramp on such a deck is accepted [then] broken
// [if] a stem control on a deck with ready stems (or Practice stems waiting for first use) is refused [then] broken
import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

const refusal = await loadTypeScriptModule('src/lib/rb/agent-stem-refusal.ts');
const codes = await loadTypeScriptModule('src/lib/rb/performance-refusal-code.ts');
const entry = await loadTypeScriptModule('tests/unit/fixtures/agent-orders-entry.ts');

afterEach(() => {
	delete globalThis.window;
});

function decks(deck1) {
	const empty = {
		stable_id: null,
		stems: { status: 'unavailable', error: null, layout: null, available_controls: [] }
	};
	return {
		1: { ...empty, ...deck1, stems: { ...empty.stems, ...(deck1?.stems ?? {}) } },
		2: empty,
		3: empty,
		4: empty
	};
}

const MUTE = { type: 'stem_mute', deck: 1, stem: 'vocal', muted: true };

test('each deck that cannot take a stem control has its own code and next step', () => {
	const cases = [
		[decks({}), 'no_track', /deck 1 is empty; load a track first/],
		[decks({ stable_id: 'a' }), 'no_stems', /deck 1 has no stems yet; run stem_separate 1 first/],
		[
			decks({ stable_id: 'a', stems: { status: 'loading' } }),
			'stems_loading',
			/still loading; send stem_mute again/
		],
		[
			decks({ stable_id: 'a', stems: { status: 'error', error: 'decode failed' } }),
			'stems_failed',
			/failed to load \(decode failed\); run stem_load 1/
		],
		[
			decks({
				stable_id: 'a',
				stems: {
					status: 'ready',
					layout: 'roformer2',
					available_controls: ['vocal', 'instrumental']
				}
			}),
			'unsupported',
			/have no drums part; available: vocal, instrumental/
		]
	];
	for (const [state, code, text] of cases) {
		const order = code === 'unsupported' ? { ...MUTE, stem: 'drums' } : MUTE;
		const refused = refusal.agentStemCommandRefusal(order, state);
		assert.ok(refused instanceof refusal.AgentCommandRefusal, code);
		assert.equal(refused.code, code);
		assert.match(refused.message, text);
		assert.equal(codes.refusalCodeOf(refused), code, 'the code book reads the refusal own code');
	}
});

test('every stem control verb is guarded; other orders and ready stems pass', () => {
	for (const type of ['stem_mute', 'stem_solo', 'stem_gain', 'stem_fx_send']) {
		assert.equal(
			refusal.agentStemCommandRefusal({ type, deck: 1, stem: 'vocal' }, decks({ stable_id: 'a' }))
				?.code,
			'no_stems',
			type
		);
	}
	const ready = decks({
		stable_id: 'a',
		stems: { status: 'ready', available_controls: ['vocal', 'instrumental', 'drums'] }
	});
	assert.equal(refusal.agentStemCommandRefusal(MUTE, ready), null);
	assert.equal(
		refusal.agentStemCommandRefusal({ type: 'eq', deck: 1, band: 'low', value: 0 }, decks({})),
		null
	);
	assert.equal(
		refusal.agentStemCommandRefusal({ type: 'stem_eq_mode', deck: 1, enabled: true }, decks({})),
		null
	);
});

test('the code book names a bad deck number and a grid-only move without a grid', () => {
	assert.equal(
		codes.refusalCodeOf(new RangeError('deck must be one of 1, 2, 3, 4; got 5')),
		'invalid'
	);
	assert.equal(codes.refusalCodeOf(new Error('hot cue A: deck is not loaded')), 'no_track');
	assert.equal(
		codes.refusalCodeOf(
			new Error('beatJump: deck 1 requires a valid real PQTZ beat grid: Error: empty')
		),
		'no_beatgrid'
	);
});

test('RUNNING it: executeAgentOrder refuses stem_mute on an empty deck with a coded failed step', async () => {
	globalThis.window = {
		setTimeout: (fn, ms) => setTimeout(fn, ms),
		clearTimeout: (h) => clearTimeout(h)
	};
	const uninstall = entry.installPerformanceBrowserIpc();
	try {
		const result = await entry.executeAgentOrder({ kind: 'single', payload: MUTE });
		assert.equal(result.steps.length, 1);
		assert.equal(result.steps[0].status, 'failed');
		assert.equal(result.steps[0].code, 'no_track');
		assert.match(result.steps[0].error, /deck 1 is empty/);
		assert.equal(entry.queryPerformanceState().decks[1].stems.controls.vocal.muted, false);

		const ramp = await entry.executeAgentOrder({
			kind: 'ramp',
			payload: {
				command: { type: 'stem_gain', deck: 1, stem: 'vocal', value: 0 },
				to: 1,
				over: { unit: 'ms', n: 20, clock: 1 }
			}
		});
		assert.equal(ramp.steps[0].status, 'failed');
		assert.equal(ramp.steps[0].code, 'no_track');

		const bad = await entry.executeAgentOrder({
			kind: 'single',
			payload: { type: 'eq', deck: 9, band: 'low', value: 0 }
		});
		assert.equal(bad.steps[0].status, 'failed');
		assert.ok(typeof bad.steps[0].code === 'string', 'every failed step carries a code');
	} finally {
		uninstall();
	}
});
