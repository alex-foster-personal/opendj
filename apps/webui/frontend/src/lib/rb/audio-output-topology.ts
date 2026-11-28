/**
 * Physical output topology for performance audio.
 *
 * Kept out of the engine's transport/DSP owner because selecting an output
 * layout is one bounded concern: ordinary stereo, external-mixer USB pairs,
 * or the Mixtour Pro's master 1/2 plus cue 3/4 layout.
 */

import { DECK_IDS } from '$lib/player/constants';
import { DEFAULT_TRIM_RANGE_DB, trimGainFromKnob, type TrimRangeDb } from './trim-law';
import type { DeckState } from '$lib/rb/deck-state-types';
import type { DeckId } from '$lib/rb/deck-id';
import type { MixerState, PerformanceAudioOutputMode } from '$lib/rb/mixer-types';
import { externalRoutingChannelError } from '$lib/rb/mixer-mode';
import type { RoomTopology } from '$lib/rb/link/room-output';

export type { PerformanceAudioOutputMode };

export type DjOutputProfile = 'master12-cue34';

/** master12-cue34 carries master on 1/2 and cue on 3/4. */
export const DJIO_REQUIRED_OUTPUT_CHANNELS = 4;

/** Default rekordbox-style external-mixer deck to USB left-channel pairs (1-based). */
export const EXTERNAL_MIXER_PAIR_TABLE: ReadonlyMap<DeckId, number> = new Map([
	[1, 1],
	[2, 3],
	[3, 5],
	[4, 7]
]);

export function assertPerformanceAudioOutputMode(
	mode: unknown
): asserts mode is PerformanceAudioOutputMode {
	if (mode !== 'internal' && mode !== 'external_mixer') {
		throw new TypeError(
			`audio_output_mode must be 'internal' or 'external_mixer', got ${String(mode)}`
		);
	}
}

export function externalMixerRequiredChannels(
	routing: ReadonlyMap<DeckId, number> = EXTERNAL_MIXER_PAIR_TABLE
): number {
	return Math.max(...[...routing.values()].map((usbLeft) => usbLeft + 1));
}

export type PerformanceRoutingMode = 'internal' | 'extroute' | 'external_mixer';

export interface ResolvedPerformanceRouting {
	routing: ReadonlyMap<DeckId, number> | null;
	routing_mode: PerformanceRoutingMode;
	external_mixer_wired: boolean;
}

/** Choose URL extroute, IPC external_mixer, or ordinary stereo master. */
export function resolvePerformanceAudioRouting(input: {
	audio_output_mode: PerformanceAudioOutputMode;
	maxChannelCount: number;
	urlExtroute: Map<DeckId, number> | null;
}): ResolvedPerformanceRouting {
	const { audio_output_mode, maxChannelCount, urlExtroute } = input;
	if (urlExtroute !== null) {
		return { routing: urlExtroute, routing_mode: 'extroute', external_mixer_wired: false };
	}
	if (audio_output_mode !== 'external_mixer') {
		return { routing: null, routing_mode: 'internal', external_mixer_wired: false };
	}
	const required = externalMixerRequiredChannels();
	if (maxChannelCount < required) {
		return { routing: null, routing_mode: 'external_mixer', external_mixer_wired: false };
	}
	return {
		routing: EXTERNAL_MIXER_PAIR_TABLE,
		routing_mode: 'external_mixer',
		external_mixer_wired: true
	};
}

export function mirrorDeckOutputPairs(
	routing: ReadonlyMap<DeckId, number> | null
): Record<string, [number, number]> | null {
	if (routing === null) return null;
	const out: Record<string, [number, number]> = {};
	for (const [deck, usbLeft] of routing) {
		out[String(deck)] = [usbLeft, usbLeft + 1];
	}
	return out;
}

/** The engine's graph-build view: the routing it wires and the status it publishes for the mirror. */
export function resolveEngineAudioRouting(
	audio_output_mode: PerformanceAudioOutputMode,
	maxChannelCount: number,
	urlExtroute: Map<DeckId, number> | null
): {
	resolved: ResolvedPerformanceRouting;
	routing: Map<DeckId, number> | null;
	mirror: ResolvedPerformanceRouting & {
		audio_output_mode: PerformanceAudioOutputMode;
		deck_pairs: Record<string, [number, number]> | null;
	};
} {
	const resolved = resolvePerformanceAudioRouting({
		audio_output_mode,
		maxChannelCount,
		urlExtroute
	});
	const routing = resolved.routing === null ? null : new Map<DeckId, number>(resolved.routing);
	const mirror = { ...resolved, audio_output_mode, deck_pairs: mirrorDeckOutputPairs(routing) };
	return { resolved, routing, mirror };
}

/** Issue #11690 (IPC `setAudioOutputMode`): a changed mode rebuilds the graph so the routing follows it. */
export function applyAudioOutputMode(
	mixer: Pick<MixerState, 'audio_output_mode'>,
	mode: PerformanceAudioOutputMode,
	rebuild: () => Promise<void>
): void {
	assertPerformanceAudioOutputMode(mode);
	if (mixer.audio_output_mode === mode) return;
	mixer.audio_output_mode = mode;
	void rebuild();
}

export interface AudioOutputTopology {
	externalMerger: ChannelMergerNode | null;
	externalRouteAnalyser: AnalyserNode | null;
	ownedNodes: AudioNode[];
	multichannelMonitorActive: boolean;
	/** B2BROOM-01 (#16199): the Speakers switch's room gain on a multichannel or external output,
	 * null on stereo (the practice-blend and split-cable gains carry the switch there). Built at 0,
	 * so the room stays muted until `attachRoomSpeakersNode` stamps the engine's choice. */
	roomGain: GainNode | null;
	roomTopology: RoomTopology;
}

function _makeRoomGain(context: AudioContext, channelCount: number): GainNode {
	const roomGain = context.createGain();
	roomGain.channelCount = channelCount;
	_makeDiscrete(roomGain);
	roomGain.gain.value = 0;
	return roomGain;
}

/** Why a djio request is playing as ordinary stereo master instead. */
export interface DjOutputFallback {
	requested: DjOutputProfile;
	/** `AudioDestinationNode.maxChannelCount` of the output the context opened on. */
	available_channels: number;
	message: string;
}

export interface DjOutputResolution {
	requested: DjOutputProfile | null;
	/** The profile actually wired; null is ordinary stereo master. */
	profile: DjOutputProfile | null;
	fallback: DjOutputFallback | null;
}

export function parseDjOutputProfile(search: string): DjOutputProfile | null {
	const value = new URLSearchParams(search).get('djio');
	if (value === null || value === '') return null;
	if (value !== 'master12-cue34') {
		throw new Error(`djio: unsupported profile '${value}' (expected master12-cue34)`);
	}
	return value;
}

/**
 * IOPIN-12: decide what a djio request can actually wire on this output.
 *
 * The app cannot choose the macOS output device (WKWebView has no setSinkId),
 * so a connected Mixtour map can request master12-cue34 while the laptop
 * speakers are selected. That used to throw mid graph-build and take every
 * deck down with it; it now degrades to stereo master and names the fix.
 */
export function resolveDjOutputProfile(
	requested: DjOutputProfile | null,
	maxChannelCount: number
): DjOutputResolution {
	if (requested === null) return { requested, profile: null, fallback: null };
	if (maxChannelCount >= DJIO_REQUIRED_OUTPUT_CHANNELS) {
		return { requested, profile: requested, fallback: null };
	}
	const message =
		`Mixtour 4-channel output unavailable: this output has ${maxChannelCount} channels and ` +
		`${requested} needs ${DJIO_REQUIRED_OUTPUT_CHANNELS}, so master plays in stereo and cue 3/4 is off. ` +
		'Select the Mixtour Pro as the macOS output device and reload.';
	return {
		requested,
		profile: null,
		fallback: { requested, available_channels: maxChannelCount, message }
	};
}

/** Hover text for the channel count a fallback quotes (numeric readouts carry a title). */
export function djioFallbackTitle(fallback: DjOutputFallback): string {
	return (
		`${fallback.available_channels} = output channels the current macOS output device exposes to the app ` +
		`(AudioDestinationNode.maxChannelCount). ${fallback.requested} needs ${DJIO_REQUIRED_OUTPUT_CHANNELS}: ` +
		'master on 1/2, cue on 3/4.'
	);
}

/**
 * Where a connected controller's audio profile should send the page, or null
 * when the page must stay put. A page that already names djio (a stereo
 * fallback page keeps its param) is never redirected again, so the reload
 * cannot loop; an explicit empty djio is the operator opting out; extroute is
 * an explicit topology that djio would contradict. Issue #16021: a saved
 * external Mixer Mode map is a preference the operator set, so an automatic
 * redirect never overrides it either.
 */
export function djioRedirectTarget(
	href: string,
	profile: DjOutputProfile,
	opts: { savedExternalRouting: boolean }
): string | null {
	if (opts.savedExternalRouting) return null;
	const url = new URL(href);
	if (url.searchParams.has('djio') || url.searchParams.has('extroute')) return null;
	url.searchParams.set('djio', profile);
	return url.toString();
}

function _makeDiscrete(node: AudioNode & { channelCount: number }): void {
	node.channelCountMode = 'explicit';
	node.channelInterpretation = 'discrete';
}

/**
 * Issue #16021: which topology a graph build wires when the external routing
 * and a djio profile both resolve. A URL parameter beats a saved preference
 * for one load, so `?djio=` drops the saved Mixer Mode map (flagged for the
 * I/O panel). A URL `?extroute=` with `?djio=` passes through unchanged: both
 * were typed, and `wireAudioOutputTopology` refuses the contradiction.
 */
export function resolveOutputTopologyPrecedence(input: {
	external: { routing: Map<DeckId, number> | null; source: 'url' | 'saved' | null };
	profile: DjOutputProfile | null;
}): {
	routing: Map<DeckId, number> | null;
	source: 'url' | 'saved' | null;
	profile: DjOutputProfile | null;
	saved_routing_yielded_to_djio: boolean;
} {
	const { external, profile } = input;
	if (external.source === 'saved' && external.routing !== null && profile !== null) {
		return { routing: null, source: null, profile, saved_routing_yielded_to_djio: true };
	}
	return { ...external, profile, saved_routing_yielded_to_djio: false };
}

export function wireAudioOutputTopology(input: {
	context: AudioContext;
	routing: Map<DeckId, number> | null;
	profile: DjOutputProfile | null;
	/** The master bus the speakers take (issue #10095: the MONO / STEREO stage's output). */
	masterGain: AudioNode;
	masterMuteGain: GainNode;
	masterDelay: DelayNode;
	headphoneDelay: DelayNode;
}): AudioOutputTopology {
	const { context, routing, profile, masterGain, masterMuteGain, masterDelay, headphoneDelay } =
		input;
	if (routing !== null && profile !== null) {
		throw new Error('extroute and djio are mutually exclusive output topologies');
	}
	if (routing === null && profile === null) {
		masterMuteGain.connect(masterDelay);
		masterDelay.connect(context.destination);
		return {
			externalMerger: null,
			externalRouteAnalyser: null,
			ownedNodes: [],
			multichannelMonitorActive: false,
			roomGain: null,
			roomTopology: 'stereo'
		};
	}
	if (routing !== null) {
		const dest = context.destination;
		// Issue #10119: the same refusal text the I/O panel shows for a saved pair.
		const channelError = externalRoutingChannelError(routing, dest.maxChannelCount);
		if (channelError !== null) throw new Error(channelError);
		dest.channelCount = dest.maxChannelCount;
		dest.channelInterpretation = 'discrete';
		masterMuteGain.channelCount = dest.channelCount;
		_makeDiscrete(masterMuteGain);
		masterDelay.channelCount = dest.channelCount;
		_makeDiscrete(masterDelay);
		// B2BROOM-01: the external mixer's whole output is the room (`whole_output`).
		const roomGain = _makeRoomGain(context, dest.channelCount);
		masterMuteGain.connect(roomGain);
		roomGain.connect(masterDelay);
		masterDelay.connect(dest);
		const externalMerger = context.createChannelMerger(dest.channelCount);
		externalMerger.channelInterpretation = 'discrete';
		externalMerger.connect(masterMuteGain);
		const externalRouteAnalyser = context.createAnalyser();
		externalMerger.connect(externalRouteAnalyser);
		return {
			externalMerger,
			externalRouteAnalyser,
			ownedNodes: [roomGain],
			multichannelMonitorActive: false,
			roomGain,
			roomTopology: 'external'
		};
	}

	const dest = context.destination;
	if (dest.maxChannelCount < 4) {
		throw new Error(
			'djio master12-cue34 needs four output channels - select the Mixtour Pro as the macOS output device and reload'
		);
	}
	dest.channelCount = 4;
	dest.channelInterpretation = 'discrete';
	masterMuteGain.channelCount = 4;
	_makeDiscrete(masterMuteGain);
	// The room delay (CUEOUT-14) is for master 1/2 only: cue 3/4 already
	// carries its own headphone delay, and a second delay there makes cue
	// monitoring late. So the four muted channels are split, the master pair
	// alone passes through masterDelay, and the pairs are merged again. The
	// mute stays ahead of the split so it still silences every channel, and
	// masterDelay stays the last node before the device on the master pair, so
	// a signal injected there (the cue-align chirp) is still past every gain.
	masterDelay.channelCount = 2;
	_makeDiscrete(masterDelay);
	const merger = context.createChannelMerger(4);
	merger.channelInterpretation = 'discrete';
	const masterSplitter = context.createChannelSplitter(2);
	const cueSplitter = context.createChannelSplitter(2);
	masterGain.connect(masterSplitter);
	masterSplitter.connect(merger, 0, 0);
	masterSplitter.connect(merger, 1, 1);
	headphoneDelay.connect(cueSplitter);
	cueSplitter.connect(merger, 0, 2);
	cueSplitter.connect(merger, 1, 3);
	merger.connect(masterMuteGain);
	const mutedSplitter = context.createChannelSplitter(4);
	masterMuteGain.connect(mutedSplitter);
	const roomMerger = context.createChannelMerger(2);
	mutedSplitter.connect(roomMerger, 0, 0);
	mutedSplitter.connect(roomMerger, 1, 1);
	// B2BROOM-01: Speakers gates master 1/2 alone; cue 3/4 keeps the headphone monitor.
	const roomGain = _makeRoomGain(context, 2);
	roomMerger.connect(roomGain);
	roomGain.connect(masterDelay);
	const roomSplitter = context.createChannelSplitter(2);
	masterDelay.connect(roomSplitter);
	const outputMerger = context.createChannelMerger(4);
	outputMerger.channelInterpretation = 'discrete';
	roomSplitter.connect(outputMerger, 0, 0);
	roomSplitter.connect(outputMerger, 1, 1);
	mutedSplitter.connect(outputMerger, 2, 2);
	mutedSplitter.connect(outputMerger, 3, 3);
	outputMerger.connect(dest);
	return {
		externalMerger: null,
		externalRouteAnalyser: null,
		ownedNodes: [
			masterSplitter,
			cueSplitter,
			merger,
			mutedSplitter,
			roomMerger,
			roomGain,
			roomSplitter,
			outputMerger
		],
		multichannelMonitorActive: true,
		roomGain,
		roomTopology: 'multichannel'
	};
}

/** True when a live deck is deliberately heard only through cue channels 3/4. */
export function cueOnlyMonitoringActive(
	profile: DjOutputProfile | null,
	mixer: MixerState,
	decks: Record<DeckId, DeckState>
): boolean {
	return (
		profile === 'master12-cue34' &&
		mixer.master <= 0 &&
		mixer.headphones.level > 0 &&
		mixer.headphones.mix < 1 &&
		DECK_IDS.some(
			(deck) => mixer.channels[deck].cue_enabled && (decks[deck].playing || decks[deck].audible)
		)
	);
}

/** Linear master-path gain below which a silent master bus is the DJ's own
 * doing rather than a dropout, -26 dB. The watchdog's RMS floor is 0.001, so
 * a quiet passage through a nearly closed fader reads as silence well before
 * the fader reaches zero; erring low here would stop a deck mid-set. */
export const MIXER_COMMANDED_SILENCE_GAIN = 0.05;

/** Commanded trim -> fader -> crossfader -> master gain for one deck. EQ is
 * excluded: a full kill still passes signal outside its band. A deck routed
 * out by `?extroute=` goes from its fader straight to the external merger,
 * past the software crossfader and master gain: on its own output only trim
 * and fader count, and on the internal master bus (`busOnly`) it carries
 * nothing at all. A deck an active map leaves out is the reverse: it feeds
 * only the internal bus, which no output carries in that mode. `masterCeilingGain` is the calibrated ceiling's fixed
 * attenuation on the master gain node (1 when off), which a routed deck also
 * skips. */
function _commandedMasterPathGain(
	mixer: MixerState,
	deck: DeckId,
	externallyRouted: ReadonlyMap<DeckId, number> | null,
	masterCeilingGain: number,
	busOnly: boolean,
	externalMixerWired = false,
	trimRangeDb: TrimRangeDb = DEFAULT_TRIM_RANGE_DB
): number {
	const channel = mixer.channels[deck];
	const postFader = trimGainFromKnob(channel.trim, trimRangeDb) * channel.fader;
	if (externallyRouted?.has(deck)) {
		if (externalMixerWired) return busOnly ? 0 : 1;
		return busOnly ? 0 : postFader;
	}
	// Under an active map the device is fed only by the external merger, and
	// `_masterGain` reaches no output (`wireAudioOutputTopology`), so a deck the
	// map leaves out is heard nowhere: it still counts on the bus the watchdog
	// reads, but never toward output-device liveness (Sol P1, PR #6829).
	if (externallyRouted !== null && externallyRouted.size > 0 && !busOnly) return 0;
	const x = mixer.crossfader;
	let crossfade = 1;
	if (channel.assign === 'A') crossfade = Math.cos((x * Math.PI) / 2);
	else if (channel.assign === 'B') crossfade = Math.cos(((1 - x) * Math.PI) / 2);
	return postFader * crossfade * mixer.master * masterCeilingGain;
}

/** Commanded linear gain from one deck to the internal master bus, the tap
 * the silence watchdog reads: trim, fader, crossfader, master and the
 * calibrated ceiling, or 0 for a deck routed out by `?extroute=`, which never
 * feeds that bus. The source gate scales each deck's PCM by this, so it must
 * see the same bus the watchdog measures (Codex P1, PR #6829). */
export function masterBusPathGain(
	mixer: MixerState,
	deck: DeckId,
	externallyRouted: ReadonlyMap<DeckId, number> | null,
	masterCeilingGain: number,
	externalMixerWired = false,
	trimRangeDb: TrimRangeDb = DEFAULT_TRIM_RANGE_DB
): number {
	return _commandedMasterPathGain(
		mixer,
		deck,
		externallyRouted,
		masterCeilingGain,
		true,
		externalMixerWired,
		trimRangeDb
	);
}

/** True when every live deck is held (near) silent by the mixer itself: trim,
 * channel fader, crossfader, master volume or the calibrated master ceiling.
 * A deck cued up with its fader down is playing by design, not dropping out.
 * `externallyRouted` is the active `?extroute=` deck map, whose decks skip
 * the crossfader, master and ceiling. */
export function mixerHoldsLiveDecksSilent(
	mixer: MixerState,
	decks: Record<DeckId, DeckState>,
	externallyRouted: ReadonlyMap<DeckId, number> | null,
	masterCeilingGain: number,
	busOnly = false,
	externalMixerWired = false,
	trimRangeDb: TrimRangeDb = DEFAULT_TRIM_RANGE_DB
): boolean {
	const live = DECK_IDS.filter((deck) => decks[deck].playing || decks[deck].audible);
	return (
		live.length > 0 &&
		live.every(
			(deck) =>
				_commandedMasterPathGain(
					mixer,
					deck,
					externallyRouted,
					masterCeilingGain,
					busOnly,
					externalMixerWired,
					trimRangeDb
				) < MIXER_COMMANDED_SILENCE_GAIN
		)
	);
}

/** Every reason a silent master output is expected while a deck plays.
 * Cue-only monitoring needs no term of its own: it requires a closed master,
 * which `mixerHoldsLiveDecksSilent` already counts for every unrouted deck,
 * while a live `?extroute=` deck skips master and cue and stays armed until
 * its own trim or fader closes (Sol P1, PR #6829). `profile` is kept so this
 * and `masterBusSilenceIsCommanded` take the same arguments. */
export function masterSilenceIsCommanded(
	_profile: DjOutputProfile | null,
	mixer: MixerState,
	decks: Record<DeckId, DeckState>,
	externallyRouted: ReadonlyMap<DeckId, number> | null,
	masterCeilingGain: number,
	externalMixerWired = false,
	trimRangeDb: TrimRangeDb = DEFAULT_TRIM_RANGE_DB
): boolean {
	return mixerHoldsLiveDecksSilent(
		mixer,
		decks,
		externallyRouted,
		masterCeilingGain,
		false,
		externalMixerWired,
		trimRangeDb
	);
}

/** Every reason the internal master bus (`_masterGain`, the only tap the
 * silence watchdog reads) is expected to be silent while a deck plays. Like
 * `masterSilenceIsCommanded`, plus: a deck routed out by `?extroute=` never
 * feeds that bus, so routed-only playback leaves it silent by design. Output
 * device liveness keeps using `masterSilenceIsCommanded`, which still counts
 * a routed deck as live (Codex P1, PR #6829). */
export function masterBusSilenceIsCommanded(
	profile: DjOutputProfile | null,
	mixer: MixerState,
	decks: Record<DeckId, DeckState>,
	externallyRouted: ReadonlyMap<DeckId, number> | null,
	masterCeilingGain: number,
	externalMixerWired = false,
	trimRangeDb: TrimRangeDb = DEFAULT_TRIM_RANGE_DB
): boolean {
	return (
		cueOnlyMonitoringActive(profile, mixer, decks) ||
		mixerHoldsLiveDecksSilent(
			mixer,
			decks,
			externallyRouted,
			masterCeilingGain,
			true,
			externalMixerWired,
			trimRangeDb
		)
	);
}
