// requirement: B2BBOOTH-20
// requirement: B2BBOOTH-22
// requirement: B2BBOOTH-23
// requirement: B2BBOOTH-29
// requirement: B2BBOOTH-34
// [if] the booth is live and this laptop holds deck 3 [then] PLAY on deck 3 becomes a play op at Link now from the deck's position, never a local play
// [if] this laptop holds strip 2 [then] a fader move is a fader control (run here too: the main output is silent for booth decks)
// [if] the partner holds the unit [then] the input is refused with held_by_partner; locked by the turn lock: locked; unheld: not_held with a grab hint
// [if] a deck command the booth does not carry yet (beat jump, key nudge, unload) [then] it is refused not_mapped, never rendered locally alone
// [if] the booth is off [then] every command is local, untouched
// [if] the TRIM knob moves on a held strip [then] a trim control on that strip (S1b added the field)
// [if] a loop exits on a held deck [then] a loop_off op is proposed; on the partner's deck it is refused held_by_partner
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let r;
before(async () => {
	r = await loadTypeScriptModule('src/lib/rb/link/booth/booth-remote.ts');
});

function view(overrides = {}) {
	const holders = { ...overrides.holders };
	const locked = { ...overrides.locked };
	return {
		live: overrides.live ?? true,
		side: overrides.side ?? 'joiner',
		nowLinkUs: 'nowLinkUs' in overrides ? overrides.nowLinkUs : 7_000_000,
		transportLeadUs: (deck) => (overrides.leads ?? {})[deck] ?? 0,
		unit: (u) => ({
			holder: u in holders ? holders[u] : (overrides.side ?? 'joiner'),
			locked: locked[u] === true
		}),
		loadInFlight: (deck) => (overrides.loadsInFlight ?? []).includes(deck),
		deckPositionMs: (deck) => (overrides.positions ?? { 1: 1000, 2: 2000, 3: 3000, 4: 4000 })[deck],
		hotCueMs: (deck, slot) => (overrides.hotCues ?? {})[`${deck}${slot}`] ?? null
	};
}

describe('B2BBOOTH-20 local input on a booth deck becomes an op or a control', () => {
	test('booth off: every command is local', () => {
		const v = view({ live: false });
		for (const command of [
			{ type: 'play', deck: 1, playing: true },
			{ type: 'fader', deck: 1, value: 0.2 },
			{ type: 'beat_jump', deck: 1, beats: 4 }
		])
			assert.deepEqual(r.decideBoothInput(v, command), { kind: 'local' });
	});

	test('play and pause become play / pause ops at Link now from the deck position (frames)', () => {
		const v = view();
		assert.deepEqual(r.decideBoothInput(v, { type: 'play', deck: 3, playing: true }), {
			kind: 'propose',
			op: { op: 'play', deck: 3, at_link_us: 7_000_000, pos_frames: 144_000 }
		});
		assert.deepEqual(r.decideBoothInput(v, { type: 'play', deck: 3, playing: false }), {
			kind: 'propose',
			op: { op: 'pause', deck: 3, at_link_us: 7_000_000, pos_frames: 144_000 }
		});
	});

	test('cue, seek, waveform seek, loop and hot cue trigger are positioned ops', () => {
		const v = view({ hotCues: { '1A': 12_500 } });
		assert.deepEqual(r.decideBoothInput(v, { type: 'cue', deck: 1 }).op, {
			op: 'cue',
			deck: 1,
			at_link_us: 7_000_000,
			pos_frames: 48_000
		});
		assert.deepEqual(r.decideBoothInput(v, { type: 'seek', deck: 2, position_ms: 500 }).op, {
			op: 'seek',
			deck: 2,
			at_link_us: 7_000_000,
			pos_frames: 24_000
		});
		assert.deepEqual(
			r.decideBoothInput(v, { type: 'waveform_seek', deck: 2, position_ms: 250, snap: 'beat' }).op,
			{ op: 'seek', deck: 2, at_link_us: 7_000_000, pos_frames: 12_000 }
		);
		assert.deepEqual(
			r.decideBoothInput(v, { type: 'loop', deck: 4, loop: { in_ms: 1000, out_ms: 3000 } }).op,
			{
				op: 'loop',
				deck: 4,
				at_link_us: 7_000_000,
				pos_frames: 192_000,
				loop: { in: 48_000, out: 144_000 }
			}
		);
		assert.deepEqual(r.decideBoothInput(v, { type: 'hot_cue_trigger', deck: 1, slot: 'A' }).op, {
			op: 'hotcue',
			deck: 1,
			at_link_us: 7_000_000,
			pos_frames: 600_000
		});
	});

	test('an empty hot cue slot is refused not_mapped with the reason, never a guessed position', () => {
		const d = r.decideBoothInput(view(), { type: 'hot_cue_trigger', deck: 1, slot: 'B' });
		assert.equal(d.kind, 'refuse');
		assert.equal(d.reason, 'not_mapped');
		assert.match(d.detail, /hot cue B/);
	});

	test('load becomes a load proposal carrying the stable_id for the binding to describe', () => {
		assert.deepEqual(r.decideBoothInput(view(), { type: 'load', deck: 2, stable_id: 'sid-9' }), {
			kind: 'propose_load',
			deck: 2,
			stable_id: 'sid-9'
		});
	});

	test('mixer and tempo inputs are controls on the right unit', () => {
		const v = view();
		const cases = [
			[{ type: 'tempo', deck: 1, ratio: 1.02 }, 'deck:1', 'tempo', 1.02],
			[{ type: 'eq', deck: 3, band: 'low', value: 0 }, 'strip:3', 'eq.low', 0],
			[{ type: 'eq', deck: 3, band: 'mid', value: 0.4 }, 'strip:3', 'eq.mid', 0.4],
			[{ type: 'eq', deck: 3, band: 'high', value: 1 }, 'strip:3', 'eq.high', 1],
			[{ type: 'filter', deck: 4, value: 0.3 }, 'strip:4', 'filter', 0.3],
			[{ type: 'fader', deck: 1, value: 0.8 }, 'strip:1', 'fader', 0.8],
			[{ type: 'crossfader', value: 0.1 }, 'xfader', 'xfader', 0.1],
			[{ type: 'master_volume', value: 0.7 }, 'master', 'master_gain', 0.7]
		];
		for (const [command, unit, ctl, value] of cases) {
			assert.deepEqual(
				r.decideBoothInput(v, command),
				{ kind: 'control', unit, ctl, value },
				command.type
			);
		}
	});

	test('headphone cue and other local-only controls stay local while live', () => {
		const v = view();
		for (const command of [
			{ type: 'channel_cue', deck: 3, enabled: true },
			{ type: 'headphone_mix', value: 0.5 },
			{ type: 'headphone_level', value: 0.5 },
			{ type: 'set_skin', ui_skin: 'x', wave_palette: 'y', wave_split_master: false },
			{ type: 'library_panels', panel: 'tree', collapsed: true }
		])
			assert.deepEqual(r.decideBoothInput(v, command), { kind: 'local' }, command.type);
	});

	test('the jog bend is a pitch_bend control on the deck unit', () => {
		assert.deepEqual(r.decideBoothBend(view(), 2, 1.04), {
			kind: 'control',
			unit: 'deck:2',
			ctl: 'pitch_bend',
			value: 1.04
		});
		assert.deepEqual(r.decideBoothBend(view({ live: false }), 2, 1.04), { kind: 'local' });
	});
});

describe('B2BBOOTH-22 a unit held by the other side ignores local input, with a reason', () => {
	test('held by the partner: held_by_partner', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:1': 'inviter' } }), {
			type: 'play',
			deck: 1,
			playing: true
		});
		assert.equal(d.kind, 'refuse');
		assert.equal(d.reason, 'held_by_partner');
		assert.equal(d.unit, 'deck:1');
		assert.equal(d.grab, null);
		assert.match(d.detail, /deck:1 is held by the inviter/);
	});

	test('locked by the turn lock: locked (no grab hint, the grab would end locked)', () => {
		const d = r.decideBoothInput(
			view({ holders: { 'strip:1': 'inviter' }, locked: { 'strip:1': true } }),
			{ type: 'fader', deck: 1, value: 0 }
		);
		assert.equal(d.reason, 'locked');
		assert.equal(d.grab, null);
	});

	test('unheld: not_held, with the unit to grab', () => {
		const d = r.decideBoothInput(view({ holders: { xfader: null } }), {
			type: 'crossfader',
			value: 0
		});
		assert.equal(d.reason, 'not_held');
		assert.equal(d.grab, 'xfader');
	});

	test('control: the same unit held by THIS side passes (locked or not)', () => {
		assert.equal(
			r.decideBoothInput(view({ locked: { 'strip:1': true } }), {
				type: 'fader',
				deck: 1,
				value: 0
			}).kind,
			'control'
		);
		assert.equal(
			r.decideBoothInput(view({ side: 'inviter' }), { type: 'play', deck: 1, playing: true }).kind,
			'propose'
		);
	});

	test('the jog bend obeys the lease too', () => {
		assert.equal(
			r.decideBoothBend(view({ holders: { 'deck:2': 'inviter' } }), 2, 1.04).reason,
			'held_by_partner'
		);
	});

	test('no Link clock: a positioned op or control cannot be stamped and is refused', () => {
		const v = view({ nowLinkUs: null });
		assert.equal(
			r.decideBoothInput(v, { type: 'play', deck: 1, playing: true }).reason,
			'no_link_clock'
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'fader', deck: 1, value: 1 }).reason,
			'no_link_clock'
		);
	});
});

describe('B2BBOOTH-23 deck commands the booth does not carry are refused, not rendered alone', () => {
	test('not_mapped for deck-scoped commands without a booth op', () => {
		const v = view();
		for (const command of [
			{ type: 'beat_jump', deck: 1, beats: 4 },
			{ type: 'beat_loop', deck: 1, beats: 4 },
			{ type: 'key_nudge', deck: 2, semitones: 1 },
			{ type: 'unload', deck: 3 },
			{ type: 'assign', deck: 1, assign: 'A' },
			{ type: 'beat_sync', deck: 1, enabled: true },
			{ type: 'stem_mute', deck: 1, stem: 'vocals', muted: true }
		]) {
			const d = r.decideBoothInput(v, command);
			assert.equal(d.kind, 'refuse', command.type);
			assert.equal(d.reason, 'not_mapped', command.type);
			assert.match(d.detail, /not implemented - see PARITY-TODO/);
		}
	});
	test('deckless commands that drive the booth decks are refused too', () => {
		for (const command of [
			{ type: 'autoplay', enabled: true },
			{ type: 'auto_play_next_arm' },
			{ type: 'rescue_stop_all' },
			{ type: 'beat_fx', enabled: true },
			{ type: 'analysis_source', feature: 'beatgrid', source: 'own' }
		])
			assert.equal(r.decideBoothInput(view(), command).reason, 'not_mapped', command.type);
	});
});

describe('B2BBOOTH-34 trim and loop exit travel', () => {
	test('trim on a held strip is a trim control on that strip', () => {
		assert.deepEqual(r.decideBoothInput(view(), { type: 'trim', deck: 2, value: 0.6 }), {
			kind: 'control',
			unit: 'strip:2',
			ctl: 'trim',
			value: 0.6
		});
	});
	test("trim on the partner's strip is refused held_by_partner", () => {
		assert.equal(
			r.decideBoothInput(view({ holders: { 'strip:2': 'inviter' } }), {
				type: 'trim',
				deck: 2,
				value: 0.6
			}).reason,
			'held_by_partner'
		);
	});
	test('a loop exit on a held deck proposes loop_off, never runs locally', () => {
		assert.deepEqual(r.decideBoothInput(view(), { type: 'loop', deck: 4, loop: null }), {
			kind: 'propose',
			op: { op: 'loop_off', deck: 4 }
		});
	});
	test("a loop exit on the partner's deck, or an unheld one, is refused", () => {
		assert.equal(
			r.decideBoothInput(view({ holders: { 'deck:4': 'inviter' } }), {
				type: 'loop',
				deck: 4,
				loop: null
			}).reason,
			'held_by_partner'
		);
		assert.equal(
			r.decideBoothInput(view({ holders: { 'deck:4': null } }), {
				type: 'loop',
				deck: 4,
				loop: null
			}).reason,
			'not_held'
		);
	});
	test('a null side (the engine has not named it) never passes the lease gate', () => {
		const v = { ...view({ holders: { 'strip:1': null } }), side: null };
		assert.equal(v.side, null, 'control: the view really has no side');
		assert.equal(r.decideBoothInput(v, { type: 'fader', deck: 1, value: 1 }).reason, 'not_held');
	});
	test('Link time on a positioned op is an integer us (the engine parser takes integers only)', () => {
		assert.equal(
			r.decideBoothInput(view({ nowLinkUs: 7_000_000.4 }), { type: 'cue', deck: 1 }).op.at_link_us,
			7_000_000
		);
	});
	test('table indexes: trim has a slot, unknown unit or ctl throws', () => {
		assert.equal(r.BOOTH_CTLS.includes('trim'), true);
		assert.throws(() => r.boothUnitIndex('deck:5'), /unit/);
		assert.throws(() => r.boothCtlIndex('warp'), /ctl/);
	});
});

// requirement: B2BBOOTH-111
// [if] the pitch RANGE changes on a booth deck while live [then] it is local (the ratio travels as `tempo`; the range only scales this laptop's slider)
// [if] a command that changes the room's render (beat sync, key sync, master tempo) arrives [then] it is still refused not_mapped (the overshoot control)
describe('B2BBOOTH-111 a local deck setting is not a booth op', () => {
	test('pitch_range is local while live, on any deck, whoever holds it', () => {
		for (const holders of [{}, { 'deck:4': 'inviter' }, { 'deck:4': null }]) {
			assert.deepEqual(
				r.decideBoothInput(view({ holders }), { type: 'pitch_range', deck: 4, range: 16 }),
				{ kind: 'local' }
			);
		}
	});
	test('commands that change what the room hears stay refused (overshoot control)', () => {
		for (const command of [
			{ type: 'beat_sync', deck: 4, enabled: true },
			{ type: 'key_sync', deck: 4, enabled: true },
			{ type: 'master_tempo', deck: 4, enabled: false }
		]) {
			const d = r.decideBoothInput(view(), command);
			assert.equal(d.reason, 'not_mapped', command.type);
		}
		assert.equal(
			r.decideBoothInput(view({ holders: { 'deck:4': 'inviter' } }), {
				type: 'tempo',
				deck: 4,
				ratio: 1.02
			}).reason,
			'held_by_partner'
		);
	});
});

// requirement: B2BBOOTH-112
// [if] PLAY, pause, seek or a hot cue is proposed [then] at_link_us is Link now plus this laptop's transport lead for that deck; CUE stays at Link now
describe('B2BBOOTH-112 transport ops are stamped ahead so both laptops start them at that instant', () => {
	test('play, pause, seek and hot cue carry the lead; cue does not', () => {
		const v = view({ leads: { 1: 75_000, 3: 75_000 }, hotCues: { '1A': 12_500 } });
		assert.equal(
			r.decideBoothInput(v, { type: 'play', deck: 3, playing: true }).op.at_link_us,
			7_075_000
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'play', deck: 3, playing: false }).op.at_link_us,
			7_075_000
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'seek', deck: 1, position_ms: 500 }).op.at_link_us,
			7_075_000
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'hot_cue_trigger', deck: 1, slot: 'A' }).op.at_link_us,
			7_075_000
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'cue', deck: 1 }).op.at_link_us,
			7_000_000,
			'cue applies on arrival'
		);
		assert.equal(
			r.decideBoothInput(v, { type: 'play', deck: 2, playing: true }).op.at_link_us,
			7_000_000,
			'each deck has its own lead'
		);
	});
});

// requirement: B2BBOOTH-120
describe('B2BBOOTH-120 a load onto any deck goes to the engine, which grabs the deck first', () => {
	test('the partner holds the deck: still a load proposal (the engine asks the holder, then loads)', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:1': 'inviter' } }), {
			type: 'load',
			deck: 1,
			stable_id: 'sid-1'
		});
		assert.deepEqual(d, { kind: 'propose_load', deck: 1, stable_id: 'sid-1' });
	});
	test('nobody holds the deck: a load proposal (the engine grants it at once)', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:2': null } }), {
			type: 'load',
			deck: 2,
			stable_id: 'sid-2'
		});
		assert.equal(d.kind, 'propose_load');
	});
	test('the turn lock covers the partner-held deck: refused locked, nothing proposed', () => {
		const d = r.decideBoothInput(
			view({ holders: { 'deck:1': 'inviter' }, locked: { 'deck:1': true } }),
			{ type: 'load', deck: 1, stable_id: 'sid-1' }
		);
		assert.equal(d.kind, 'refuse');
		assert.equal(d.reason, 'locked');
	});
	test('control: this DJ holds a locked deck (their own turn) and loads it', () => {
		const d = r.decideBoothInput(view({ locked: { 'deck:3': true } }), {
			type: 'load',
			deck: 3,
			stable_id: 'sid-3'
		});
		assert.equal(d.kind, 'propose_load');
	});
	test('overshoot control: play (not load) on the partner deck is still held_by_partner', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:1': 'inviter' } }), {
			type: 'play',
			deck: 1,
			playing: true
		});
		assert.equal(d.reason, 'held_by_partner');
	});
});

// requirement: B2BBOOTH-120
describe('B2BBOOTH-120 the library "Load onto deck N" sequence passes the booth gate', () => {
	test('load_play_intent is page bookkeeping: local, on any deck', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:3': 'inviter' } }), {
			type: 'load_play_intent',
			deck: 3,
			generation: 1,
			desired_play: false
		});
		assert.deepEqual(d, { kind: 'local' });
	});
	test('the replace-before-load unload (refuseIfMaster) is dropped, never run locally', () => {
		assert.deepEqual(
			r.decideBoothInput(view(), { type: 'unload', deck: 3, refuseIfMaster: true }),
			{ kind: 'drop' }
		);
	});
	test('overshoot control: a standalone unload is still not_mapped', () => {
		assert.equal(r.decideBoothInput(view(), { type: 'unload', deck: 3 }).reason, 'not_mapped');
		assert.equal(
			r.decideBoothInput(view(), { type: 'unload', deck: 3, refuseIfMaster: false }).reason,
			'not_mapped'
		);
	});
	test('booth off: all three stay local', () => {
		const v = view({ live: false });
		for (const c of [
			{ type: 'load_play_intent', deck: 3, generation: 1, desired_play: false },
			{ type: 'unload', deck: 3, refuseIfMaster: true }
		]) {
			assert.deepEqual(r.decideBoothInput(v, c), { kind: 'local' });
		}
	});
});

// requirement: B2BBOOTH-123
describe('B2BBOOTH-123 a deck op while this DJ load is in flight goes to the engine, which holds it', () => {
	test('PLAY right after a load onto the partner deck: proposed (double-click load and play)', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:1': 'inviter' }, loadsInFlight: [1] }), {
			type: 'play',
			deck: 1,
			playing: true
		});
		assert.equal(d.kind, 'propose');
		assert.equal(d.op.op, 'play');
	});
	test('the turn lock still refuses it locked', () => {
		const d = r.decideBoothInput(
			view({ holders: { 'deck:1': 'inviter' }, locked: { 'deck:1': true }, loadsInFlight: [1] }),
			{ type: 'play', deck: 1, playing: true }
		);
		assert.equal(d.reason, 'locked');
	});
	test('overshoot control: a load in flight on ANOTHER deck does not open this one', () => {
		const d = r.decideBoothInput(view({ holders: { 'deck:1': 'inviter' }, loadsInFlight: [2] }), {
			type: 'play',
			deck: 1,
			playing: true
		});
		assert.equal(d.reason, 'held_by_partner');
	});
	test('no Link clock still refuses (the engine needs a time to hold)', () => {
		const d = r.decideBoothInput(
			view({ holders: { 'deck:1': 'inviter' }, loadsInFlight: [1], nowLinkUs: null }),
			{ type: 'play', deck: 1, playing: true }
		);
		assert.equal(d.reason, 'no_link_clock');
	});
});
