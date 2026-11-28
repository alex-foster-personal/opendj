// requirement: B2BBOOTH-50
// requirement: B2BBOOTH-51
// requirement: B2BBOOTH-52
// requirement: B2BBOOTH-53
// requirement: B2BBOOTH-54
// requirement: B2BBOOTH-55
// requirement: B2BBOOTH-56
// requirement: B2BBOOTH-57
// requirement: B2BBOOTH-58
// requirement: B2BBOOTH-59
// The shared booth UI view model (slice S6): pure, so every guard is asserted both ways here.
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let v;
before(async () => {
	v = await loadTypeScriptModule('src/lib/components/rb/booth/booth-view.ts');
});

const UNITS = [
	'deck:1',
	'deck:2',
	'deck:3',
	'deck:4',
	'strip:1',
	'strip:2',
	'strip:3',
	'strip:4',
	'xfader',
	'master'
];
const unit = (over = {}) => ({
	holder: null,
	pending: null,
	locked: false,
	locked_by: null,
	lease_until_us: null,
	...over
});
const units = (over = {}) => Object.fromEntries(UNITS.map((u) => [u, unit(over[u])]));
const track = {
	sha256: 'a'.repeat(64),
	bytes: 1000,
	title: 'Pilot',
	artist: 'X',
	bpm: 128,
	key: '8A',
	duration_s: 200,
	owner_track_id: 't1'
};
const deck = (n, over = {}) => ({
	deck: n,
	track: null,
	playing: false,
	pos_frames: null,
	at_link_us: null,
	loop: null,
	resolution: null,
	...over
});

function booth(over = {}) {
	return {
		state: 'live',
		side: 'joiner',
		role: 'control',
		settings: {
			audio_laptop: 'inviter',
			two_outputs: false,
			lock_half_on_turn: { inviter: false, joiner: false }
		},
		units: units(),
		decks: [1, 2, 3, 4].map((n) => deck(n)),
		stream: 'open',
		...over
	};
}

function input(over = {}) {
	return {
		probe: { kind: 'on' },
		door: { audio: 'this', refused: null },
		booth: booth(),
		names: { self: 'Bea', partner: 'the maintainer' },
		outcomes: {},
		notes: {},
		stale: null,
		speakers: { on: false, known: true },
		busy: new Set(),
		...over
	};
}

const row = (screen, u) => screen.units.find((r) => r.unit === u);
const action = (r, kind) => r.actions.find((a) => a.kind === kind);

describe('B2BBOOTH-50 booth state, inert with the engine reason', () => {
	test('probe not run: nothing shown (never a guessed state)', () => {
		const s = v.boothScreen(input({ probe: { kind: 'unknown' } }));
		assert.equal(s.shown, false);
		assert.deepEqual(s.units, []);
	});
	test('flag off: one inert line carrying the engine message, no unit rows', () => {
		const reason = 'The shared booth is off in this build (feature flag b2b.shared_booth is off)';
		const s = v.boothScreen(input({ probe: { kind: 'off', reason } }));
		assert.equal(s.shown, true);
		assert.equal(s.inert, reason);
		assert.equal(s.state.title, reason);
		assert.deepEqual(s.units, []);
		assert.equal(s.audioSwitch, null);
	});
	test('live with the stream open: not inert, ten unit rows (control: inert is null only here)', () => {
		const s = v.boothScreen(input());
		assert.equal(s.inert, null);
		assert.equal(s.state.text, 'BOOTH LIVE');
		assert.deepEqual(
			s.units.map((r) => r.unit),
			UNITS
		);
		assert.equal(action(row(s, 'deck:1'), 'grab').disabled, null);
	});
	test('engine booth off: inert with the state named, no rows', () => {
		const s = v.boothScreen(
			input({ booth: booth({ state: 'off', side: null, role: null, settings: null }) })
		);
		assert.match(s.inert, /not in a booth/);
		assert.deepEqual(s.units, []);
	});
	test('opening: every control inert, named', () => {
		const s = v.boothScreen(input({ booth: booth({ state: 'opening' }) }));
		assert.match(s.inert, /opening/);
		for (const r of s.units) for (const a of r.actions) assert.match(a.disabled, /opening/);
		assert.match(s.audioSwitch.disabled, /opening/);
		assert.match(s.lock.disabled, /opening/);
	});
	test('stream to the engine not open: inert even though the last state read live', () => {
		const s = v.boothScreen(input({ booth: booth({ stream: 'closed' }) }));
		assert.match(s.inert, /stream .* closed/);
		assert.match(action(row(s, 'deck:1'), 'grab').disabled, /closed/);
	});
	test('degraded stays operable (the engine decides), and says degraded', () => {
		const s = v.boothScreen(input({ booth: booth({ state: 'degraded' }) }));
		assert.equal(s.inert, null);
		assert.equal(s.state.tone, 'degraded');
	});
	test('probe error: inert with the error', () => {
		const s = v.boothScreen(
			input({ probe: { kind: 'error', reason: 'GET /api/v1/b2b/booth answered 500' } })
		);
		assert.equal(s.inert, 'GET /api/v1/b2b/booth answered 500');
	});
});

describe('B2BBOOTH-51 audio laptop and role', () => {
	test('partner is the audio laptop: named, the switch offers this laptop', () => {
		const s = v.boothScreen(input());
		assert.equal(s.audio.text, 'AUDIO: the maintainer');
		assert.equal(s.audioSwitch.to, 'joiner');
		assert.equal(s.audioSwitch.label, 'AUDIO HERE');
		assert.equal(s.role.text, 'this laptop: control');
	});
	test('this laptop is the audio laptop: reads this laptop, the switch offers the partner', () => {
		const s = v.boothScreen(
			input({
				booth: booth({
					role: 'audio',
					settings: {
						audio_laptop: 'joiner',
						two_outputs: false,
						lock_half_on_turn: { inviter: false, joiner: false }
					}
				})
			})
		);
		assert.equal(s.audio.text, 'AUDIO: this laptop');
		assert.equal(s.audioSwitch.to, 'inviter');
		assert.equal(s.audioSwitch.label, 'AUDIO TO MAINTAINER');
		assert.equal(s.role.text, 'this laptop: audio');
	});
	test('a settings intent in flight makes the switch and the lock wait', () => {
		const s = v.boothScreen(input({ busy: new Set(['settings']) }));
		assert.match(s.audioSwitch.disabled, /waiting/);
		assert.match(s.lock.disabled, /waiting/);
		assert.equal(
			action(row(s, 'deck:1'), 'grab').disabled,
			null,
			'a settings wait leaves grabs alone'
		);
	});
});

describe('B2BBOOTH-52 holder by DJ name', () => {
	test('partner holds deck 3, this DJ holds strip 1, xfader free', () => {
		const s = v.boothScreen(
			input({
				booth: booth({
					units: units({ 'deck:3': { holder: 'inviter' }, 'strip:1': { holder: 'joiner' } })
				})
			})
		);
		assert.equal(row(s, 'deck:3').holder.text, 'the maintainer');
		assert.equal(row(s, 'deck:3').holder.mine, false);
		assert.equal(row(s, 'strip:1').holder.text, 'Bea (you)');
		assert.equal(row(s, 'strip:1').holder.mine, true);
		assert.equal(row(s, 'xfader').holder.text, 'free');
		assert.equal(row(s, 'xfader').holder.free, true);
	});
	test('no names known: the side is named, never a made-up DJ', () => {
		assert.equal(
			v.boothSideName('inviter', 'joiner', { self: null, partner: null }),
			'partner (inviter)'
		);
		assert.equal(v.boothSideName('joiner', 'joiner', { self: null, partner: null }), 'you');
	});
});

describe('B2BBOOTH-53 grab and release', () => {
	test('held here: RELEASE only; not held: GRAB only', () => {
		const s = v.boothScreen(
			input({
				booth: booth({
					units: units({ 'deck:2': { holder: 'joiner' }, 'deck:1': { holder: 'inviter' } })
				})
			})
		);
		assert.deepEqual(
			row(s, 'deck:2').actions.map((a) => a.kind),
			['release']
		);
		assert.deepEqual(
			row(s, 'deck:1').actions.map((a) => a.kind),
			['grab']
		);
		assert.deepEqual(
			row(s, 'deck:4').actions.map((a) => a.kind),
			['grab']
		);
	});
	test('an intent in flight for a unit makes only that unit wait', () => {
		const s = v.boothScreen(input({ busy: new Set(['deck:1']) }));
		assert.match(action(row(s, 'deck:1'), 'grab').disabled, /waiting/);
		assert.equal(action(row(s, 'deck:2'), 'grab').disabled, null);
	});
	test('every control names its route and CLI twin (agent parity)', () => {
		const s = v.boothScreen(
			input({
				booth: booth({ units: units({ 'deck:2': { holder: 'joiner', pending: 'inviter' } }) })
			})
		);
		for (const r of s.units)
			for (const a of r.actions)
				assert.match(a.title, /opendj b2b_booth (grab|release|yield|refuse) /);
		assert.match(s.audioSwitch.title, /opendj b2b_booth audio-laptop joiner/);
		assert.match(s.lock.title, /opendj b2b_booth lock-half on/);
	});
});

describe('B2BBOOTH-54 a pending grab', () => {
	test('partner asks for a unit this DJ holds: RELEASE, YIELD, REFUSE', () => {
		const s = v.boothScreen(
			input({
				booth: booth({ units: units({ 'deck:3': { holder: 'joiner', pending: 'inviter' } }) })
			})
		);
		const r = row(s, 'deck:3');
		assert.deepEqual(
			r.actions.map((a) => a.kind),
			['release', 'yield', 'refuse']
		);
		assert.equal(r.pending.text, 'the maintainer asks');
	});
	test('this DJ asked: asking the holder, GRAB inert as already asked', () => {
		const s = v.boothScreen(
			input({
				booth: booth({ units: units({ 'deck:1': { holder: 'inviter', pending: 'joiner' } }) })
			})
		);
		const r = row(s, 'deck:1');
		assert.equal(r.pending.text, 'asking the maintainer');
		assert.match(action(r, 'grab').disabled, /already_asked/);
		assert.equal(action(r, 'yield'), undefined, 'no yield on a unit this DJ does not hold');
	});
	test('nobody pending: no pending text, no yield/refuse', () => {
		const s = v.boothScreen(
			input({ booth: booth({ units: units({ 'deck:3': { holder: 'joiner' } }) }) })
		);
		assert.equal(row(s, 'deck:3').pending, null);
		assert.equal(action(row(s, 'deck:3'), 'yield'), undefined);
	});
});

describe('B2BBOOTH-55 turn lock and lock-my-half', () => {
	test('a unit locked by the partner turn says whose turn', () => {
		const s = v.boothScreen(
			input({
				booth: booth({
					units: units({ 'deck:1': { holder: 'inviter', locked: true, locked_by: 'inviter' } })
				})
			})
		);
		assert.equal(row(s, 'deck:1').lock.text, "locked: the maintainer's turn");
		assert.equal(row(s, 'deck:3').lock, null);
	});
	test('this DJ own turn lock reads your turn, never "<name> (you)\'s turn"', () => {
		const s = v.boothScreen(
			input({
				booth: booth({
					units: units({ 'deck:3': { holder: 'joiner', locked: true, locked_by: 'joiner' } })
				})
			})
		);
		assert.equal(row(s, 'deck:3').lock.text, 'locked: your turn');
	});
	test('the toggle reads this DJ setting and turns it the other way; the partner setting is separate', () => {
		const settings = {
			audio_laptop: 'inviter',
			two_outputs: false,
			lock_half_on_turn: { inviter: false, joiner: true }
		};
		const s = v.boothScreen(input({ booth: booth({ settings }) }));
		assert.equal(s.lock.on, true);
		assert.equal(s.lock.label, 'LOCK MY HALF ON MY TURN: ON');
		assert.match(s.lock.title, /lock-half off/);
		assert.match(s.lock.title, /decks 3 and 4/);
		assert.equal(s.lock.partner.text, 'the maintainer: off');
		const off = v.boothScreen(input());
		assert.equal(off.lock.on, false);
		assert.match(off.lock.title, /lock-half on/);
	});
});

describe('B2BBOOTH-56 refusal reasons are the engine reasons', () => {
	test('an engine code shows on its unit, marked engine; a pre-check is marked pre-check', () => {
		const notes = {
			'deck:1': { reason: 'not_holder', source: 'engine', at_perf_ms: 1 },
			'deck:2': { reason: 'not_holder', source: 'local', at_perf_ms: 2 }
		};
		const s = v.boothScreen(input({ notes }));
		assert.equal(row(s, 'deck:1').note.text, 'engine: not holder');
		assert.match(row(s, 'deck:1').note.title, /not_holder/);
		assert.equal(row(s, 'deck:2').note.text, 'pre-check: not holder');
		assert.equal(row(s, 'deck:3').note, null);
	});
	test('grabOutcomes: locked / refused for this side, cleared by a later grant or release', () => {
		const op = (seq, by, o) => ({ seq, by, op: o, pid: null });
		const ops = [
			op(1, 'joiner', { op: 'grab', unit: 'deck:1', phase: 'ask' }),
			op(2, 'joiner', { op: 'locked', unit: 'deck:1' }),
			op(3, 'joiner', { op: 'refuse', unit: 'deck:2' }),
			op(4, 'inviter', { op: 'locked', unit: 'deck:3' }),
			op(5, 'joiner', { op: 'refuse', unit: 'strip:1' }),
			op(6, 'joiner', { op: 'grab', unit: 'strip:1', phase: 'granted', reason: 'silence' }),
			op(7, 'joiner', { op: 'locked', unit: 'xfader' }),
			op(8, 'inviter', { op: 'release', unit: 'xfader' })
		];
		assert.deepEqual(v.grabOutcomes(ops, 'joiner'), { 'deck:1': 'locked', 'deck:2': 'refused' });
		assert.deepEqual(v.grabOutcomes(ops, 'inviter'), { 'deck:3': 'locked' });
		assert.deepEqual(v.grabOutcomes(ops, null), {});
		const s = v.boothScreen(input({ outcomes: v.grabOutcomes(ops, 'joiner') }));
		assert.equal(row(s, 'deck:1').outcome.text, 'your grab: locked');
		assert.equal(row(s, 'deck:2').outcome.text, 'your grab: refused');
		assert.equal(row(s, 'strip:1').outcome, null);
	});
	test('an outcome is not shown on a unit this DJ now holds (a lock handed it back)', () => {
		const outcomes = { 'deck:3': 'refused', 'deck:4': 'refused' };
		const s = v.boothScreen(
			input({
				outcomes,
				booth: booth({
					units: units({ 'deck:3': { holder: 'joiner' }, 'deck:4': { holder: 'inviter' } })
				})
			})
		);
		assert.equal(row(s, 'deck:3').outcome, null);
		assert.equal(row(s, 'deck:4').outcome.text, 'your grab: refused');
	});
});

describe('B2BBOOTH-57 per deck transfer state', () => {
	const withRes = (resolution) =>
		input({
			booth: booth({
				decks: [
					deck(1, { track, resolution }),
					deck(2),
					deck(3, { track, resolution: null }),
					deck(4)
				]
			})
		});
	test('receiving: the engine reason with the percent; titled', () => {
		const s = v.boothScreen(
			withRes({ state: 'receiving', stable_id: null, reason: 'receiving 42%', percent: 42 })
		);
		assert.equal(row(s, 'deck:1').transfer.text, 'receiving 42%');
		assert.match(row(s, 'deck:1').transfer.title, /42% of the file/);
	});
	test('ready, owned and local all read ready; failed reads the engine reason (not found)', () => {
		for (const state of ['ready', 'owned', 'local']) {
			assert.equal(
				row(v.boothScreen(withRes({ state, stable_id: 'sid', reason: null })), 'deck:1').transfer
					.text,
				'ready',
				state
			);
		}
		assert.equal(
			row(
				v.boothScreen(withRes({ state: 'failed', stable_id: null, reason: 'not found' })),
				'deck:1'
			).transfer.text,
			'not found'
		);
		assert.equal(
			row(
				v.boothScreen(withRes({ state: 'resolving', stable_id: null, reason: 'resolving' })),
				'deck:1'
			).transfer.text,
			'resolving'
		);
	});
	test('no track: no chip; a track with no resolution reads --; strips never carry one', () => {
		const s = v.boothScreen(withRes({ state: 'ready', stable_id: 'sid', reason: null }));
		assert.equal(row(s, 'deck:2').transfer, null);
		assert.equal(row(s, 'deck:3').transfer.text, '--');
		assert.equal(row(s, 'strip:1').transfer, null);
	});
});

describe('B2BBOOTH-58 master (Speakers) and the cue hint', () => {
	test('control laptop: master state plus the independent-cue hint', () => {
		const s = v.boothScreen(input());
		assert.equal(s.master.text, 'SPEAKERS: off');
		assert.equal(s.master.hint, v.CUE_HINT);
	});
	test('audio laptop: no hint', () => {
		const s = v.boothScreen(
			input({ booth: booth({ role: 'audio' }), speakers: { on: true, known: true } })
		);
		assert.equal(s.master.text, 'SPEAKERS: on');
		assert.equal(s.master.hint, null);
	});
	test('speakers not known yet: --, never a guessed on/off', () => {
		assert.equal(
			v.boothScreen(input({ speakers: { on: false, known: false } })).master.text,
			'SPEAKERS: --'
		);
	});
});

describe('B2BBOOTH-59 stale display dimming on the control laptop', () => {
	const loaded = (role, stale) =>
		input({
			stale,
			booth: booth({ role, decks: [deck(1, { track }), deck(2), deck(3), deck(4)] })
		});
	test('control laptop, loaded deck, stale: dimmed and titled', () => {
		assert.match(row(v.boothScreen(loaded('control', { 1: true })), 'deck:1').dim, /stale/);
	});
	test('fresh display, audio laptop, empty deck or no mirror reading: not dimmed', () => {
		assert.equal(row(v.boothScreen(loaded('control', { 1: false })), 'deck:1').dim, null);
		assert.equal(row(v.boothScreen(loaded('audio', { 1: true })), 'deck:1').dim, null);
		assert.equal(row(v.boothScreen(loaded('control', { 2: true })), 'deck:2').dim, null);
		assert.equal(row(v.boothScreen(loaded('control', null)), 'deck:1').dim, null);
	});
});

describe('every readout carries a hover title', () => {
	test('no empty title anywhere on a busy screen', () => {
		const s = v.boothScreen(
			input({
				notes: { 'deck:1': { reason: 'too_late', source: 'engine', at_perf_ms: 1 } },
				outcomes: { 'deck:2': 'locked' },
				stale: { 1: true },
				booth: booth({
					units: units({
						'deck:1': { holder: 'joiner', pending: 'inviter' },
						'deck:2': { locked: true, locked_by: 'inviter' }
					}),
					decks: [
						deck(1, {
							track,
							resolution: { state: 'receiving', reason: 'receiving 5%', percent: 5 }
						}),
						deck(2),
						deck(3),
						deck(4)
					]
				})
			})
		);
		const texts = [s.state, s.role, s.audio, s.master, s.lock.partner];
		for (const r of s.units)
			texts.push(
				r.label,
				r.holder,
				...[r.pending, r.lock, r.outcome, r.note, r.transfer].filter((t) => t !== null),
				...r.actions
			);
		for (const t of texts)
			assert.ok(
				typeof t.title === 'string' && t.title.length > 10,
				`title for ${t.text ?? t.label}`
			);
		assert.ok(s.lock.title.length > 10 && s.audioSwitch.title.length > 10);
	});
});

// requirement: B2BBOOTH-121
describe('B2BBOOTH-121 the front door: START SHARED BOOTH and LEAVE BOOTH', () => {
	const off = () => booth({ state: 'off', side: null, role: null, settings: null });
	test('booth off with the stream open: START, enabled, with the room choice defaulting to this laptop', () => {
		const s = v.boothScreen(input({ booth: off() }));
		assert.equal(s.door.start.label, 'START SHARED BOOTH');
		assert.equal(s.door.start.disabled, null);
		assert.match(s.door.start.title, /POST \/api\/v1\/b2b\/booth\/start/);
		assert.equal(s.door.audio.value, 'this');
		assert.deepEqual(
			s.door.audio.options.map((o) => o.label),
			['Room audio: this laptop', "Room audio: the maintainer's laptop"]
		);
		assert.equal(s.door.leave, null);
		assert.match(s.inert, /START SHARED BOOTH/);
	});
	test('the chosen room audio is what the view shows', () => {
		assert.equal(
			v.boothScreen(input({ booth: off(), door: { audio: 'partner', refused: null } })).door.audio
				.value,
			'partner'
		);
	});
	for (const state of ['opening', 'live', 'degraded']) {
		test(`${state}: LEAVE, never START`, () => {
			const s = v.boothScreen(input({ booth: booth({ state }) }));
			assert.equal(s.door.start, null);
			assert.equal(s.door.audio, null);
			assert.equal(s.door.leave.label, 'LEAVE BOOTH');
			assert.match(s.door.leave.title, /DELETE \/api\/v1\/b2b\/booth/);
		});
	}
	test('stream not open: START inert, named; a door call in flight: inert, named', () => {
		assert.match(
			v.boothScreen(input({ booth: { ...off(), stream: 'connecting' } })).door.start.disabled,
			/connecting/
		);
		assert.match(
			v.boothScreen(input({ booth: off(), busy: new Set(['door']) })).door.start.disabled,
			/engine's answer/
		);
		assert.match(
			v.boothScreen(input({ busy: new Set(['door']) })).door.leave.disabled,
			/engine's answer/
		);
	});
	test("the engine's refusal shows with its code and message", () => {
		const s = v.boothScreen(
			input({
				booth: off(),
				door: {
					audio: 'this',
					refused: { code: 'peer_refused', message: 'partner said booth_off' }
				}
			})
		);
		assert.equal(s.door.note.text, 'engine: peer refused');
		assert.match(s.door.note.title, /partner said booth_off/);
		assert.equal(
			v.boothScreen(input({ booth: off() })).door.note,
			null,
			'control: no refusal, no note'
		);
	});
	test('probe off (flag) or not run: no door at all', () => {
		assert.equal(v.boothScreen(input({ probe: { kind: 'off', reason: 'flag off' } })).door, null);
		assert.equal(v.boothScreen(input({ probe: { kind: 'unknown' } })).door, null);
	});
});
