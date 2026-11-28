import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { FakeAudioContext } from './fixtures/fake-web-audio.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const topology = await loadTypeScriptModule('src/lib/rb/audio-output-topology.ts');

test('djio accepts only the named Mixtour Pro four-channel layout', () => {
	assert.equal(topology.parseDjOutputProfile(''), null);
	assert.equal(topology.parseDjOutputProfile('?djio=master12-cue34'), 'master12-cue34');
	assert.throws(() => topology.parseDjOutputProfile('?djio=guess'), /unsupported profile 'guess'/);
});

// CUEOUT-08 (issue #13011): channel-count fallback is pure, so it is pinned here without hardware.
test('an output with fewer than four channels reports unavailable output instead of inventing channels', () => {
	for (const channels of [1, 2, 3]) {
		const result = topology.resolveDjOutputProfile('master12-cue34', channels);
		assert.equal(result.requested, 'master12-cue34');
		assert.equal(result.profile, null, `${channels} channels must not keep the 4-channel profile`);
		assert.equal(result.fallback.available_channels, channels, 'fallback reports the real count');
		assert.match(result.fallback.message, /4-channel output unavailable/);
	}
});

test('an output with four channels keeps the four-channel path eligible', () => {
	assert.deepEqual(topology.resolveDjOutputProfile('master12-cue34', 4), {
		requested: 'master12-cue34',
		profile: 'master12-cue34',
		fallback: null
	});
});

test('the fallback message names the available channel count and the recovery action', () => {
	const { fallback } = topology.resolveDjOutputProfile('master12-cue34', 3);
	assert.match(fallback.message, /this output has 3 channels/);
	assert.match(fallback.message, /needs 4/);
	assert.match(fallback.message, /Select the Mixtour Pro as the macOS output device and reload\./);
});

function monitorState({ master = 0, cue = true, playing = true } = {}) {
	return {
		mixer: {
			master,
			headphones: { level: 0.5, mix: 0 },
			channels: {
				1: { cue_enabled: cue },
				2: { cue_enabled: false },
				3: { cue_enabled: false },
				4: { cue_enabled: false }
			}
		},
		decks: {
			1: { playing, audible: false },
			2: { playing: false, audible: false },
			3: { playing: false, audible: false },
			4: { playing: false, audible: false }
		}
	};
}

test('only an intentionally closed master with a live cue bus suppresses master dropout', () => {
	const cueOnly = monitorState();
	assert.equal(
		topology.cueOnlyMonitoringActive('master12-cue34', cueOnly.mixer, cueOnly.decks),
		true
	);

	const roomAlsoExpected = monitorState({ master: 0.5 });
	assert.equal(
		topology.cueOnlyMonitoringActive(
			'master12-cue34',
			roomAlsoExpected.mixer,
			roomAlsoExpected.decks
		),
		false,
		'a cued deck must not hide a real room-output failure while master is raised'
	);

	const noCue = monitorState({ cue: false });
	assert.equal(topology.cueOnlyMonitoringActive('master12-cue34', noCue.mixer, noCue.decks), false);
});

function liveMixer({
	trim = 0.5,
	fader = 1,
	assign = 'THRU',
	crossfader = 0.5,
	master = 0.8
} = {}) {
	const idle = { trim: 0.5, fader: 1, assign: 'THRU', cue_enabled: false };
	return {
		mixer: {
			master,
			crossfader,
			headphones: { level: 0.5, mix: 0 },
			channels: { 1: { trim, fader, assign, cue_enabled: false }, 2: idle, 3: idle, 4: idle }
		},
		decks: {
			1: { playing: true, audible: true },
			2: { playing: false, audible: false },
			3: { playing: false, audible: false },
			4: { playing: false, audible: false }
		}
	};
}

test('#10108: source gain and commanded silence follow the selected TRIM range', () => {
	const { mixer, decks } = liveMixer({ trim: 1, master: 1 });
	assert.equal(topology.masterBusPathGain(mixer, 1, null, 1, false, 6), 2);
	assert.ok(
		Math.abs(topology.masterBusPathGain(mixer, 1, null, 1, false, 9) - 10 ** (9 / 20)) < 1e-12
	);
	mixer.channels[1].fader = topology.MIXER_COMMANDED_SILENCE_GAIN / 2.4;
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1, false, 6), true);
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1, false, 9), false);
	assert.equal(topology.masterBusSilenceIsCommanded(null, mixer, decks, null, 1, false, 6), true);
	assert.equal(topology.masterBusSilenceIsCommanded(null, mixer, decks, null, 1, false, 9), false);
});

test("a DJ's own mixer move that silences every live deck is not a dropout", () => {
	const held = (options) => {
		const { mixer, decks } = liveMixer(options);
		return topology.mixerHoldsLiveDecksSilent(mixer, decks, null, 1);
	};
	assert.equal(held(), false, 'an open channel keeps the dropout watchdog armed');
	assert.equal(held({ trim: 0 }), true, 'trim at minimum');
	assert.equal(held({ fader: 0 }), true, 'channel fader down');
	assert.equal(held({ master: 0 }), true, 'master volume at zero');
	assert.equal(held({ assign: 'A', crossfader: 1 }), true, 'crossfader parked on the other side');
	assert.equal(held({ assign: 'A', crossfader: 0 }), false, 'crossfader on this side');
	assert.equal(held({ fader: 0.5 }), false, 'a half-open fader is still audible');
});

test('one audible live deck keeps the watchdog armed while another is faded out', () => {
	const { mixer, decks } = liveMixer({ fader: 0 });
	decks[2] = { playing: true, audible: true };
	assert.equal(topology.mixerHoldsLiveDecksSilent(mixer, decks, null, 1), false);
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1), false);
	mixer.channels[2] = { ...mixer.channels[2], fader: 0 };
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1), true);
});

test('no live deck means there is no commanded silence to claim', () => {
	const { mixer, decks } = liveMixer({ fader: 0 });
	decks[1] = { playing: false, audible: false };
	assert.equal(topology.mixerHoldsLiveDecksSilent(mixer, decks, null, 1), false);
});

test('a deck routed out by ?extroute= is silent only by its own trim or fader', () => {
	const routed = new Map([[1, 1]]);
	const held = (options) => {
		const { mixer, decks } = liveMixer(options);
		return topology.masterSilenceIsCommanded(null, mixer, decks, routed, 1);
	};
	// The routed deck bypasses the software crossfader and master gain, so the
	// hardware mixer still hears it with either one closed.
	assert.equal(held({ master: 0 }), false, 'master volume does not reach a routed deck');
	assert.equal(
		held({ assign: 'A', crossfader: 1 }),
		false,
		'the software crossfader does not reach it'
	);
	assert.equal(held({ fader: 0 }), true, 'its own channel fader still silences it');
	assert.equal(held({ trim: 0 }), true, 'its own trim still silences it');
	// Control: the same moves on an unrouted deck are still the DJ's own silence.
	const { mixer, decks } = liveMixer({ master: 0 });
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, new Map([[2, 7]]), 1), true);
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1), true);
});

test('the calibrated master ceiling counts toward commanded silence, except on a routed deck', () => {
	// METERCAL: M captures a quiet level (-50 dBFS -> ~0.0032) that _masterGain
	// multiplies into the master. A full-open channel under that ceiling is the
	// DJ's own attenuation, not an AUDIO CUT.
	const ceiling = 10 ** (-50 / 20);
	const { mixer, decks } = liveMixer();
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, ceiling), true);
	assert.equal(topology.mixerHoldsLiveDecksSilent(mixer, decks, null, ceiling), true);
	// Control: no ceiling (1) keeps an open channel armed, and so does a mild one.
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 1), false);
	assert.equal(topology.masterSilenceIsCommanded(null, mixer, decks, null, 10 ** (-6 / 20)), false);
	// A routed deck skips _masterGain, so the ceiling does not silence it.
	assert.equal(
		topology.masterSilenceIsCommanded(null, mixer, decks, new Map([[1, 1]]), ceiling),
		false
	);
});

test('the engine passes its active ceiling to the silence check', () => {
	const engine = readFileSync(
		new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url),
		'utf8'
	);
	assert.match(
		engine,
		/masterSilenceIsCommanded\([\s\S]*_externalRouting,\s*_ceilingGainMultiplier\(\),\s*_externalMixerWired/
	);
	assert.match(
		engine,
		/masterBusSilenceIsCommanded\([\s\S]*_externalRouting,\s*_ceilingGainMultiplier\(\),\s*_externalMixerWired/
	);
	assert.match(
		engine,
		/noteMasterSilence\(_masterAnalyser, _externalRouteAnalyser, anyTransport, Date\.now\(\), intentionalSilence, busSilence\)/
	);
});

test('routed-only playback leaves the master bus silent by design, not the output', () => {
	// Codex P1, PR #6829: a routed deck never feeds _masterGain, the one tap the
	// bus watchdog reads, so its open fader must not arm an AUDIO CUT there.
	const routed = new Map([[1, 1]]);
	const { mixer, decks } = liveMixer();
	assert.equal(
		topology.masterBusSilenceIsCommanded(null, mixer, decks, routed, 1),
		true,
		'an unfed bus raised a dropout'
	);
	assert.equal(
		topology.masterSilenceIsCommanded(null, mixer, decks, routed, 1),
		false,
		'device liveness lost the routed deck'
	);
	// Overshoot control: an unrouted live deck with its fader open still arms the bus.
	decks[2] = { playing: true, audible: true };
	mixer.channels[2] = { ...mixer.channels[1] };
	assert.equal(
		topology.masterBusSilenceIsCommanded(null, mixer, decks, routed, 1),
		false,
		'a live bus deck lost its watchdog'
	);
	mixer.channels[2] = { ...mixer.channels[2], fader: 0 };
	assert.equal(topology.masterBusSilenceIsCommanded(null, mixer, decks, routed, 1), true);
	// With nothing routed the two checks agree.
	const plain = liveMixer();
	assert.equal(
		topology.masterBusSilenceIsCommanded(null, plain.mixer, plain.decks, null, 1),
		false
	);
	assert.equal(
		topology.masterBusSilenceIsCommanded(null, plain.mixer, plain.decks, new Map(), 1),
		false
	);
});

test('cue-only monitoring does not excuse a live routed deck with its own path open', () => {
	// Sol P1, PR #6829: master closed + cue on makes cueOnlyMonitoringActive
	// true, but a ?extroute= deck reaches its own output past master and cue.
	const { mixer, decks } = liveMixer({ master: 0 });
	mixer.headphones = { level: 0.5, mix: 0 };
	mixer.channels[1] = { ...mixer.channels[1], cue_enabled: true };
	assert.equal(topology.cueOnlyMonitoringActive('master12-cue34', mixer, decks), true);
	const routed = new Map([[1, 1]]);
	assert.equal(
		topology.masterSilenceIsCommanded('master12-cue34', mixer, decks, routed, 1),
		false,
		'cue-only hid an audible routed deck from device liveness'
	);
	// Overshoot controls: its own fader still silences it, and with nothing
	// routed cue-only monitoring still explains the closed master.
	mixer.channels[1] = { ...mixer.channels[1], fader: 0 };
	assert.equal(topology.masterSilenceIsCommanded('master12-cue34', mixer, decks, routed, 1), true);
	mixer.channels[1] = { ...mixer.channels[1], fader: 1 };
	assert.equal(topology.masterSilenceIsCommanded('master12-cue34', mixer, decks, null, 1), true);
	// A routed deck that is not playing does not count either.
	decks[1] = { playing: false, audible: false };
	decks[2] = { playing: true, audible: true };
	mixer.channels[2] = { ...mixer.channels[2], cue_enabled: true };
	assert.equal(topology.masterSilenceIsCommanded('master12-cue34', mixer, decks, routed, 1), true);
});

test('the silence source gate sees the master bus the watchdog measures: routing and the ceiling count', async () => {
	// Codex P1, PR #6829: the source gate scaled each deck's PCM by onAirGain
	// alone, so a routed deck (which never feeds the internal master bus) and
	// the calibrated ceiling's attenuation were both counted as expected output,
	// and the watchdog stopped audible decks for a "dropout" that was commanded.
	const pcm = await loadTypeScriptModule('src/lib/rb/silence-source-pcm.ts');
	const { SILENCE_RMS_FLOOR } = await loadTypeScriptModule('src/lib/rb/silence-watchdog.ts');
	const buffer = (fill) => ({
		sampleRate: 1000,
		length: 2000,
		numberOfChannels: 1,
		getChannelData: () => new Float32Array(2000).fill(fill)
	});
	const { mixer } = liveMixer();
	const snap = (deck, fill, routed, ceiling = 1) => ({
		claims_live: true,
		buffer: buffer(fill),
		position_sec: 0,
		master_path_gain: topology.masterBusPathGain(mixer, deck, routed, ceiling)
	});

	// A loud routed deck next to an open unrouted deck in its silent intro: the
	// bus is quiet by design, so the source reads silent too.
	const routed = new Map([[1, 1]]);
	assert.equal(
		topology.masterBusPathGain(mixer, 1, routed, 1),
		0,
		'a routed deck was counted on the master bus'
	);
	assert.equal(pcm.claimedLiveSourceIsSilent([snap(1, 0.5, routed), snap(2, 0, routed)]), true);
	// Control: the same loud deck unrouted does feed the bus.
	assert.equal(pcm.claimedLiveSourceIsSilent([snap(1, 0.5, null), snap(2, 0, null)]), false);

	// A moderate ceiling (above the commanded-silence threshold) still scales
	// what the bus can carry.
	const open = topology.masterBusPathGain(mixer, 1, null, 1);
	assert.ok(open > 0);
	const fill = (2 * SILENCE_RMS_FLOOR) / open; // twice the floor through an open master
	assert.equal(
		pcm.claimedLiveSourceIsSilent([snap(1, fill, null, 1)]),
		false,
		'control: no ceiling is audible'
	);
	assert.equal(
		pcm.claimedLiveSourceIsSilent([snap(1, fill, null, 0.1)]),
		true,
		'the ceiling was left out of the gain'
	);
	assert.ok(Math.abs(topology.masterBusPathGain(mixer, 1, null, 0.1) - open * 0.1) < 1e-12);

	// Wiring: the watchdog's source reader takes this gain from the engine,
	// with the live routing map and ceiling, not from onAirGain.
	const appInit = readFileSync(new URL('../../src/lib/rb/app-init.ts', import.meta.url), 'utf8');
	assert.match(appInit, /master_path_gain: deckMasterBusGain\(id\)/);
	assert.doesNotMatch(appInit, /onAirGain\(/);
	const engine = readFileSync(
		new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url),
		'utf8'
	);
	assert.match(
		engine,
		/masterBusPathGain\([\s\S]*_externalRouting,\s*_ceilingGainMultiplier\(\),\s*_externalMixerWired/
	);
});

test('a deck a partial ?extroute= map leaves out never arms output-device liveness', () => {
	// Sol P1, PR #6829: under an active map only the external merger reaches the
	// device, so an open unmapped deck is heard nowhere and must not keep device
	// liveness armed against a silent routed tap.
	const routed = new Map([[2, 1]]);
	const { mixer, decks } = liveMixer();
	assert.equal(
		topology.masterSilenceIsCommanded(null, mixer, decks, routed, 1),
		true,
		'an unmapped deck armed device liveness'
	);
	// It still feeds the internal bus, so the bus watchdog stays armed for it.
	assert.equal(
		topology.masterBusSilenceIsCommanded(null, mixer, decks, routed, 1),
		false,
		'the bus lost its unmapped deck'
	);
	assert.ok(topology.masterBusPathGain(mixer, 1, routed, 1) > 0);
	// Overshoot controls: a live mapped deck still arms the output, and with no
	// map (null or empty) the same open deck is an ordinary output path.
	decks[2] = { playing: true, audible: true };
	mixer.channels[2] = { ...mixer.channels[1] };
	assert.equal(
		topology.masterSilenceIsCommanded(null, mixer, decks, routed, 1),
		false,
		'a mapped deck lost device liveness'
	);
	const plain = liveMixer();
	assert.equal(topology.masterSilenceIsCommanded(null, plain.mixer, plain.decks, null, 1), false);
	assert.equal(
		topology.masterSilenceIsCommanded(null, plain.mixer, plain.decks, new Map(), 1),
		false
	);
});

/** Resolve then wire a djio request on a fake output exposing `channels`, as the engine does. */
function wireDjio(channels) {
	FakeAudioContext.maxChannelCount = channels;
	const context = new FakeAudioContext();
	const resolution = topology.resolveDjOutputProfile(
		'master12-cue34',
		context.destination.maxChannelCount
	);
	const masterGain = context.createGain();
	const masterMuteGain = context.createGain();
	const masterDelay = context.createDelay(1);
	const headphoneDelay = context.createDelay(1);
	const before = context.created.length;
	const wired = topology.wireAudioOutputTopology({
		context,
		routing: null,
		profile: resolution.profile,
		masterGain,
		masterMuteGain,
		masterDelay,
		headphoneDelay
	});
	return { context, resolution, wired, masterDelay, topologyNodes: context.created.slice(before) };
}

/** Highest channel index any topology node or edge addresses, plus one. */
function channelsAddressed({ context, topologyNodes }) {
	const widths = topologyNodes.map((node) => node.numberOfInputs ?? node.numberOfOutputs ?? 0);
	const inputs = context.edges
		.filter((edge) => edge.to.kind === 'merger')
		.map((edge) => edge.input + 1);
	return Math.max(context.destination.channelCount, ...widths, ...inputs);
}

test('CUEOUT-08: a six-channel destination is not asked for more than six channels', () => {
	const six = wireDjio(6);
	assert.equal(six.resolution.profile, 'master12-cue34');
	assert.ok(
		channelsAddressed(six) <= 6,
		'djio requested more channels than the destination reports'
	);
	assert.equal(
		six.context.destination.channelCount,
		4,
		'djio wires its four-channel layout, not every reported channel'
	);
	assert.equal(six.wired.multichannelMonitorActive, true);
});

test('CUEOUT-08: a four-channel destination gets the master 1/2 + cue 3/4 layout', () => {
	const four = wireDjio(4);
	const dest = four.context.destination;
	assert.equal(four.resolution.fallback, null);
	assert.equal(dest.channelCount, 4);
	assert.equal(dest.channelInterpretation, 'discrete');
	assert.equal(channelsAddressed(four), 4);
	const output = four.context.edges.find((edge) => edge.to === dest).from;
	assert.equal(output.kind, 'merger');
	assert.deepEqual(
		four.context.edges
			.filter((edge) => edge.to === output)
			.map((edge) => edge.input)
			.sort(),
		[0, 1, 2, 3],
		'every one of the four output channels is fed'
	);
	assert.equal(four.wired.multichannelMonitorActive, true);
});

test('CUEOUT-08: a two-channel destination falls back to stereo with no partial multichannel wiring', () => {
	const two = wireDjio(2);
	assert.equal(two.resolution.profile, null);
	assert.equal(two.resolution.fallback.available_channels, 2);
	assert.equal(two.context.destination.channelCount, 2, 'the stereo destination was widened');
	assert.deepEqual(two.topologyNodes, [], 'a splitter or merger was built for the stereo fallback');
	assert.deepEqual(two.wired.ownedNodes, []);
	assert.equal(two.wired.multichannelMonitorActive, false);
	assert.deepEqual(
		two.context.edges
			.filter((edge) => edge.to === two.context.destination)
			.map((edge) => edge.from),
		[two.masterDelay],
		'stereo master reaches the destination through the room delay only'
	);
	// Control: forcing djio onto two channels throws before building any node.
	const context = new FakeAudioContext();
	const node = () => context.createGain();
	assert.throws(
		() =>
			topology.wireAudioOutputTopology({
				context,
				routing: null,
				profile: 'master12-cue34',
				masterGain: node(),
				masterMuteGain: node(),
				masterDelay: node(),
				headphoneDelay: node()
			}),
		/needs four output channels/
	);
	assert.equal(context.created.filter((created) => created.kind !== 'gain').length, 0);
	assert.deepEqual(context.edges, []);
	assert.equal(context.destination.channelCount, 2);
});

test('[if] external_mixer has 8 channels [then] default pair table wires all four decks', () => {
	const resolved = topology.resolvePerformanceAudioRouting({
		audio_output_mode: 'external_mixer',
		maxChannelCount: 8,
		urlExtroute: null
	});
	assert.equal(resolved.routing_mode, 'external_mixer');
	assert.equal(resolved.external_mixer_wired, true);
	assert.deepEqual(
		[...resolved.routing.entries()].sort((a, b) => a[0] - b[0]),
		[
			[1, 1],
			[2, 3],
			[3, 5],
			[4, 7]
		]
	);
	assert.deepEqual(topology.mirrorDeckOutputPairs(resolved.routing), {
		1: [1, 2],
		2: [3, 4],
		3: [5, 6],
		4: [7, 8]
	});
});

test('[if] external_mixer device has fewer than 8 channels [then] routing stays off', () => {
	const resolved = topology.resolvePerformanceAudioRouting({
		audio_output_mode: 'external_mixer',
		maxChannelCount: 6,
		urlExtroute: null
	});
	assert.equal(resolved.external_mixer_wired, false);
	assert.equal(resolved.routing, null);
	assert.equal(resolved.routing_mode, 'external_mixer');
});

test('[if] ?extroute= is present [then] URL map wins over IPC external_mixer', () => {
	const url = new Map([[1, 1]]);
	const resolved = topology.resolvePerformanceAudioRouting({
		audio_output_mode: 'external_mixer',
		maxChannelCount: 8,
		urlExtroute: url
	});
	assert.equal(resolved.routing_mode, 'extroute');
	assert.deepEqual([...resolved.routing.entries()], [[1, 1]]);
});

test('[if] fader is down while external_mixer is wired [then] pair path gain stays unity', () => {
	const { mixer, decks } = liveMixer({ fader: 0, master: 0, crossfader: 0 });
	const routed = topology.EXTERNAL_MIXER_PAIR_TABLE;
	assert.equal(
		topology.masterBusPathGain(mixer, 1, routed, 0, true),
		0,
		'[then] master bus carries none, [else stop]'
	);
	const pathSilent = topology.mixerHoldsLiveDecksSilent(mixer, decks, routed, 1, false, true);
	assert.equal(pathSilent, false, '[then] pair path is live despite closed fader, [else stop]');
});

test('[if] djio and external_mixer routing are both active [then] graph build throws', () => {
	FakeAudioContext.maxChannelCount = 8;
	const context = new FakeAudioContext();
	const node = () => context.createGain();
	assert.throws(
		() =>
			topology.wireAudioOutputTopology({
				context,
				routing: topology.EXTERNAL_MIXER_PAIR_TABLE,
				profile: 'master12-cue34',
				masterGain: node(),
				masterMuteGain: node(),
				masterDelay: node(),
				headphoneDelay: node()
			}),
		/extroute and djio are mutually exclusive output topologies/,
		'[if] both topologies wire [then] refuse, [else stop]'
	);
});

test('[if] IPC sets external_mixer [then] mirrorDeckOutputPairs names deck 1=1/2 through 4=7/8', () => {
	assert.deepEqual(topology.mirrorDeckOutputPairs(topology.EXTERNAL_MIXER_PAIR_TABLE), {
		1: [1, 2],
		2: [3, 4],
		3: [5, 6],
		4: [7, 8]
	});
	const statusSrc = readFileSync(new URL('../../src/lib/rb/ui-mirror.ts', import.meta.url), 'utf8');
	assert.match(statusSrc, /output_topology: outputTopologyMirror\(\)/);
	assert.match(
		readFileSync(
			new URL('../../src/lib/rb/audio-output-status.svelte.ts', import.meta.url),
			'utf8'
		),
		/deck_pairs/
	);
});

test('[if] external_mixer graph is built [then] analyser taps merger before trim', async () => {
	const graph = await loadTypeScriptModule('src/lib/rb/deck-channel-graph-core.ts');
	FakeAudioContext.maxChannelCount = 8;
	const context = new FakeAudioContext();
	const masterGain = context.createGain();
	const merger = context.createGain();
	const channel = (deck_id) => ({
		deck_id,
		trim: 0.5,
		fader: 1,
		assign: 'THRU',
		eq_high: 0.5,
		eq_mid: 0.5,
		eq_low: 0.5,
		filter: 0.5,
		cue_enabled: false,
		stem_eq_mode: false
	});
	graph.buildDeckChannelGraphCore({
		ctx: context,
		mixerState: {
			crossfader: 0.5,
			master: 1,
			channels: { 1: channel(1), 2: channel(2), 3: channel(3), 4: channel(4) }
		},
		masterGain,
		externalMerger: merger,
		routing: new Map([[1, 1]]),
		externalMixerBypass: true,
		eqVoicing: 'current',
		cueSum: context.createGain(),
		xfGainFor: () => 1,
		onDeck: () => {},
		trimStageGain: () => 1,
		colorFilterParamsForBuild: () => ({
			lpHz: 20_000,
			hpHz: 20,
			dryGain: 1,
			lpWetGain: 0,
			hpWetGain: 0
		}),
		colorFxChannelBuilt: () => {},
		postFaderInsert: (_d, fader) => fader,
		faderGainFor: (position) => position
	});
	const bypassEdge = context.edges.find((e) => e.to.kind === 'splitter' && e.from.kind === 'gain');
	assert.ok(bypassEdge, '[then] post-stem extDirect reaches merger split, [else stop]');
	assert.ok(
		context.created.some(
			(n) =>
				n.kind === 'analyser' && context.edges.some((e) => e.from === n && e.to === bypassEdge.from)
		),
		'[then] analyser feeds the external bypass tap, [else stop]'
	);
	assert.equal(
		context.edges.filter((e) => e.to.kind === 'splitter' && e.to !== merger).length,
		1,
		'[then] only the routed deck reaches the merger, [else stop]'
	);
});

// B2BROOM-01 (#16199): the Speakers switch's room gain is part of the multichannel and external
// topologies. Wiring only here; tests/e2e/audio-output-topology.spec.ts renders it.
test('[if] stereo returns a room gain [then] fail: the stereo gains carry Speakers there', () => {
	const two = wireDjio(2);
	assert.equal(two.wired.roomGain, null);
	assert.equal(two.wired.roomTopology, 'stereo');
});

test('[if] djio gates anything but master 1/2 with the room gain [then] fail', () => {
	const four = wireDjio(4);
	const { roomGain, roomTopology, ownedNodes } = four.wired;
	assert.equal(roomTopology, 'multichannel');
	assert.equal(roomGain.gain.value, 0, 'built muted until the engine choice is stamped');
	assert.ok(ownedNodes.includes(roomGain), 'torn down with the rest of the topology');
	const into = four.context.edges.filter((edge) => edge.to === roomGain);
	assert.equal(into.length, 1);
	assert.equal(into[0].from.kind, 'merger', 'fed by the master 1/2 room merger only');
	assert.deepEqual(
		four.context.edges.filter((edge) => edge.from === roomGain).map((edge) => edge.to),
		[four.masterDelay],
		'the room delay stays the last node before the device'
	);
});

test('[if] an external mixer output skips the room gain [then] fail', () => {
	FakeAudioContext.maxChannelCount = 8;
	const context = new FakeAudioContext();
	const masterMuteGain = context.createGain();
	const masterDelay = context.createDelay(1);
	const wired = topology.wireAudioOutputTopology({
		context,
		routing: new Map(topology.EXTERNAL_MIXER_PAIR_TABLE),
		profile: null,
		masterGain: context.createGain(),
		masterMuteGain,
		masterDelay,
		headphoneDelay: context.createDelay(1)
	});
	assert.equal(wired.roomTopology, 'external');
	assert.equal(wired.roomGain.channelCount, 8);
	assert.deepEqual(
		context.edges.filter((edge) => edge.from === masterMuteGain).map((edge) => edge.to),
		[wired.roomGain],
		'the mute no longer feeds the room delay directly'
	);
	assert.deepEqual(
		context.edges.filter((edge) => edge.from === wired.roomGain).map((edge) => edge.to),
		[masterDelay]
	);
});
