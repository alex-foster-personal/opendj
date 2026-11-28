// requirement: B2BBOOTH-20
// requirement: B2BBOOTH-21
// requirement: B2BBOOTH-22
// requirement: B2BBOOTH-25
// requirement: B2BBOOTH-27
// requirement: B2BBOOTH-29
// requirement: B2BBOOTH-32
// requirement: B2BBOOTH-33
// requirement: B2BBOOTH-35
// requirement: B2BBOOTH-36
// requirement: B2BBOOTH-105
// requirement: B2BBOOTH-112
// [if] a committed play is ahead of this laptop's schedule time [then] it is placed at that instant from the committed position (exact seek), counted on time
// [if] it has passed [then] it starts at the earliest time from where it would be by now, counted late with its lateness
// [if] a committed pause is ahead [then] it is issued so it lands at that instant, after a wait; late, at once
// [if] there is no audio clock [then] it applies on arrival, counted unknown
// [if] this laptop proposes PLAY [then] at_link_us is Link now plus its own time to audible, the late-apply lead and the partner margin
// [if] the control laptop re-seeks its cue render [then] it lands on the audio laptop's position at the instant the seek is heard (the engine's schedule time), never a fixed lead
// [if] the engine refuses a proposal (now, or later by pid) [then] its reason shows on that op's unit, marked engine; an unknown pid lands on booth
// [if] a new epoch begins [then] the newest-wins table starts again, so the partner's cseq 1 applies
// [if] a position arrives with clock unknown [then] it is not shown, and counted
// [if] the engine has not named a side or role [then] the booth is not live here (room output untouched, input local)
// [if] the control laptop is live and its DJ moves a fader [then] the fader control goes out and the knob stays put
// [if] the control laptop goes live [then] its room output (Speakers) is set off ONCE; the audio laptop and two outputs mode set it on; a DJ override holds until the role changes
// [if] its DJ presses PLAY on an empty booth deck [then] a play op is proposed and the local engine is never called (no "no track loaded" failure)
// [if] the booth is off [then] the same PLAY reaches the local engine and fails loudly (the gate is what consumed it)
// [if] the audio laptop receives a committed op or a control [then] it runs through the same dispatcher as a click, past the gate
// [if] the partner holds the strip [then] the fader input is refused with held_by_partner, the mixer is unchanged and the reason is on the refusal store
// [if] a committed PAUSE or PLAY on deck 2 waits for a load still resolving on deck 1 [then] fail (#16199: one queue per deck)
// [if] a committed PLAY on deck 1 runs before that deck's own pending load finished [then] fail
// [if] the mirror uninstalls during a pending resolve or a timed wait and the load, PLAY or seek still lands later [then] fail
// [if] a new epoch begins during a pending resolve and the old load lands [then] fail
// [if] a fresh install after an uninstall cannot apply its own committed load [then] fail
// [if] the audio laptop ticks [then] it sends one position sample per loaded deck at 20 Hz, and a paused deck at 2 Hz with rate 0
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
let uninstallIpc;

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/booth-mirror-entry.ts');
	globalThis.window = {};
	globalThis.location = { search: '' };
	uninstallIpc = m.installPerformanceBrowserIpc();
});
after(() => uninstallIpc?.());

const TRACK = {
	sha256: 'a'.repeat(64),
	bytes: 10,
	title: 't',
	artist: 'a',
	bpm: 120,
	key: '8A',
	duration_s: 300,
	owner_track_id: 'o1'
};

function fakeFeed({
	side = 'joiner',
	role = 'control',
	state = 'live',
	two_outputs = false,
	holders = {},
	locked = {},
	caught = null
} = {}) {
	const listeners = { committed: [], control: [], position: [], state: [], epoch: [], refusal: [] };
	const on = (key) => (cb) => {
		listeners[key].push(cb);
		return () => listeners[key].splice(listeners[key].indexOf(cb), 1);
	};
	const feed = {
		proposals: [],
		controls: [],
		positions: [],
		snap: { state, side, role, two_outputs },
		holders,
		snapshot: () => feed.snap,
		unit: (u) => ({
			holder: u in feed.holders ? feed.holders[u] : feed.snap.side,
			locked: locked[u] === true
		}),
		proposeResult: { refused: null, pid: null },
		propose: async (op) => {
			feed.proposals.push(op);
			return feed.proposeResult;
		},
		sendControl: (c) => feed.controls.push(c),
		sendPosition: (p) => feed.positions.push({ ...p }),
		caught: caught ?? { seq: 0, ops: [], controls: [], positions: [], side },
		catchUps: 0,
		catchUp: () => {
			feed.catchUps += 1;
			return feed.caught;
		},
		seq: caught?.seq ?? 0,
		onCommitted: on('committed'),
		onControl: on('control'),
		onPosition: on('position'),
		onStateChange: on('state'),
		onEpoch: on('epoch'),
		onRefusal: on('refusal'),
		emitEpoch: () => listeners.epoch.forEach((cb) => cb()),
		emitRefusal: (reason, pid) => listeners.refusal.forEach((cb) => cb(reason, pid)),
		emitCommitted: (op, seq = ++feed.seq) => listeners.committed.forEach((cb) => cb(op, seq)),
		emitControl: (c, trace) => listeners.control.forEach((cb) => cb(c, trace)),
		emitPosition: (p) => listeners.position.forEach((cb) => cb(p)),
		setState: (patch) => {
			feed.snap = { ...feed.snap, ...patch };
			listeners.state.forEach((cb) => cb());
		}
	};
	return feed;
}

function manualTicker() {
	const t = { run: null, ms: null, stopped: false };
	t.start = (ms, run) => {
		t.ms = ms;
		t.run = run;
		return { home: 'page', stop: () => (t.stopped = true) };
	};
	return t;
}

function deps(overrides = {}) {
	const ticker = overrides.ticker ?? manualTicker();
	const masterOut = [];
	return {
		ticker,
		masterOut,
		deps: {
			linkNowUs: () => 5_000_000,
			describeTrack: async () => TRACK,
			resolveLoad: async () => 'sid-local',
			startTicker: ticker.start,
			outputStamp: () => ({ contextTime: 1, performanceTime: 1000 }),
			enginePosition: () => ({ ms: 0, rate: 0 }),
			nowPerfMs: () => 1000,
			setLockTrim: async () => {},
			lockSeek: async () => {},
			seekLandingDelayMs: () => 20,
			tempoAt: () => 1,
			setMasterOut: async (on) => masterOut.push(on),
			...overrides.deps
		}
	};
}

function resetMixer() {
	for (const deck of [1, 2, 3, 4]) {
		Object.assign(m.mixerState.channels[deck], {
			trim: 0.5,
			eq_low: 0.5,
			eq_mid: 0.5,
			eq_high: 0.5,
			filter: 0.5,
			fader: 1,
			assign: 'THRU',
			cue_enabled: false
		});
	}
	m.mixerState.crossfader = 0.5;
	m.mixerState.master = 1;
}

let handle = null;
beforeEach(() => {
	handle?.uninstall();
	handle = null;
	resetMixer();
});
after(() => handle?.uninstall());

describe('B2BBOOTH-20 control laptop: input becomes an op or a control, never a main-output render', () => {
	test('fader: the control goes out, runs locally for the knob, and the main path is silent', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		const result = await m.runPerformanceCommandFromUi({ type: 'fader', deck: 3, value: 0.4 });
		assert.deepEqual(result, { ok: true });
		assert.equal(feed.controls.length, 1);
		assert.deepEqual(
			feed.controls[0],
			{ unit: 'strip:3', ctl: 'fader', value: 0.4 },
			'the engine stamps cseq and Link time'
		);
		assert.equal(m.mixerState.channels[3].fader, 0.4, 'the knob stays where the hand put it');
	});

	test('PLAY on an empty booth deck is proposed and never reaches the local engine', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		const result = await m.runPerformanceCommandFromUi({ type: 'play', deck: 2, playing: true });
		assert.deepEqual(result, { ok: true });
		assert.equal(feed.proposals.length, 1);
		assert.equal(feed.proposals[0].op, 'play');
		assert.equal(m.deckStates[2].playing, false);
	});

	test('control: with the booth off the same PLAY reaches the engine and fails loudly', async () => {
		const feed = fakeFeed({ state: 'off' });
		handle = m.installBoothMirror(feed, deps().deps);
		await assert.rejects(() =>
			m.dispatchPerformanceCommand({ type: 'play', deck: 2, playing: true })
		);
		assert.equal(feed.proposals.length, 0);
	});

	test('a load is described by the binding and proposed with the track', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		await m.dispatchPerformanceCommand({ type: 'load', deck: 4, stable_id: 'sid-mine' });
		await handle.idle();
		assert.deepEqual(feed.proposals, [{ op: 'load', deck: 4, track: TRACK }]);
		assert.equal(m.deckStates[4].stable_id, null, 'nothing loaded locally at input time');
	});
});

describe('B2BBOOTH-16134e one shared controller: touching a unit nobody holds takes it', () => {
	// [if] a fader on a strip nobody holds is refused "grab it first" [then] a DJ cannot just move it, as on one controller
	// [if] the touch is lost once the grab lands [then] the first move never happens
	// [if] a unit the PARTNER holds is taken by a touch [then] the grab lease means nothing
	test('the touch asks for the grab, then runs as a control once this side holds the strip', async () => {
		const feed = fakeFeed({ holders: { 'strip:2': null } });
		handle = m.installBoothMirror(feed, deps().deps);
		const result = await m.runPerformanceCommandFromUi({ type: 'fader', deck: 2, value: 0.3 });
		assert.deepEqual(result, { ok: true }, 'the touch is taken, not refused');
		assert.deepEqual(feed.proposals, [
			{ op: 'grab', unit: 'strip:2', phase: 'ask', reason: 'unheld' }
		]);
		assert.equal(feed.controls.length, 0, 'nothing is sent before the grab lands');
		feed.holders['strip:2'] = feed.snap.side;
		feed.setState({});
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.deepEqual(
			feed.controls,
			[{ unit: 'strip:2', ctl: 'fader', value: 0.3 }],
			'the touch replays once held'
		);
	});

	test('a unit the partner holds still refuses, and asks for nothing', async () => {
		const feed = fakeFeed({ holders: { 'strip:2': 'inviter' } });
		handle = m.installBoothMirror(feed, deps().deps);
		const result = await m.runPerformanceCommandFromUi({ type: 'fader', deck: 2, value: 0.3 });
		assert.equal(result.ok, false);
		assert.equal(result.reason, 'booth_refused');
		assert.deepEqual(feed.proposals, []);
	});
});

describe('B2BBOOTH-32 the room output default: master off never touches cue', () => {
	test('the control laptop going live sets its room output off once', async () => {
		const d = deps();
		handle = m.installBoothMirror(fakeFeed(), d.deps);
		await handle.idle();
		assert.deepEqual(d.masterOut, [false]);
		assert.equal(m.boothMirrorSnapshot().master_out_default, false);
	});

	test('the audio laptop and two outputs mode keep the room output on', async () => {
		let d = deps();
		handle = m.installBoothMirror(fakeFeed({ role: 'audio' }), d.deps);
		await handle.idle();
		assert.deepEqual(d.masterOut, [true]);
		handle.uninstall();
		d = deps();
		handle = m.installBoothMirror(fakeFeed({ role: 'control', two_outputs: true }), d.deps);
		await handle.idle();
		assert.deepEqual(d.masterOut, [true]);
	});

	test('edge-triggered: unrelated state changes never re-apply, so a DJ who raised it keeps it', async () => {
		const d = deps();
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, d.deps);
		feed.setState({ state: 'degraded' });
		feed.setState({ state: 'live' });
		feed.setState({ side: 'joiner' });
		await handle.idle();
		assert.deepEqual(d.masterOut, [false], 'one default, not one per state change');
		// Control: a role edge does re-apply.
		feed.setState({ role: 'audio' });
		feed.setState({ two_outputs: true });
		feed.setState({ role: 'control' });
		await handle.idle();
		assert.deepEqual(
			d.masterOut,
			[false, true],
			'role audio -> on; two outputs and back to control keeps on (two outputs wins)'
		);
		feed.setState({ two_outputs: false });
		await handle.idle();
		assert.deepEqual(d.masterOut, [false, true, false]);
	});

	test('booth off: nothing applied, and leaving the booth never raises the room output', async () => {
		const d = deps();
		const feed = fakeFeed({ state: 'off' });
		handle = m.installBoothMirror(feed, d.deps);
		await handle.idle();
		assert.deepEqual(d.masterOut, []);
		feed.setState({ state: 'live' });
		feed.setState({ state: 'off' });
		await handle.idle();
		handle.uninstall();
		handle = null;
		assert.deepEqual(
			d.masterOut,
			[false],
			'only the live edge applied; off and uninstall leave it'
		);
	});

	test('a failed room output write is counted and named, never swallowed', async () => {
		const d = deps({
			deps: {
				setMasterOut: async () => {
					throw new Error('PUT /api/v1/b2b/speakers: HTTP 503');
				}
			}
		});
		handle = m.installBoothMirror(fakeFeed(), d.deps);
		await handle.idle();
		const snap = m.boothMirrorSnapshot();
		assert.equal(snap.counters.apply_errors, 1);
		assert.match(snap.last_apply_error, /speakers: HTTP 503/);
	});

	test('cue volume, cue mix and the channel cue stay local and are never sent', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		for (const command of [
			{ type: 'headphone_level', value: 0.3 },
			{ type: 'headphone_mix', value: 0.2 },
			{ type: 'channel_cue', deck: 2, enabled: true }
		]) {
			assert.deepEqual(await m.runPerformanceCommandFromUi(command), { ok: true }, command.type);
		}
		assert.deepEqual(feed.controls, []);
		assert.deepEqual(feed.proposals, []);
		assert.equal(m.mixerState.headphones.level, 0.3, 'ran locally');
		assert.equal(m.mixerState.headphones.mix, 0.2);
		assert.equal(m.mixerState.channels[2].cue_enabled, true);
		// Control: the booth master fader IS shared (master_gain).
		assert.deepEqual(await m.runPerformanceCommandFromUi({ type: 'master_volume', value: 0.7 }), {
			ok: true
		});
		assert.deepEqual(
			feed.controls.map((c) => c.ctl),
			['master_gain']
		);
	});
});

describe('B2BBOOTH-33 the quality hook exists only under ?booth_quality=1', () => {
	const sample = { deck: 2, pos_frames: 480_000, at_link_us: 4_990_000, rate: 1 };

	test('with the param, shown(deck) is the drawn playhead in frames at Link now; uninstall removes it', () => {
		globalThis.location = { search: '?booth_quality=1' };
		try {
			const feed = fakeFeed();
			handle = m.installBoothMirror(feed, deps().deps);
			const hook = globalThis.__odjBoothQuality;
			assert.deepEqual(hook.decks, [1, 2, 3, 4]);
			assert.equal(hook.shown(2), undefined, 'no sample yet: nothing drawn');
			feed.emitPosition(sample);
			// 10 ms after the sample at rate 1: 480 frames on.
			assert.equal(hook.shown(2), 480_480);
			assert.equal(
				hook.shown(2),
				handle.displayPositionMs(2, 5_000_000) * 48,
				'the same extrapolation the display draws'
			);
			handle.uninstall();
			handle = null;
			assert.equal(globalThis.__odjBoothQuality, undefined);
		} finally {
			globalThis.location = { search: '' };
		}
	});

	test('B2BBOOTH-106 with the param, each received control keeps its hops; the applied stamp lands after the command', async () => {
		globalThis.location = { search: '?booth_quality=1' };
		try {
			let now = 5_000_000;
			const feed = fakeFeed({ role: 'audio', side: 'inviter' });
			handle = m.installBoothMirror(feed, deps({ deps: { linkNowUs: () => (now += 1000) } }).deps);
			feed.emitControl(
				{ unit: 'strip:2', ctl: 'fader', value: 0.3, cseq: 1, at_link_us: 1 },
				{ page_us: 4_990_000, engine_us: 4_992_000, peer_us: 4_995_000 }
			);
			await handle.idle();
			const [hop] = globalThis.__odjBoothQuality.controlHops();
			assert.deepEqual(
				{ ...hop, received_us: null, applied_us: null },
				{
					unit: 'strip:2',
					ctl: 'fader',
					value: 0.3,
					cseq: 1,
					page_us: 4_990_000,
					engine_us: 4_992_000,
					peer_us: 4_995_000,
					received_us: null,
					applied_us: null
				}
			);
			assert.ok(hop.received_us !== null && hop.applied_us > hop.received_us, JSON.stringify(hop));
			assert.equal(m.mixerState.channels[2].fader, 0.3);
		} finally {
			globalThis.location = { search: '' };
		}
	});

	test('without the param (or any other value) nothing is defined', () => {
		for (const search of [undefined, '', '?booth_quality=0']) {
			if (search === undefined) globalThis.location = { search: '' };
			else globalThis.location = { search };
			handle = m.installBoothMirror(fakeFeed(), deps().deps);
			assert.equal('__odjBoothQuality' in globalThis, false, String(search));
			handle.uninstall();
			handle = null;
		}
		globalThis.location = { search: '' };
	});
});

describe('B2BBOOTH-21 audio laptop: committed ops and controls drive the engine as a click', () => {
	test('a received fader control lands in the mixer exactly as a local fader command', async () => {
		const feed = fakeFeed({ role: 'audio', side: 'inviter' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitControl({ unit: 'strip:2', ctl: 'fader', value: 0.25, cseq: 1, at_link_us: 1 });
		feed.emitControl({ unit: 'xfader', ctl: 'xfader', value: 0.75, cseq: 1, at_link_us: 1 });
		await handle.idle();
		assert.equal(m.mixerState.channels[2].fader, 0.25);
		assert.equal(m.mixerState.crossfader, 0.75);
		assert.equal(feed.controls.length, 0, 'an applied control is never sent back');
	});

	test('a received pitch bend is applied, never sent back', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitControl({ unit: 'deck:1', ctl: 'pitch_bend', value: 1.03, cseq: 1, at_link_us: 1 });
		await handle.idle();
		assert.equal(feed.controls.length, 0);
		// main's engine takes a bend on a stopped deck without error (it holds no trim)
		assert.equal(m.boothMirrorSnapshot().last_apply_error, null);
		// a bend past the engine's trim limit: the engine's own jog-trim refusal proves the bend reached it
		feed.emitControl({ unit: 'deck:1', ctl: 'pitch_bend', value: 1.5, cseq: 2, at_link_us: 1 });
		await handle.idle();
		assert.equal(feed.controls.length, 0);
		assert.match(m.boothMirrorSnapshot().last_apply_error, /tempo trim jog on deck 1/);
	});

	test('an older cseq is dropped', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitControl({ unit: 'strip:1', ctl: 'eq.low', value: 0.9, cseq: 2, at_link_us: 1 });
		feed.emitControl({ unit: 'strip:1', ctl: 'eq.low', value: 0.1, cseq: 1, at_link_us: 1 });
		await handle.idle();
		assert.equal(m.mixerState.channels[1].eq_low, 0.9);
		assert.equal(m.boothMirrorSnapshot().counters.controls_dropped, 1);
	});

	test('a committed op passes the same dispatcher past the gate and reaches the engine', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitCommitted({ op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 });
		await handle.idle();
		// Deck 1 is empty in this bundle: the ENGINE's own refusal proves the op reached it.
		const err = m.boothMirrorSnapshot().last_apply_error;
		assert.ok(err !== null, 'apply error recorded');
		assert.doesNotMatch(err, /shared booth/, 'not refused by the booth gate');
		assert.equal(
			feed.proposals.filter((p) => p.op !== 'ready').length,
			0,
			'not re-proposed (the audio page only reports readiness, B2BBOOTH-124)'
		);
	});

	test('a committed load resolves the track and dispatches load with the local stable_id', async () => {
		const resolved = [];
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(
			feed,
			deps({
				deps: {
					resolveLoad: async (track) => {
						resolved.push(track);
						throw new Error('receiving 40%');
					}
				}
			}).deps
		);
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK });
		await handle.idle();
		assert.deepEqual(resolved, [TRACK]);
		assert.match(
			m.boothMirrorSnapshot().decks[3].resolve,
			/receiving 40%/,
			'the deck shows the reason, never another track'
		);
	});

	test('the gate is bypassed only for applied commands: dispatchBoothAppliedCommand never asks the gate', async () => {
		const asked = [];
		const uninstall = m.installPerformanceBoothGate({
			route: (c) => (asked.push(c.type), { kind: 'refused', reason: 'test gate' })
		});
		try {
			await m.dispatchBoothAppliedCommand({ type: 'fader', deck: 1, value: 0.3 });
			assert.deepEqual(asked, []);
			assert.equal(m.mixerState.channels[1].fader, 0.3);
			await assert.rejects(
				() => m.dispatchPerformanceCommand({ type: 'fader', deck: 1, value: 0.6 }),
				/test gate/
			);
			assert.deepEqual(asked, ['fader']);
			assert.equal(m.mixerState.channels[1].fader, 0.3);
		} finally {
			uninstall();
		}
	});
});

describe('B2BBOOTH-22 a unit held by the other side ignores local input with a reason', () => {
	test('fader on a strip the partner holds: refused, mixer unchanged, reason exposed', async () => {
		const feed = fakeFeed({ holders: { 'strip:1': 'inviter' } });
		handle = m.installBoothMirror(feed, deps().deps);
		const result = await m.runPerformanceCommandFromUi({ type: 'fader', deck: 1, value: 0 });
		assert.equal(result.ok, false);
		assert.equal(result.reason, 'booth_refused');
		assert.equal(m.mixerState.channels[1].fader, 1);
		assert.equal(feed.controls.length, 0);
		assert.equal(m.boothMirrorRefusals['strip:1'].reason, 'held_by_partner');
	});

	test('an agent order gets the reason in its error', async () => {
		const feed = fakeFeed({ holders: { 'deck:4': 'inviter' } });
		handle = m.installBoothMirror(feed, deps().deps);
		await assert.rejects(
			() => m.dispatchPerformanceCommand({ type: 'cue', deck: 4 }),
			/deck:4 is held by the inviter/
		);
	});

	test('a jog bend on a deck the partner holds throws (the bend is refused), and a spring-back to 1 never does', async () => {
		const feed = fakeFeed({ holders: { 'deck:2': 'inviter' } });
		handle = m.installBoothMirror(feed, deps().deps);
		await assert.rejects(() => m.setDeckTempoOffset(2, 'jog', 1.04), /held by the inviter/);
		await m.setDeckTempoOffset(2, 'jog', 1);
	});
});

describe('B2BBOOTH-29 jog bends are pitch_bend controls', () => {
	test('a bend on a held deck sends pitch_bend before the engine applies it', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		// the local deck is not playing: main's engine holds no trim for it, but the tap still sent it first
		await m.setDeckTempoOffset(1, 'jog', 1.04);
		assert.deepEqual(
			feed.controls.map((c) => [c.unit, c.ctl, c.value]),
			[['deck:1', 'pitch_bend', 1.04]]
		);
	});
});

describe('B2BBOOTH-25 audio laptop position samples', () => {
	test('20 Hz for a playing deck, 2 Hz with rate 0 for a paused loaded deck, nothing for an empty deck', () => {
		const { ticker, deps: d } = deps();
		const feed = fakeFeed({ role: 'audio' });
		const saved = { 1: { ...m.deckStates[1] }, 2: { ...m.deckStates[2] } };
		Object.assign(m.deckStates[1], { stable_id: 'p', playing: true, position_ms: 0 });
		Object.assign(m.deckStates[2], { stable_id: 'q', playing: false, position_ms: 1500 });
		try {
			handle = m.installBoothMirror(feed, {
				...d,
				enginePosition: (deck) => ({ ms: deck === 1 ? 10_000 : 1500, rate: deck === 1 ? 1.02 : 0 })
			});
			assert.equal(ticker.ms, 50);
			for (let i = 0; i < 10; i += 1) ticker.run();
			const deck1 = feed.positions.filter((p) => p.deck === 1);
			const deck2 = feed.positions.filter((p) => p.deck === 2);
			assert.equal(deck1.length, 10);
			assert.equal(deck2.length, 1);
			assert.deepEqual(deck1[0], {
				deck: 1,
				pos_frames: 480_000,
				at_link_us: 5_000_000,
				rate: 1.02
			});
			assert.equal(deck2[0].rate, 0);
			assert.equal(feed.positions.filter((p) => p.deck === 3).length, 0);
		} finally {
			Object.assign(m.deckStates[1], saved[1]);
			Object.assign(m.deckStates[2], saved[2]);
		}
	});

	test('the control laptop sends no samples and stops the ticker on uninstall', () => {
		const { ticker, deps: d } = deps();
		handle = m.installBoothMirror(fakeFeed({ role: 'control' }), d);
		assert.equal(ticker.run, null, 'no sampler on the control laptop');
		handle.uninstall();
		handle = null;
		const t2 = manualTicker();
		handle = m.installBoothMirror(fakeFeed({ role: 'audio' }), { ...d, startTicker: t2.start });
		handle.uninstall();
		handle = null;
		assert.equal(t2.stopped, true);
	});

	test('no output timestamp: no sample, counted UNKNOWN, never a guessed time', () => {
		const { ticker, deps: d } = deps();
		const feed = fakeFeed({ role: 'audio' });
		Object.assign(m.deckStates[1], { stable_id: 'p', playing: true });
		try {
			handle = m.installBoothMirror(feed, {
				...d,
				outputStamp: () => null,
				enginePosition: () => ({ ms: 0, rate: 1 })
			});
			ticker.run();
			assert.equal(feed.positions.length, 0);
			assert.equal(m.boothMirrorSnapshot().counters.samples_unknown, 1);
		} finally {
			Object.assign(m.deckStates[1], { stable_id: null, playing: false });
		}
	});
});

describe('B2BBOOTH-27 control laptop display and cue lock from samples', () => {
	test('samples feed the display; the snapshot shows the extrapolated position and staleness', () => {
		const feed = fakeFeed({ role: 'control' });
		let now = 5_000_000;
		handle = m.installBoothMirror(feed, deps({ deps: { linkNowUs: () => now } }).deps);
		feed.emitPosition({ deck: 2, pos_frames: 480_000, at_link_us: 4_990_000, rate: 1 });
		assert.equal(handle.displayPositionMs(2, 5_000_000), 10_010);
		assert.equal(m.boothMirrorSnapshot().decks[2].stale, false);
		now = 7_100_000;
		assert.equal(m.boothMirrorSnapshot().decks[2].stale, true);
	});
});

describe('B2BBOOTH-27 the local headphone cue render is position-locked', () => {
	function lockRig(localMs, landingMs = 75, heardPerfMs = 1000) {
		const calls = [];
		const feed = fakeFeed({ role: 'control' });
		const { deps: d } = deps({
			deps: {
				linkNowUs: () => 5_000_000,
				nowPerfMs: () => 1000,
				outputStamp: () => ({ contextTime: 2, performanceTime: heardPerfMs }),
				enginePosition: () => ({ ms: localMs, rate: 1 }),
				setLockTrim: async (deck, offset) => calls.push(['trim', deck, offset]),
				lockSeek: async (deck, ms) => calls.push(['seek', deck, ms]),
				seekLandingDelayMs: () => landingMs
			}
		});
		return { calls, feed, d };
	}
	function withPlayingDeck(deck, run) {
		const saved = { ...m.deckStates[deck] };
		Object.assign(m.deckStates[deck], { stable_id: 'cue-local', playing: true });
		return Promise.resolve(run()).finally(() => Object.assign(m.deckStates[deck], saved));
	}
	// remote: 10 000 ms at Link 5 s, rate 1
	const sample = { deck: 3, pos_frames: 480_000, at_link_us: 5_000_000, rate: 1 };

	test('1 ms off: nothing', () =>
		withPlayingDeck(3, () => {
			const { calls, feed, d } = lockRig(10_001);
			handle = m.installBoothMirror(feed, d);
			feed.emitPosition(sample);
			assert.deepEqual(calls, []);
			assert.equal(m.boothMirrorSnapshot().decks[3].lock_error_ms, 1);
		}));

	test('30 ms ahead: a 0.5% slow trim through the boothLock offset', () =>
		withPlayingDeck(3, () => {
			const { calls, feed, d } = lockRig(10_030);
			handle = m.installBoothMirror(feed, d);
			feed.emitPosition(sample);
			assert.deepEqual(calls, [['trim', 3, 0.995]]);
			assert.equal(m.boothMirrorSnapshot().counters.lock_trims, 1);
		}));

	test('60 ms behind: one seek to where the remote will be when the seek is HEARD here', async () =>
		withPlayingDeck(3, async () => {
			// B2BBOOTH-105: the instant heard now was output 10 ms ago (page clock), and the engine says a
			// seek issued now is heard 75 ms after it: the remote at Link 4.99 s + 75 ms = 10 065 ms.
			const { calls, feed, d } = lockRig(9_940, 75, 990);
			handle = m.installBoothMirror(feed, d);
			feed.emitPosition(sample);
			feed.emitPosition({ ...sample, at_link_us: 5_000_001, pos_frames: 480_000 });
			await new Promise((r) => setTimeout(r, 0));
			assert.deepEqual(
				calls.map(([kind, deck, value]) => [kind, deck, Math.round(value * 100) / 100]),
				[
					['trim', 3, 1],
					['seek', 3, 10_065]
				]
			);
			assert.equal(
				m.boothMirrorSnapshot().counters.lock_seeks,
				1,
				'a second sample during the seek does not seek again'
			);
		}));

	test('a seek with no engine landing time is not guessed: refused by name, counted', async () =>
		withPlayingDeck(3, async () => {
			const { calls, feed, d } = lockRig(9_940, null);
			handle = m.installBoothMirror(feed, d);
			feed.emitPosition(sample);
			await new Promise((r) => setTimeout(r, 0));
			assert.deepEqual(calls, [['trim', 3, 1]]);
			assert.match(m.boothMirrorSnapshot().last_apply_error, /no audio clock to place a seek/);
		}));

	test('the audio laptop never locks (it is the reference)', () =>
		withPlayingDeck(3, () => {
			const { calls, d } = lockRig(9_000);
			const feed = fakeFeed({ role: 'audio' });
			handle = m.installBoothMirror(feed, d);
			feed.emitPosition(sample);
			assert.deepEqual(calls, []);
		}));
});

describe('B2BBOOTH-36 engine refusal reasons reach the unit', () => {
	test('an immediate engine refusal of a proposal lands on its deck, marked engine', async () => {
		const feed = fakeFeed();
		feed.proposeResult = { refused: 'not_holder', pid: null };
		handle = m.installBoothMirror(feed, deps().deps);
		await m.runPerformanceCommandFromUi({ type: 'play', deck: 2, playing: true });
		await handle.idle();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(m.boothMirrorRefusals['deck:2'].source, 'engine');
		assert.equal(m.boothMirrorRefusals['deck:2'].reason, 'not_holder');
		assert.match(m.boothMirrorRefusals['deck:2'].detail, /refused play: not_holder/);
		assert.equal(m.boothMirrorSnapshot().counters.engine_refusals, 1);
	});

	test('a later refusal by pid (the inviter answered the joiner) lands on the proposing deck', async () => {
		const feed = fakeFeed();
		feed.proposeResult = { refused: null, pid: 7 };
		handle = m.installBoothMirror(feed, deps().deps);
		await m.runPerformanceCommandFromUi({ type: 'cue', deck: 3 });
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(
			m.boothMirrorRefusals['deck:3'],
			undefined,
			'no refusal before the engine says so'
		);
		feed.emitRefusal('clock_unknown', 7);
		assert.equal(m.boothMirrorRefusals['deck:3'].reason, 'clock_unknown');
		assert.match(m.boothMirrorRefusals['deck:3'].detail, /refused cue/);
	});

	test('a refusal naming no proposal of ours lands on booth, never on a guessed deck', async () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitRefusal('not_holder', null);
		feed.emitRefusal('stale_epoch', 99);
		assert.equal(m.boothMirrorRefusals.booth.reason, 'stale_epoch');
		assert.equal(Object.keys(m.boothMirrorRefusals).filter((k) => k.startsWith('deck:')).length, 0);
	});

	test('a local refusal is marked local (the pushed lease view said no before sending)', async () => {
		handle = m.installBoothMirror(fakeFeed({ holders: { 'strip:1': 'inviter' } }), deps().deps);
		await m
			.runPerformanceCommandFromUi({ type: 'fader', deck: 1, value: 0.3 })
			.catch(() => undefined);
		assert.equal(m.boothMirrorRefusals['strip:1'].source, 'local');
	});
});

describe('B2BBOOTH-35 the mirror on the engine stream', () => {
	test("a new epoch restarts newest-wins: the partner's cseq 1 applies again", async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitControl({ unit: 'strip:1', ctl: 'fader', value: 0.3, cseq: 5, at_link_us: 1 });
		await handle.idle();
		feed.setState({ state: 'degraded' }); // a state or units change is not an epoch
		feed.setState({ state: 'live' });
		feed.emitControl({ unit: 'strip:1', ctl: 'fader', value: 0.7, cseq: 1, at_link_us: 1 });
		await handle.idle();
		assert.equal(
			m.mixerState.channels[1].fader,
			0.3,
			'control: same epoch, cseq 1 after 5 is dropped'
		);
		feed.emitEpoch();
		feed.emitControl({ unit: 'strip:1', ctl: 'fader', value: 0.7, cseq: 1, at_link_us: 1 });
		await handle.idle();
		assert.equal(m.mixerState.channels[1].fader, 0.7);
	});

	test('a position with clock unknown is not shown, and counted', () => {
		const feed = fakeFeed();
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitPosition({
			deck: 2,
			pos_frames: 480_000,
			at_link_us: 4_990_000,
			rate: 1,
			clock: 'unknown'
		});
		assert.equal(m.boothMirrorSnapshot().decks[2].display_ms, null);
		assert.equal(m.boothMirrorSnapshot().counters.positions_clock_unknown, 1);
		feed.emitPosition({ deck: 2, pos_frames: 480_000, at_link_us: 4_990_000, rate: 1 });
		assert.notEqual(
			m.boothMirrorSnapshot().decks[2].display_ms,
			null,
			'control: the same sample with a clock is shown'
		);
	});

	test('no side or role named yet: not live, input local, room output untouched', async () => {
		const d = deps();
		const feed = fakeFeed({ side: null, role: null });
		handle = m.installBoothMirror(feed, d.deps);
		await handle.idle();
		assert.deepEqual(d.masterOut, []);
		await m.runPerformanceCommandFromUi({ type: 'fader', deck: 1, value: 0.2 });
		assert.deepEqual(feed.controls, []);
		assert.equal(m.mixerState.channels[1].fader, 0.2);
		feed.setState({ side: 'joiner', role: 'control' });
		await handle.idle();
		assert.deepEqual(d.masterOut, [false], 'control: once named, the default lands');
	});
});

describe('B2BBOOTH-100 a (re)install rebuilds the decks from the catch-up, once', () => {
	// requirement: B2BBOOTH-100
	// requirement: B2BBOOTH-102
	const TRACK2 = { ...TRACK, sha256: 'c'.repeat(64), owner_track_id: 'o9' };
	const own = {
		side: 'joiner',
		unit: 'strip:3',
		ctl: 'fader',
		value: 0.2,
		cseq: 5,
		at_link_us: 10
	};
	const partner = {
		side: 'inviter',
		unit: 'strip:1',
		ctl: 'eq.low',
		value: 0.9,
		cseq: 2,
		at_link_us: 11
	};
	const caughtWith = (ops, extra = {}) => ({
		seq: ops.length,
		ops: ops.map((op, i) => ({ seq: i + 1, op })),
		controls: [],
		positions: [],
		side: 'joiner',
		...extra
	});

	test('the reloaded page resolves the logged track, and both sides controls land in the mixer', async () => {
		const resolved = [];
		const caught = caughtWith(
			[
				{ op: 'load', deck: 3, track: TRACK },
				{ op: 'play', deck: 3, at_link_us: 4_000_000, pos_frames: 0 }
			],
			{ controls: [own, partner] }
		);
		const feed = fakeFeed({ caught });
		handle = m.installBoothMirror(
			feed,
			deps({ deps: { resolveLoad: async (track) => (resolved.push(track), 'sid-local') } }).deps
		);
		await handle.idle();
		assert.equal(feed.catchUps, 1);
		assert.deepEqual(resolved, [TRACK], 'the logged track, once');
		assert.equal(
			m.mixerState.channels[3].fader,
			0.2,
			'this laptop own value (the reload lost it too)'
		);
		assert.equal(m.mixerState.channels[1].eq_low, 0.9, 'the partner value');
		const snap = m.boothMirrorSnapshot();
		assert.deepEqual(snap.rebuild, { state: 'done', from_seq: 2, decks: [3] });
		assert.equal(snap.counters.rebuild_controls, 2);
	});

	test('live ops the catch-up already reflects are dropped and counted; the next seq applies', async () => {
		const resolved = [];
		const feed = fakeFeed({ caught: caughtWith([{ op: 'load', deck: 3, track: TRACK }]) });
		handle = m.installBoothMirror(
			feed,
			deps({
				deps: { resolveLoad: async (track) => (resolved.push(track.owner_track_id), 'sid-local') }
			}).deps
		);
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK }, 1);
		await handle.idle();
		assert.deepEqual(resolved, ['o1'], 'seq 1 is in the catch-up: not applied a second time');
		assert.equal(m.boothMirrorSnapshot().counters.ops_already_applied, 1);
		feed.emitCommitted({ op: 'load', deck: 4, track: TRACK2 }, 2);
		await handle.idle();
		assert.deepEqual(resolved, ['o1', 'o9'], 'control: the next seq applies');
		// A new epoch starts the seq again: its seq 1 applies.
		feed.emitEpoch();
		feed.emitCommitted({ op: 'load', deck: 1, track: TRACK }, 1);
		await handle.idle();
		assert.deepEqual(resolved, ['o1', 'o9', 'o1']);
	});

	test('a live partner control received during the rebuild is not overwritten by the older catch-up value', async () => {
		let release;
		const gate = new Promise((resolve) => (release = resolve));
		const feed = fakeFeed({
			caught: caughtWith([{ op: 'load', deck: 3, track: TRACK }], { controls: [partner] })
		});
		handle = m.installBoothMirror(
			feed,
			deps({ deps: { resolveLoad: async () => (await gate, 'sid-local') } }).deps
		);
		feed.emitControl({ ...partner, value: 0.1, cseq: 3 });
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(m.mixerState.channels[1].eq_low, 0.1, 'the live value applies at once');
		release();
		await handle.idle();
		assert.equal(m.mixerState.channels[1].eq_low, 0.1, 'still the live value after the rebuild');
		feed.emitControl({ ...partner, value: 0.5, cseq: 2 });
		await handle.idle();
		assert.equal(
			m.mixerState.channels[1].eq_low,
			0.1,
			'the catch-up seeded newest-wins: a replayed cseq 2 is dropped'
		);
	});

	test('controls alone are rebuilt too, and seed newest-wins: a replayed older partner cseq is dropped', async () => {
		const feed = fakeFeed({ caught: caughtWith([], { controls: [{ ...partner, cseq: 5 }] }) });
		handle = m.installBoothMirror(feed, deps().deps);
		await handle.idle();
		assert.equal(m.mixerState.channels[1].eq_low, 0.9, 'applied with no deck to rebuild');
		assert.deepEqual(m.boothMirrorSnapshot().rebuild, { state: 'done', from_seq: 0, decks: [] });
		feed.emitControl({ ...partner, value: 0.3, cseq: 4 });
		await handle.idle();
		assert.equal(m.mixerState.channels[1].eq_low, 0.9);
		assert.equal(m.boothMirrorSnapshot().counters.controls_dropped, 1);
	});

	test('no track in the catch-up: nothing rebuilt; a booth not live yet reads it but rebuilds nothing', async () => {
		const resolved = [];
		const resolveLoad = async (track) => (resolved.push(track), 'sid-local');
		handle = m.installBoothMirror(
			fakeFeed({ caught: caughtWith([{ op: 'onair', side: 'inviter' }]) }),
			deps({ deps: { resolveLoad } }).deps
		);
		await handle.idle();
		assert.deepEqual(m.boothMirrorSnapshot().rebuild, { state: 'none', from_seq: 1, decks: [] });
		handle.uninstall();
		handle = m.installBoothMirror(
			fakeFeed({ state: 'off', caught: caughtWith([{ op: 'load', deck: 2, track: TRACK }]) }),
			deps({ deps: { resolveLoad } }).deps
		);
		await handle.idle();
		assert.deepEqual(resolved, []);
	});
});

describe('B2BBOOTH-112 committed transport runs at its at_link_us on the audio clock', () => {
	// Heard now: Link 5 s is context 1 s (performanceTime = now); a change issued now lands 20 ms later,
	// so the earliest start (plus the 10 ms late-apply lead) is Link 5.03 s.
	function rig(overrides = {}) {
		const seeks = [];
		const feed = fakeFeed({ role: 'audio', side: 'inviter' });
		const { deps: d } = deps({
			deps: {
				lockSeek: async (deck, ms) => seeks.push([deck, Math.round(ms * 10) / 10]),
				tempoAt: () => 1.5,
				...overrides
			}
		});
		handle = m.installBoothMirror(feed, d);
		return { feed, seeks };
	}

	test('ahead: placed at that instant from the committed position, counted on time', async () => {
		const { feed, seeks } = rig();
		feed.emitCommitted({ op: 'play', deck: 3, at_link_us: 5_100_000, pos_frames: 96_000 });
		await handle.idle();
		assert.deepEqual(
			seeks,
			[[3, 2000]],
			'the empty deck sits at 0: an exact seek to the committed 2000 ms'
		);
		const snap = m.boothMirrorSnapshot();
		assert.deepEqual([snap.counters.transport_on_time, snap.counters.transport_late], [1, 0]);
		assert.equal(snap.last_transport.late_ms, 0);
		assert.ok(
			Math.abs(snap.last_transport.start_context_sec - 1.1) < 1e-9,
			String(snap.last_transport.start_context_sec)
		);
		assert.doesNotMatch(
			snap.last_apply_error ?? '',
			/shared booth/,
			'the play reached the engine (which refuses the empty deck)'
		);
	});

	test('passed: the earliest start, from where it would be by now at the deck rate, counted late', async () => {
		const { feed, seeks } = rig();
		feed.emitCommitted({ op: 'play', deck: 3, at_link_us: 4_990_000, pos_frames: 96_000 });
		await handle.idle();
		assert.deepEqual(seeks, [[3, 2060]], '40 ms late at rate 1.5: 60 ms on');
		const snap = m.boothMirrorSnapshot();
		assert.deepEqual(
			[
				snap.counters.transport_on_time,
				snap.counters.transport_late,
				snap.counters.transport_late_ms_max
			],
			[0, 1, 40]
		);
		assert.ok(Math.abs(snap.last_transport.start_context_sec - 1.03) < 1e-9);
	});

	test('a pause ahead waits until it lands on the instant; a late one runs at once', async () => {
		const { feed } = rig();
		const t0 = Date.now();
		feed.emitCommitted({ op: 'pause', deck: 2, at_link_us: 5_080_000, pos_frames: 0 });
		await handle.idle();
		const waited = Date.now() - t0;
		assert.ok(waited >= 50, `issued 60 ms after now so it lands at 80 ms (waited ${waited} ms)`);
		feed.emitCommitted({ op: 'pause', deck: 2, at_link_us: 4_000_000, pos_frames: 0 });
		await handle.idle();
		const snap = m.boothMirrorSnapshot();
		assert.deepEqual([snap.counters.transport_on_time, snap.counters.transport_late], [1, 1]);
	});

	test('no audio clock: applied on arrival from the committed position, counted unknown, never a guessed time', async () => {
		const { feed, seeks } = rig({ outputStamp: () => null });
		feed.emitCommitted({ op: 'play', deck: 3, at_link_us: 4_990_000, pos_frames: 96_000 });
		await handle.idle();
		assert.deepEqual(seeks, [[3, 2000]]);
		const snap = m.boothMirrorSnapshot();
		assert.equal(snap.counters.transport_unknown, 1);
		assert.deepEqual(snap.last_transport, {
			deck: 3,
			at_link_us: 4_990_000,
			start_context_sec: null,
			late_ms: null
		});
	});

	test('a proposed PLAY is stamped ahead by this laptop time to audible, the late lead and the partner margin', async () => {
		const feed = fakeFeed({ role: 'control', side: 'joiner' });
		handle = m.installBoothMirror(feed, deps().deps);
		assert.deepEqual(
			await m.runPerformanceCommandFromUi({ type: 'play', deck: 3, playing: true }),
			{ ok: true }
		);
		assert.equal(feed.proposals.length, 1);
		assert.equal(feed.proposals[0].at_link_us, 5_000_000 + (20 + 10 + 20) * 1000);
	});
});

// requirement: B2BBOOTH-123
describe('B2BBOOTH-123 double-click load and play onto the partner deck', () => {
	test('the play is proposed AFTER the load, even while the load is still being described', async () => {
		let release;
		const described = new Promise((resolve) => (release = resolve));
		const feed = fakeFeed({ holders: { 'deck:1': 'inviter' } });
		handle = m.installBoothMirror(
			feed,
			deps({ deps: { describeTrack: async () => (await described, TRACK) } }).deps
		);
		await m.dispatchPerformanceCommand({ type: 'load', deck: 1, stable_id: 'sid-mine' });
		await m.dispatchPerformanceCommand({ type: 'play', deck: 1, playing: true });
		assert.deepEqual(feed.proposals, [], 'nothing goes out before the load is described');
		release();
		await handle.idle();
		assert.deepEqual(
			feed.proposals.map((p) => p.op),
			['load', 'play']
		);
	});

	test('once the log commits the load, a later play on a deck the partner still holds is refused again', async () => {
		const feed = fakeFeed({ holders: { 'deck:1': 'inviter' } });
		handle = m.installBoothMirror(feed, deps().deps);
		await m.dispatchPerformanceCommand({ type: 'load', deck: 1, stable_id: 'sid-mine' });
		await handle.idle();
		feed.emitCommitted({ op: 'refuse', unit: 'deck:1' });
		await handle.idle();
		await assert.rejects(() =>
			m.dispatchPerformanceCommand({ type: 'play', deck: 1, playing: true })
		);
		assert.deepEqual(
			feed.proposals.map((p) => p.op),
			['load'],
			'if a refused grab keeps the gate open then broken'
		);
	});
});

// requirement: B2BBOOTH-124
describe('B2BBOOTH-124 the audio laptop reports each deck ready for its engine', () => {
	const readies = (feed) => feed.proposals.filter((p) => p.op === 'ready');

	test('taking the audio role: every empty deck reported at seq 0, once', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		await handle.idle();
		assert.deepEqual(
			readies(feed),
			[1, 2, 3, 4].map((deck) => ({ op: 'ready', deck, seq: 0, pos_frames: 0 }))
		);
		feed.setState({});
		await handle.idle();
		assert.equal(readies(feed).length, 4, 'if every state event reports again then broken');
	});

	test('a switch to control and back to audio reports every deck again (the new audio laptop speaks)', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(feed, deps().deps);
		await handle.idle();
		feed.setState({ role: 'control' });
		await handle.idle();
		assert.equal(readies(feed).length, 4, 'control: nothing reported as the control laptop');
		feed.setState({ role: 'audio' });
		await handle.idle();
		assert.equal(readies(feed).length, 8);
	});

	test('control: a control laptop reports nothing', async () => {
		const feed = fakeFeed({ role: 'control' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK }, 7);
		await handle.idle();
		assert.deepEqual(readies(feed), []);
	});

	test('a load that resolves but fails to load into the deck is not reported ready either', async () => {
		// The success path (loaded, then reported with its seq) needs a real audio engine: the two-instance
		// test tests/b2b_e2e/test_booth_front_door_e2e.py step 37 proves it. Here the engine load itself fails.
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(
			feed,
			deps({ deps: { resolveLoad: async () => 'sid-local' } }).deps
		);
		await handle.idle();
		feed.proposals.length = 0;
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK }, 7);
		await handle.idle();
		assert.ok(
			m.boothMirrorSnapshot().last_apply_error !== null,
			'control: the deck load really failed'
		);
		assert.deepEqual(readies(feed), []);
	});

	test('a load that cannot resolve here is never reported ready (the held play keeps waiting)', async () => {
		const feed = fakeFeed({ role: 'audio' });
		handle = m.installBoothMirror(
			feed,
			deps({
				deps: {
					resolveLoad: async () => {
						throw new Error('receiving 40%');
					}
				}
			}).deps
		);
		await handle.idle();
		feed.proposals.length = 0;
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK }, 7);
		await handle.idle();
		assert.deepEqual(readies(feed), []);
	});
});

describe('B2BBOOTH-21 #16199 per-deck queues and cancelled applications', () => {
	const flush = () => new Promise((resolve) => setTimeout(resolve, 10));
	function gated() {
		let open;
		const gate = new Promise((resolve) => (open = resolve));
		const resolved = [];
		const resolveLoad = async (track) => {
			resolved.push(track.owner_track_id);
			await gate;
			return 'sid-local';
		};
		return { gate, open: () => open(), resolved, resolveLoad };
	}
	function rig(resolveLoad) {
		const seeks = [];
		const feed = fakeFeed({ role: 'audio', side: 'inviter' });
		const { deps: d } = deps({
			deps: { resolveLoad, lockSeek: async (deck, ms) => seeks.push([deck, ms]) }
		});
		handle = m.installBoothMirror(feed, d);
		return { feed, seeks };
	}
	const play = (deck) => ({ op: 'play', deck, at_link_us: 5_100_000, pos_frames: 96_000 });

	test('each op is queued on its own deck; only cross-deck ops are barriers', () => {
		assert.equal(m.boothOpDecks({ op: 'pause', deck: 2, at_link_us: 1, pos_frames: 0 }), 2);
		assert.equal(m.boothOpDecks({ op: 'load', deck: 3, track: TRACK }), 3);
		assert.equal(m.boothOpDecks({ op: 'grab', unit: 'deck:4', phase: 'ask' }), 4);
		assert.equal(m.boothOpDecks({ op: 'grab', unit: 'strip:1', phase: 'ask' }), 'all');
		assert.equal(m.boothOpDecks({ op: 'setting', side: 'inviter', two_outputs: true }), 'all');
		assert.equal(m.boothOpDecks({ op: 'end' }), 'all');
	});

	test('a PLAY on deck 2 is not held behind a load resolving on deck 1', async () => {
		const g = gated();
		const { feed, seeks } = rig(g.resolveLoad);
		feed.emitCommitted({ op: 'load', deck: 1, track: TRACK });
		feed.emitCommitted(play(2));
		await flush();
		assert.deepEqual(g.resolved, ['o1'], 'deck 1 is still resolving');
		assert.deepEqual(
			seeks.map(([deck]) => deck),
			[2],
			'deck 2 played without waiting for deck 1'
		);
		g.open();
		await handle.idle();
	});

	test("a PLAY on deck 1 still waits for deck 1's own load", async () => {
		const g = gated();
		const { feed, seeks } = rig(g.resolveLoad);
		feed.emitCommitted({ op: 'load', deck: 1, track: TRACK });
		feed.emitCommitted(play(1));
		await flush();
		assert.deepEqual(seeks, [], 'the play waits for its deck to load');
		g.open();
		await handle.idle();
		assert.deepEqual(
			seeks.map(([deck]) => deck),
			[1]
		);
	});

	test('an uninstall during a pending resolve applies neither the load nor the PLAY queued after it', async () => {
		const g = gated();
		const { feed, seeks } = rig(g.resolveLoad);
		feed.emitCommitted({ op: 'load', deck: 3, track: TRACK });
		feed.emitCommitted(play(3));
		await flush();
		handle.uninstall();
		g.open();
		await flush();
		const snap = m.boothMirrorSnapshot();
		assert.deepEqual(seeks, [], 'no seek or PLAY after the mirror stopped');
		assert.equal(snap.counters.ops_applied, 0);
		assert.equal(snap.counters.apply_errors, 0, 'the load was never dispatched');
		assert.equal(snap.counters.ops_cancelled, 2);
		assert.equal(snap.decks[3].resolve, null, 'the deck does not stay resolving');
		handle = null;
	});

	test('an uninstall during a timed wait never dispatches the seek', async () => {
		const feed = fakeFeed({ role: 'audio', side: 'inviter' });
		handle = m.installBoothMirror(feed, deps().deps);
		feed.emitCommitted({ op: 'seek', deck: 2, at_link_us: 5_150_000, pos_frames: 48_000 });
		await flush();
		handle.uninstall();
		handle = null;
		await new Promise((resolve) => setTimeout(resolve, 200));
		const snap = m.boothMirrorSnapshot();
		assert.equal(snap.counters.ops_applied, 0, 'the seek never landed');
		assert.equal(snap.counters.apply_errors, 0);
		assert.equal(snap.counters.ops_cancelled, 1);
	});

	test('a new epoch during a pending resolve drops the old load', async () => {
		const g = gated();
		const { feed } = rig(g.resolveLoad);
		feed.emitCommitted({ op: 'load', deck: 1, track: TRACK });
		await flush();
		feed.emitEpoch();
		g.open();
		await handle.idle();
		const snap = m.boothMirrorSnapshot();
		assert.equal(snap.counters.ops_cancelled, 1);
		assert.equal(snap.counters.ops_applied, 0);
		assert.equal(snap.counters.apply_errors, 0, 'the old load was never dispatched');
	});

	test('a fresh install after an uninstall applies its own committed load', async () => {
		const g = gated();
		const first = rig(g.resolveLoad);
		first.feed.emitCommitted({ op: 'load', deck: 1, track: TRACK });
		await flush();
		handle.uninstall();
		const resolved = [];
		const second = rig(async (track) => (resolved.push(track.owner_track_id), 'sid-local'));
		second.feed.emitCommitted({ op: 'load', deck: 1, track: { ...TRACK, owner_track_id: 'o2' } });
		g.open();
		await handle.idle();
		await flush();
		assert.deepEqual(resolved, ['o2'], 'the new mirror resolved its own load');
		// This bundle has no track server: the engine's own load failure proves the load was dispatched.
		assert.match(m.boothMirrorSnapshot().last_apply_error ?? '', /sid-local/);
	});
});
