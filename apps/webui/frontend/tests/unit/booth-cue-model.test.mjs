// requirement: B2BBOOTH-32
// wiring check on the recorded Web Audio stand-in (fixtures/fake-web-audio.mjs): it traces which
// gains connect a deck to each output, it renders no audio (the rig's tap measures real output).
// [if] the control laptop goes live with a cued deck [then] the headphone output carries the SAME paths at the SAME gains as before (level and signal) [⛔️ if master off touches the cue]
// [if] the control laptop goes live [then] the room output carries nothing from that deck [⛔️ if the room hears the non-audio laptop]
// [if] the room output is restored [then] the room hears the deck again and the headphones are still unchanged [⛔️ if the switch is lossy]
// [if] a mute sat upstream of the cue split [then] this trace sees it (positive control) [⛔️ if the instrument is blind to the defect under test]
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { FakeAudioContext, installWindow } from './fixtures/fake-web-audio.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

/** A real GainNode starts at gain 1; the shared fake starts every param at 0. */
class UnityGainContext extends FakeAudioContext {
	createGain() {
		const node = super.createGain();
		node.gain.value = 1;
		return node;
	}
}

let m;

before(async () => {
	installWindow('');
	globalThis.AudioContext = UnityGainContext;
	globalThis.Audio = class {
		pause() {}
	};
	m = await loadTypeScriptModule('tests/unit/fixtures/booth-cue-model-entry.ts');
	globalThis.fetch = async (_url, init) => {
		const speakersOn =
			init?.method === 'PUT' ? JSON.parse(init.body).speakers_on : m.room.roomSpeakers.on;
		return {
			ok: true,
			status: 200,
			json: async () => ({ speakers_on: speakersOn, source: 'stored' }),
			text: async () => ''
		};
	};
});

after(async () => {
	await m.audio.engine.dispose();
	delete globalThis.AudioContext;
	delete globalThis.window;
});

/**
 * Every path from `source` to `target` per channel of `target`'s input, as `nodes@gain` strings
 * (nodes named by creation index and kind, gain the product along the path). Two equal results
 * mean the same nodes shape the signal at the same level: identical level AND content. A splitter
 * output o carries channel o, a merger input i becomes channel i, a gain scales.
 */
function pathsFrom(ctx, source, target) {
	const name = (node) => `${ctx.created.indexOf(node)}:${node.kind}`;
	const out = new Map();
	const visit = (node, channels, trail, depth) => {
		if (depth > 96) throw new Error('graph too deep or cyclic');
		const own = node.kind === 'gain' ? node.gain.value : 1;
		const scaled = new Map([...channels].map(([channel, gain]) => [channel, gain * own]));
		const here = [...trail, name(node)];
		if (node === target) {
			for (const [channel, gain] of scaled) {
				if (gain === 0) continue;
				out.set(
					channel,
					[...(out.get(channel) ?? []), `${here.join('>')}@${gain.toFixed(9)}`].sort()
				);
			}
			return;
		}
		for (const edge of ctx.edges) {
			if (edge.from !== node || ctx.disconnected.has(node)) continue;
			let next = node.kind === 'splitter' ? new Map([[0, scaled.get(edge.output) ?? 0]]) : scaled;
			if (edge.to.kind === 'merger')
				next = new Map([[edge.input, [...next.values()].reduce((a, b) => a + b, 0)]]);
			visit(edge.to, next, here, depth + 1);
		}
	};
	visit(
		source,
		new Map([
			[0, 1],
			[1, 1]
		]),
		[],
		0
	);
	return out;
}

const pick = (paths, channels) => Object.fromEntries(channels.map((c) => [c, paths.get(c) ?? []]));
const audible = (paths, channels) => channels.some((c) => (paths.get(c) ?? []).length > 0);

function controlFeed() {
	const listeners = [];
	const feed = {
		snap: { state: 'live', side: 'joiner', role: 'control', two_outputs: false },
		snapshot: () => feed.snap,
		unit: () => ({ holder: 'joiner', locked: false }),
		propose: async () => ({ refused: null, pid: null }),
		sendControl() {},
		sendPosition() {},
		catchUp: () => ({ seq: 0, ops: [], controls: [], positions: [], side: feed.snap.side }),
		onCommitted: () => () => {},
		onControl: () => () => {},
		onPosition: () => () => {},
		onEpoch: () => () => {},
		onRefusal: () => () => {},
		onStateChange: (cb) => {
			listeners.push(cb);
			return () => listeners.splice(listeners.indexOf(cb), 1);
		},
		setState(patch) {
			feed.snap = { ...feed.snap, ...patch };
			for (const cb of listeners) cb();
		}
	};
	return feed;
}

function mirrorDeps() {
	return {
		linkNowUs: () => 5_000_000,
		describeTrack: async () => {
			throw new Error('unused');
		},
		resolveLoad: async () => {
			throw new Error('unused');
		},
		startTicker: () => ({ home: 'page', stop() {} }),
		outputStamp: () => null,
		enginePosition: () => ({ ms: 0, rate: 0 }),
		nowPerfMs: () => 0,
		setLockTrim: async () => {},
		lockSeek: async () => {},
		// The PRODUCTION room output write: what the page uses.
		setMasterOut: m.engineBoothMirrorDeps(() => 5_000_000).setMasterOut
	};
}

/** Each topology where this laptop has a cue output of its own: the headphone and room targets. */
const TOPOLOGIES = [
	{
		label: 'stereo, two outputs (headphone sink)',
		search: '',
		channels: 2,
		mode: 'two_outputs',
		headphones: (n, ctx) => [n.bridgeInput, [0, 1]],
		room: (ctx) => [ctx.destination, [0, 1]]
	},
	{
		label: 'stereo, split cable',
		search: '',
		channels: 2,
		mode: 'split_cable',
		headphones: (n, ctx) => [ctx.destination, [1]],
		room: (ctx) => [ctx.destination, [0]]
	}
];

async function buildGraph(topo) {
	await m.audio.engine.dispose();
	m.headphones.disposeHeadphoneMonitor();
	installWindow(topo.search);
	FakeAudioContext.maxChannelCount = topo.channels;
	FakeAudioContext.instances = [];
	for (const deck of [1, 2, 3, 4]) {
		Object.assign(m.mixerState.channels[deck], {
			trim: 0.5,
			eq_low: 0.5,
			eq_mid: 0.5,
			eq_high: 0.5,
			filter: 0.5,
			fader: 0.8,
			assign: 'THRU',
			cue_enabled: deck === 1
		});
	}
	m.mixerState.master = 0.9;
	Object.assign(m.mixerState.headphones, {
		output_mode: topo.mode,
		selected_output_device_id: null,
		mix: 0.5,
		level: 0.7,
		active: topo.mode === 'two_outputs',
		head_delay_ms: 0
	});
	await m.room.setRoomSpeakers(true);
	await m.audio.ensureAudioGraphForCue();
	m.headphones.applyHeadphoneMix();
	const ctx = FakeAudioContext.instances.at(-1);
	const nodes = m.trim.peekDeckChannelNodesForTest(1);
	assert.ok(nodes !== null, 'deck 1 is wired');
	const hp = m.headphones.liveCalibrationGraph().nodes;
	assert.ok(hp !== null, 'the headphone monitor is built');
	return { ctx, deckIn: nodes.analyser, nodes, hp };
}

for (const topo of TOPOLOGIES) {
	test(`B2BBOOTH-32 ${topo.label}: the control laptop going live leaves the cue output identical and silences the room`, async () => {
		const { ctx, deckIn, hp } = await buildGraph(topo);
		const [hpTarget, hpChannels] = topo.headphones(hp, ctx);
		const [roomTarget, roomChannels] = topo.room(ctx);
		const cueBefore = pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels);
		const roomBefore = pathsFrom(ctx, deckIn, roomTarget);
		assert.ok(
			hpChannels.some((c) => cueBefore[c].length > 0),
			'control: the cued deck reaches the headphones'
		);
		assert.ok(
			hpChannels.some((c) =>
				cueBefore[c].some((p) => p.includes(':gain>') && p.split('>').length > 0)
			),
			'control: there are traced paths'
		);
		assert.ok(
			audible(roomBefore, roomChannels),
			'control: with the room output on, the room hears the deck'
		);

		const handle = m.installBoothMirror(controlFeed(), mirrorDeps());
		try {
			await handle.idle();
			assert.equal(m.room.roomSpeakers.on, false, 'the booth set the room output off');
			const cueAfter = pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels);
			assert.deepEqual(
				cueAfter,
				cueBefore,
				'if the headphone paths or gains moved then master off touched the cue'
			);
			assert.equal(
				audible(pathsFrom(ctx, deckIn, roomTarget), roomChannels),
				false,
				'if the room still hears the deck then master off missed the room path'
			);
			// The DJ raises it again (two outputs by hand): the room hears it, the cue still unchanged.
			await m.room.setRoomSpeakers(true);
			assert.ok(
				audible(pathsFrom(ctx, deckIn, roomTarget), roomChannels),
				'the switch is not lossy'
			);
			assert.deepEqual(pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels), cueBefore);
		} finally {
			handle.uninstall();
		}
	});
}

test('B2BBOOTH-32 positive control: a mute upstream of the cue split, or on the master fader, changes the traced cue', async () => {
	const topo = TOPOLOGIES[0];
	const { ctx, deckIn, nodes, hp } = await buildGraph(topo);
	const [hpTarget, hpChannels] = topo.headphones(hp, ctx);
	const before = pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels);
	const trim = nodes.trim.gain.value;
	nodes.trim.gain.value = 0;
	assert.notDeepEqual(
		pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels),
		before,
		'a pre-split mute shows in the trace'
	);
	nodes.trim.gain.value = trim;
	assert.deepEqual(pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels), before, 'restored');
	// The master FADER is not the room output: at MIX 0.5 it moves the headphone master half.
	m.audio.engine.setMaster(0);
	assert.notDeepEqual(
		pick(pathsFrom(ctx, deckIn, hpTarget), hpChannels),
		before,
		'the master fader feeds the headphone master tap'
	);
	m.audio.engine.setMaster(0.9);
});
