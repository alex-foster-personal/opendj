/**
 * Real precomputed-Demucs graph for Rekordbox VOCAL / INST / DRUMS controls.
 *
 * Requirements:
 *   ✔︎ Four decoded parts must be sample-aligned before graph publication.
 *     [if] any part differs in sample rate, frame count, channels, or duration
 *       [then] construction fails before a processor is connected
 *   ✔︎ ✅ 🎯 STEM-8302: trailing codec slack (at most two MP3 frames) is conformed
 *     to the source length at the END; the start never moves.
 *     [if] drums decode 1152 frames long [then] trimmed, not refused
 *     [if] a part is more than 2304 frames off [then] still refused
 *   ✔︎ INST owns the real bass + other branches.
 *     [if] INST is muted [then] both branches gain 0 without subtraction
 *   ✔︎ One schedule is acknowledged only after every branch acknowledges.
 *     [if] a branch schedule fails [then] the group rejects and disconnects
 *   ✔︎ Mute/solo state is deterministic and serializable.
 *     [if] any group is soloed [then] non-solo groups gain 0; mute wins
 *   ✔︎ PERFBATCH-06 / LATENCY-04: precomputed stem bundles before live-generation.
 *     [if] probe is ready [then] use precomputed decode; never consider live gen [else stop]
 *     [if] probe is hydrating [then] await precomputed; never consider live gen [else stop]
 *     [if] probe is unavailable [then] may invoke live-generation fallback once [else stop]
 *     [if] probe is invalid or deck load is stale (null probe) [then] reject; never fallback [else stop]
 */

import {
	decodeStemParts,
	stemDecodeLabels,
	stemDecodeWidth
} from '$lib/player/decode/flac-stem-decode';
import { awaitEagerStemDecodeSlot, eagerStemDecodeIsLive } from '$lib/rb/stem-decode-shed';
import { assertUnitRange, stemLinearFromKnob } from '$lib/player/constants';
import { processorOnsetLeadSec } from '$lib/player/transport/schedule-math';
import { peakEnvelopeYielding, type PeakEnvelope } from '$lib/rb/silence-source-pcm';
import {
	StretchDeckProcessor,
	type StretchAdapterOptions,
	type StretchScheduleChange
} from '$lib/rb/stretch-adapter';
import type {
	StemAlignment,
	StemControl,
	StemControlState,
	StemDeckState,
	StemLoadDetail,
	StemLayout
} from '$lib/rb/stem-types';
import { STEM_CONTROL_IDS } from '$lib/rb/stem-types';
import { filterParamsFromKnob } from '$lib/rb/audio-engine-guards';
import type { PcmHandoff } from '$lib/rb/stretch-pcm-handoff';

export type {
	StemLiveGenerationFallback,
	StemLoadPolicyDecision,
	StemLoadProbeInput
} from '$lib/rb/stem-load-policy';
export { resolveStemLoadPolicy } from '$lib/rb/stem-load-policy';

export const STEM_CONTROLS = STEM_CONTROL_IDS;
export const DEMUCS_PARTS = ['vocals', 'drums', 'bass', 'other'] as const;
export type DemucsPart = (typeof DEMUCS_PARTS)[number];

export const ROFORMER_PARTS = ['vocals', 'instrumental'] as const;

/** Every part name any layout can use. */
export type StemPart = DemucsPart | 'instrumental';

export const STEM_LAYOUT_PARTS: Record<StemLayout, readonly StemPart[]> = {
	demucs4: DEMUCS_PARTS,
	roformer2: ROFORMER_PARTS
};

/** Controls a layout can genuinely drive.
 *
 * roformer2 omits `drums` on purpose. Its `instrumental` part already contains
 * the drums, so there is no drums signal to gain to zero -- a DRUMS button
 * here could only ever do nothing, and a button that does nothing is worse
 * than a button that is visibly unavailable. */
export const STEM_LAYOUT_CONTROLS: Record<StemLayout, readonly StemControl[]> = {
	demucs4: STEM_CONTROL_IDS,
	roformer2: ['vocal', 'instrumental']
};

export type StemControls = Record<StemControl, StemControlState>;
export type StemBuffers = Partial<Record<StemPart, AudioBuffer>>;

export interface StemArtifactIdentity {
	source: 'demucs' | 'roformer';
	model: string;
	layout: StemLayout;
}

/** The layout whose part set exactly matches these buffers. Throws rather than
 * guessing: a buffer set matching no known layout is a contract breach. */
export function layoutOfBuffers(buffers: StemBuffers): StemLayout {
	const keys = Object.keys(buffers).sort().join(',');
	for (const [layout, parts] of Object.entries(STEM_LAYOUT_PARTS)) {
		if ([...parts].sort().join(',') === keys) return layout as StemLayout;
	}
	throw new TypeError(`stem buffers {${keys}} match no known layout`);
}

function _exactKeys(name: string, value: object, keys: readonly string[]): void {
	const actual = Object.keys(value).sort();
	const expected = [...keys].sort();
	if (actual.length !== expected.length || actual.some((key, index) => key !== expected[index])) {
		throw new TypeError(`${name} must contain exactly ${expected.join(', ')}`);
	}
}

/**
 * Q18 rung 1: encoded parts in, decoded StemBuffers out, four workers deep.
 *
 * Lives here rather than beside the decoder because this is the boundary the
 * engine already knows - `stem-graph` is what turns parts into a graph, and
 * `audio-engine.svelte.ts` sits at exactly its `frontend.max_fan_out` ratchet
 * ceiling and can absorb no new module import. The rung, its three refusals
 * and its numbers live in `$lib/player/decode/flac-stem-decode`.
 */
export async function decodeStemBuffers(
	ctx: BaseAudioContext,
	encoded: Partial<Record<StemPart, ArrayBuffer>>,
	parts: readonly StemPart[],
	hooks: { deck?: number; stale?: () => boolean; onDeferred?: () => void; onStart?: () => void } = {}
): Promise<{ buffers: StemBuffers; labels: Record<string, string> }> {
	// PERFMODE-04 (eager-stem-decode): the deck is already playable on its mix
	// buffer at this point, so yielding here under pressure never blocks audio.
	// STEM-47: the hold is bounded and named on the deck (`onDeferred`).
	const waitStartedMs = performance.now();
	const decodeStart = await awaitEagerStemDecodeSlot({
		...(hooks.deck === undefined ? {} : { deck: hooks.deck }),
		...(hooks.stale === undefined ? {} : { stale: hooks.stale }),
		...(hooks.onDeferred === undefined ? {} : { onDeferred: hooks.onDeferred })
	});
	const decodeWaitMs = Math.round(performance.now() - waitStartedMs);
	// A hold can outlive its load (the deck loaded another track): the bound or
	// the shed still ends the wait, and the decode must not run for nothing.
	if (hooks.stale?.() === true) throw new Error('stem decode: the load it belongs to is gone');
	hooks.onStart?.();
	// PERF-STEMDEC-04: one part at a time while a deck is audible, read per part.
	const decoded = await decodeStemParts(ctx, encoded, parts, {
		width: () => stemDecodeWidth(parts.length, eagerStemDecodeIsLive())
	});
	return {
		buffers: decoded.buffers,
		labels: {
			...stemDecodeLabels(decoded.reports),
			decode_width: String(decoded.width),
			decode_start: decodeStart,
			decode_wait_ms: String(decodeWaitMs)
		}
	};
}

export function createDefaultStemControls(): StemControls {
	return {
		vocal: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
		instrumental: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
		drums: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
		bass: { muted: false, solo: false, gain: 0.5, fx_send: 0 },
		other: { muted: false, solo: false, gain: 0.5, fx_send: 0 }
	};
}

export function unavailableStemDeckState(error: string | null = null): StemDeckState {
	return {
		status: 'unavailable',
		source: null,
		model: null,
		layout: null,
		available_controls: [],
		alignment: null,
		controls: createDefaultStemControls(),
		error,
		load: null
	};
}

/** Secondary stem load is in flight; the deck is ALREADY playable on its mix
 * buffer. Distinct from `unavailable` on purpose: `unavailable` is a settled
 * answer (this track has no bundle), `loading` is "not settled yet", and only
 * the second one justifies an on-deck spinner. Controls stay empty so a stem
 * button cannot be armed against a processor that has not arrived. */
export function loadingStemDeckState(
	load: StemLoadDetail = { phase: 'probing', progress: null, reason: null }
): StemDeckState {
	return {
		status: 'loading',
		source: null,
		model: null,
		layout: null,
		available_controls: [],
		alignment: null,
		controls: createDefaultStemControls(),
		error: null,
		load: { ...load, progress: load.progress === null ? null : { ...load.progress } }
	};
}

export function readyStemDeckState(
	identity: StemArtifactIdentity,
	alignment: StemAlignment
): StemDeckState {
	return {
		status: 'ready',
		source: identity.source,
		model: identity.model,
		layout: identity.layout,
		available_controls: [...STEM_LAYOUT_CONTROLS[identity.layout]],
		alignment: { ...alignment },
		controls: createDefaultStemControls(),
		error: null,
		load: null
	};
}

function _validateControls(controls: StemControls): void {
	if (typeof controls !== 'object' || controls === null) {
		throw new TypeError('stem controls must be an object');
	}
	_exactKeys('stem controls', controls, STEM_CONTROLS);
	for (const stem of STEM_CONTROLS) {
		const state = controls[stem];
		if (typeof state !== 'object' || state === null) {
			throw new TypeError(`stem controls.${stem} must be an object`);
		}
		// STEMPERF-11663: fx_send is optional at runtime (missing = 0) so older
		// snapshots and {muted, solo, gain} literals stay valid; filter likewise (missing = 0.5).
		_exactKeys(`stem controls.${stem}`, state, [
			'muted',
			'solo',
			'gain',
			...('fx_send' in state ? ['fx_send'] : []),
			...('filter' in state ? ['filter'] : [])
		]);
		if (typeof state.muted !== 'boolean' || typeof state.solo !== 'boolean') {
			throw new TypeError(`stem controls.${stem} mute/solo values must be boolean`);
		}
		assertUnitRange(`stem controls.${stem}.gain`, state.gain);
		if (state.fx_send !== undefined) assertUnitRange(`stem controls.${stem}.fx_send`, state.fx_send);
		if (state.filter !== undefined) assertUnitRange(`stem controls.${stem}.filter`, state.filter);
	}
}

/** STEMPERF-11663: per-part FX send levels (0..1 linear, no knob law). In
 * demucs4 the instrumental control is the group parent of bass and other; a
 * send cannot be multiplied by a parent that defaults to 0, so the larger wins. */
export function stemPartSends(
	controls: StemControls,
	layout: StemLayout = 'demucs4'
): Partial<Record<StemPart, number>> {
	_validateControls(controls);
	const send = (stem: StemControl): number => controls[stem].fx_send ?? 0;
	if (layout === 'roformer2') {
		return { vocals: send('vocal'), instrumental: send('instrumental') };
	}
	return {
		vocals: send('vocal'),
		drums: send('drums'),
		bass: Math.max(send('bass'), send('instrumental')),
		other: Math.max(send('other'), send('instrumental'))
	};
}

/** STEMPERF-11663: one part's dry gain (1) and FX send (0), both fed from the
 * part's stretch processor output in parallel. */
export function createStemPartBus(
	context: Pick<BaseAudioContext, 'createGain'>,
	source: { connect(node: AudioNode): unknown }
): { gain: GainNode; send: GainNode } {
	const gain = context.createGain();
	gain.gain.value = 1;
	const send = context.createGain();
	send.gain.value = 0;
	source.connect(gain);
	source.connect(send);
	return { gain, send };
}

export function stemPartGains(
	controls: StemControls,
	layout: StemLayout = 'demucs4'
): Partial<Record<StemPart, number>> {
	_validateControls(controls);
	// Solo is evaluated over the controls this LAYOUT owns. Counting a soloed
	// DRUMS on a roformer2 deck would silence both real parts and play nothing
	// -- a control the layout cannot drive must not be able to mute the deck.
	const owned = STEM_LAYOUT_CONTROLS[layout];
	const anySolo = owned.some((stem) => controls[stem].solo);
	const gain = (stem: StemControl, parent?: StemControl): number => {
		const state = controls[stem];
		const group = parent === undefined ? undefined : controls[parent];
		const gate = !state.muted && !group?.muted && (!anySolo || state.solo || group?.solo) ? 1 : 0;
		return gate * stemLinearFromKnob(state.gain) * (group === undefined ? 1 : stemLinearFromKnob(group.gain));
	};
	if (layout === 'roformer2') {
		return { vocals: gain('vocal'), instrumental: gain('instrumental') };
	}
	return {
		vocals: gain('vocal'),
		drums: gain('drums'),
		bass: gain('bass', 'instrumental'),
		other: gain('other', 'instrumental')
	};
}

/** Intentional zero gains are not a dropout. Every transporting deck must
 * have a ready graph with every real branch gated off; an unavailable graph
 * or a different live deck keeps the normal output watchdog armed. */
export function playingStemsIntentionallySilent(
	decks: readonly { playing: boolean; audible: boolean; transport_pending: boolean; stems: StemDeckState }[]
): boolean {
	const live = decks.filter((deck) => deck.playing || deck.audible || deck.transport_pending);
	return live.length > 0 && live.every(({ stems }) =>
		stems.status === 'ready' && stems.layout !== null &&
		Object.values(stemPartGains(stems.controls, stems.layout)).every((gain) => gain === 0));
}

export function validateStemBufferAlignment(buffers: StemBuffers): StemAlignment {
	if (typeof buffers !== 'object' || buffers === null) {
		throw new TypeError('stem buffers must be an object');
	}
	const parts = STEM_LAYOUT_PARTS[layoutOfBuffers(buffers)];
	// `vocals` is in every layout, so it is always a valid reference.
	const reference = buffers.vocals as AudioBuffer;
	if (
		!Number.isFinite(reference.sampleRate) ||
		reference.sampleRate <= 0 ||
		!Number.isInteger(reference.length) ||
		reference.length <= 0 ||
		!Number.isInteger(reference.numberOfChannels) ||
		reference.numberOfChannels < 1 ||
		reference.numberOfChannels > 2 ||
		!Number.isFinite(reference.duration) ||
		reference.duration <= 0
	) {
		throw new RangeError('stem alignment reference metadata is invalid');
	}
	for (const part of parts) {
		const buffer = buffers[part] as AudioBuffer;
		if (
			buffer.sampleRate !== reference.sampleRate ||
			buffer.length !== reference.length ||
			buffer.numberOfChannels !== reference.numberOfChannels ||
			Math.abs(buffer.duration - reference.duration) > 1 / reference.sampleRate
		) {
			throw new Error(
				`stem alignment mismatch for ${part}: expected ${reference.sampleRate}Hz, ` +
					`${reference.length} frames, ${reference.numberOfChannels} channels, ` +
					`${reference.duration}s; got ${buffer.sampleRate}Hz, ${buffer.length} frames, ` +
					`${buffer.numberOfChannels} channels, ${buffer.duration}s`
			);
		}
	}
	return {
		sample_rate_hz: reference.sampleRate,
		frame_count: reference.length,
		channel_count: reference.numberOfChannels,
		duration_ms: reference.duration * 1000
	};
}

/** Samples in one MPEG-1 Layer III frame: the unit an MP3 encode is padded in. */
export const MP3_FRAME_SAMPLES = 1152;

/**
 * STEM-8302: the most a decoded part may differ in length from the source and
 * still be conformed rather than refused, in frames. Two MP3 frames (52 ms at
 * 44.1 kHz). Every real excess seen is TRAILING codec slack, never a timing
 * offset: the libsndfile/LAME encoder emits one packet past the Xing frame
 * count on some parts (CoreAudio decodes it, ffmpeg's gapless path drops it),
 * and a 48 kHz source resampled to 44.1 kHz rounds to +/-1 frame. A genuinely
 * wrong stem (another track, another edit) is seconds off and still refuses.
 */
export const STEM_LENGTH_TOLERANCE_FRAMES = 2 * MP3_FRAME_SAMPLES;

/**
 * STEM-8302: trim or silence-pad each part at its END to exactly `targetFrames`
 * (the decoded source's length) when it is within STEM_LENGTH_TOLERANCE_FRAMES.
 * The start is never touched: decoders drop the same encoder priming from
 * every part, so the parts already share sample 0 with the source. A part
 * that differs in rate or channels, or by more than the tolerance, is
 * returned unchanged so validateStemBufferAlignment and the engine's
 * stem/source check still refuse it with their own messages.
 */
export function conformStemBuffersToFrameCount(
	ctx: Pick<BaseAudioContext, 'createBuffer'>,
	buffers: StemBuffers,
	targetFrames: number,
	targetSampleRate: number
): StemBuffers {
	if (!Number.isInteger(targetFrames) || targetFrames <= 0) {
		throw new RangeError(`stem target frame count must be a positive integer, got ${targetFrames}`);
	}
	const conformed: StemBuffers = {};
	for (const [part, buffer] of Object.entries(buffers) as [StemPart, AudioBuffer][]) {
		const excess = buffer.length - targetFrames;
		conformed[part] =
			excess === 0 ||
			Math.abs(excess) > STEM_LENGTH_TOLERANCE_FRAMES ||
			buffer.sampleRate !== targetSampleRate
				? buffer
				: _withLength(ctx, buffer, targetFrames);
	}
	return conformed;
}

function _withLength(
	ctx: Pick<BaseAudioContext, 'createBuffer'>,
	buffer: AudioBuffer,
	frames: number
): AudioBuffer {
	const out = ctx.createBuffer(buffer.numberOfChannels, frames, buffer.sampleRate);
	const kept = Math.min(frames, buffer.length);
	for (let channel = 0; channel < buffer.numberOfChannels; channel++) {
		out.copyToChannel(buffer.getChannelData(channel).subarray(0, kept), channel);
	}
	return out;
}

function _aggregateFailures(operation: string, outcomes: readonly PromiseSettledResult<void>[]): void {
	const failures = outcomes.flatMap((outcome) =>
		outcome.status === 'rejected' ? [outcome.reason] : []
	);
	if (failures.length > 0) {
		throw new AggregateError(failures, `aligned stem ${operation} failed on ${failures.length} branch(es)`);
	}
}

export interface SchedulableStemProcessor {
	schedule(outputTime: number, change: StretchScheduleChange): Promise<void>;
}

export async function scheduleAlignedStemProcessors(
	processors: Partial<Record<StemPart, SchedulableStemProcessor>>,
	outputTime: number,
	change: StretchScheduleChange,
	layout: StemLayout = 'demucs4'
): Promise<void> {
	const parts = STEM_LAYOUT_PARTS[layout];
	_exactKeys('stem processors', processors, parts);
	const outcomes = await Promise.allSettled(
		parts.map((part) => (processors[part] as SchedulableStemProcessor).schedule(outputTime, change))
	);
	_aggregateFailures('schedule', outcomes);
}

/** Test seam for AlignedStemDeckProcessor.create; production uses the defaults. */
export interface AlignedStemCreateDeps {
	createProcessor?: (context: AudioContext, options: StretchAdapterOptions) => Promise<StretchDeckProcessor>;
	scanEnvelope?: (buffer: AudioBuffer) => Promise<PeakEnvelope>;
}

/** Four real time-stretch processors sharing exact schedules and summing into
 * the existing deck analyser. No original-mix bypass exists once selected. */
export class AlignedStemDeckProcessor {
	readonly #context: AudioContext;
	readonly #processors: Partial<Record<StemPart, StretchDeckProcessor>>;
	readonly #gains: Partial<Record<StemPart, GainNode>>;
	/** #14217: per part, the gain steps laid after now by the last timeline (time order). */
	readonly #waitingGains = new Map<StemPart, { atSec: number; value: number }[]>();
	/** STEMPERF-11663: per-part FX sends, tapped from the processor in parallel
	 * with the part gain (pre-fader): mute, solo and gain gate only the dry path. */
	readonly #sends: Partial<Record<StemPart, GainNode>>;
	/** Per-part filter (channel FILTER law), made on first use and wired between the
	 * processor and the part gain only outside the dead zone. */
	readonly #filters = new Map<StemPart, BiquadFilterNode>();
	readonly #latencySec: number;
	readonly #layout: StemLayout;
	readonly #parts: readonly StemPart[];
	readonly #envelopes: Readonly<Partial<Record<StemPart, PeakEnvelope>>>;
	#controls: StemControls = createDefaultStemControls();

	private constructor(
		context: AudioContext,
		processors: Partial<Record<StemPart, StretchDeckProcessor>>,
		gains: Partial<Record<StemPart, GainNode>>,
		sends: Partial<Record<StemPart, GainNode>>,
		latencySec: number,
		layout: StemLayout,
		envelopes: Partial<Record<StemPart, PeakEnvelope>>
	) {
		this.#context = context;
		this.#processors = processors;
		this.#gains = gains;
		this.#sends = sends;
		this.#latencySec = latencySec;
		this.#layout = layout;
		this.#parts = STEM_LAYOUT_PARTS[layout];
		this.#envelopes = Object.freeze({ ...envelopes });
	}

	/** Per-part block-peak envelopes taken before the PCM moved to the worklet:
	 * the silence watchdog's only view of what each part holds (AUDIOLIVE-17). */
	get sourcePeakEnvelopes(): Readonly<Partial<Record<StemPart, PeakEnvelope>>> {
		return this.#envelopes;
	}

	get layout(): StemLayout {
		return this.#layout;
	}

	/** Controls this deck can drive; the rest must render inert. */
	get availableControls(): readonly StemControl[] {
		return STEM_LAYOUT_CONTROLS[this.#layout];
	}

	static async create(
		context: AudioContext,
		buffers: StemBuffers,
		options: StretchAdapterOptions,
		deps: AlignedStemCreateDeps = {}
	): Promise<{ processor: AlignedStemDeckProcessor; alignment: StemAlignment; pcmHandoff: PcmHandoff }> {
		const createProcessor = deps.createProcessor ?? ((c, o) => StretchDeckProcessor.create(c, o));
		const scanEnvelope = deps.scanEnvelope ?? peakEnvelopeYielding;
		const alignment = validateStemBufferAlignment(buffers);
		const layout = layoutOfBuffers(buffers);
		const parts = STEM_LAYOUT_PARTS[layout];
		const processors: Partial<Record<StemPart, StretchDeckProcessor>> = {};
		const gains: Partial<Record<StemPart, GainNode>> = {};
		const sends: Partial<Record<StemPart, GainNode>> = {};
		const envelopes: Partial<Record<StemPart, PeakEnvelope>> = {};
		try {
			// PERF-STEMDEC (#9988): the per-part branches are independent, so they are
			// built concurrently; each part still scans, creates and loads in order.
			const built = await Promise.allSettled(
				parts.map(async (part) => {
					// AUDIOLIVE-17: the last moment this thread can read the part. ~30 ms
					// per 6 min part (private-path-redacted), so it is scanned
					// in yielding slices: a live upgrade must not hold Class A controls.
					envelopes[part] = await scanEnvelope(buffers[part] as AudioBuffer);
					let processor: StretchDeckProcessor;
					try {
						processor = await createProcessor(context, options);
					} catch (cause) {
						throw new Error(`stem processor create failed for part ${part}`, { cause });
					}
					processors[part] = processor;
					// PERF-STEMDEC-05: `buffers` is CONSUMED. Nothing reads a stem
					// AudioBuffer after its processor holds the PCM, so the channels
					// move instead of being copied on the main thread.
					let handoff: PcmHandoff;
					try {
						handoff = await processor.load(buffers[part] as AudioBuffer, 'transfer');
					} catch (cause) {
						throw new Error(`stem processor load failed for part ${part}`, { cause });
					}
					const bus = createStemPartBus(context, processor);
					gains[part] = bus.gain;
					sends[part] = bus.send;
					return handoff;
				})
			);
			const firstFailure = built.find((outcome) => outcome.status === 'rejected');
			if (firstFailure) throw (firstFailure as PromiseRejectedResult).reason;
			const handoffs = built.map((outcome) => (outcome as PromiseFulfilledResult<PcmHandoff>).value);
			const latencies = await Promise.all(
				parts.map((part) => (processors[part] as StretchDeckProcessor).latencySec())
			);
			const latencySec = latencies[0];
			if (latencies.some((latency) => Math.abs(latency - latencySec) > 1 / alignment.sample_rate_hz)) {
				throw new Error(`stem processor latency alignment mismatch: ${latencies.join(', ')}`);
			}
			// LATENCY round 2. Equal REPORTED latency is not the property the
			// transport floor consumes: the schedule lead is derived from the ONSET
			// RAMP, and branches that reach full level at different times are a
			// moving comb filter on their own sum, which no amount of schedule
			// alignment fixes. Today the lead is a pure function of the latency, so
			// this cannot fail while the check above passes - it is here so a future
			// ramp source (a measured ramp, or a per-branch block) cannot quietly
			// break the invariant while the older assertion still reads green.
			const leads = latencies.map((latency) => processorOnsetLeadSec(latency));
			if (leads.some((lead) => Math.abs(lead - leads[0]) > 1 / alignment.sample_rate_hz)) {
				throw new Error(
					`stem processor onset-lead mismatch: ${leads.join(', ')}; branches with ` +
						'different onset ramps reach full level at different times, so the summed ' +
						'output combs on every start'
				);
			}
			return {
				processor: new AlignedStemDeckProcessor(
					context, processors, gains, sends, latencySec, layout, envelopes
				),
				alignment,
				pcmHandoff: handoffs.every((handoff) => handoff === 'transfer') ? 'transfer' : 'copy'
			};
		} catch (error) {
			const cleanupFailures: unknown[] = [];
			for (const part of parts) {
				try {
					await processors[part]?.dispose();
				} catch (cleanupError) {
					cleanupFailures.push(cleanupError);
				}
				try {
					gains[part]?.disconnect();
				} catch (cleanupError) {
					cleanupFailures.push(cleanupError);
				}
				try {
					sends[part]?.disconnect();
				} catch (cleanupError) {
					cleanupFailures.push(cleanupError);
				}
			}
			if (cleanupFailures.length > 0) {
				throw new AggregateError(
					[error, ...cleanupFailures],
					'stem graph construction and cleanup failed'
				);
			}
			throw error;
		}
	}

	connect(destination: AudioNode): void {
		for (const part of this.#parts) this.#gains[part]?.connect(destination);
	}

	/** STEMPERF-11663: the per-part FX sends, read by tests. */
	get fxSends(): Readonly<Partial<Record<StemPart, GainNode>>> {
		return Object.freeze({ ...this.#sends });
	}

	/** STEMPERF-11663: wire every part's FX send to the engine-injected send
	 * destination (the channel's stemFxSend bus into the colour FX input). */
	connectFxSend(destination: AudioNode): void {
		for (const part of this.#parts) this.#sends[part]?.connect(destination);
	}

	disconnect(): void {
		const failures: unknown[] = [];
		for (const part of this.#parts) {
			try {
				this.#processors[part]?.disconnect();
			} catch (error) {
				failures.push(error);
			}
			try {
				this.#gains[part]?.disconnect();
			} catch (error) {
				failures.push(error);
			}
			try {
				this.#sends[part]?.disconnect();
			} catch (error) {
				failures.push(error);
			}
			try {
				this.#filters.get(part)?.disconnect();
			} catch (error) {
				failures.push(error);
			}
		}
		if (failures.length === 1) throw failures[0];
		if (failures.length > 1) throw new AggregateError(failures, 'stem graph disconnect failed');
	}

	/** Set one part's filter (0..1, channel FILTER law). Inside the dead zone the part
	 * plays processor -> gain with no filter in the path; outside it the part's biquad
	 * sits between them as a lowpass or highpass. The FX send stays tapped pre-filter. */
	setPartFilter(part: StemPart, value: number): void {
		if (!this.#parts.includes(part)) {
			throw new TypeError(`stem filter: part ${String(part)} is not in layout ${this.#layout}`);
		}
		if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 1) {
			throw new RangeError(`stem filter for part ${part} must be finite in 0..1, got ${String(value)}`);
		}
		const processor = this.#processors[part];
		const gain = this.#gains[part];
		const send = this.#sends[part];
		if (processor === undefined || gain === undefined || send === undefined) {
			throw new Error(`stem filter: part ${part} has no graph`);
		}
		const params = filterParamsFromKnob(value);
		const active = params.lpWetGain > 0 || params.hpWetGain > 0;
		let filter = this.#filters.get(part);
		if (!active) {
			if (filter === undefined) return;
			this.#filters.delete(part);
			processor.disconnect();
			filter.disconnect();
			processor.connect(gain);
			processor.connect(send);
			return;
		}
		const fresh = filter === undefined;
		filter ??= this.#context.createBiquadFilter();
		filter.type = params.lpWetGain > 0 ? 'lowpass' : 'highpass';
		filter.frequency.value = params.lpWetGain > 0 ? params.lpHz : params.hpHz;
		if (!fresh) return;
		this.#filters.set(part, filter);
		processor.disconnect();
		processor.connect(filter);
		processor.connect(send);
		filter.connect(gain);
	}

	async dispose(): Promise<void> {
		const failures: unknown[] = [];
		for (const part of this.#parts) {
			try {
				this.#gains[part]?.disconnect();
			} catch (error) {
				failures.push(error);
			}
			try {
				this.#sends[part]?.disconnect();
			} catch (error) {
				failures.push(error);
			}
			try {
				this.#filters.get(part)?.disconnect();
			} catch (error) {
				failures.push(error);
			}
		}
		const outcomes = await Promise.allSettled(
			this.#parts.map((part) => (this.#processors[part] as StretchDeckProcessor).dispose())
		);
		for (const outcome of outcomes) {
			if (outcome.status === 'rejected') failures.push(outcome.reason);
		}
		if (failures.length === 1) throw failures[0];
		if (failures.length > 1) throw new AggregateError(failures, 'stem graph disposal failed');
	}

	async latencySec(): Promise<number> {
		return this.#latencySec;
	}

	async schedule(outputTime: number, change: StretchScheduleChange): Promise<void> {
		try {
			await scheduleAlignedStemProcessors(
				this.#processors, outputTime, change, this.#layout
			);
		} catch (error) {
			try {
				await this.dispose();
			} catch (disconnectError) {
				throw new AggregateError(
					[error, disconnectError],
					'stem schedule and graph disconnect failed'
				);
			}
			throw error;
		}
	}

	async stop(outputTime: number): Promise<void> {
		await this.schedule(outputTime, { active: false });
	}

	setControls(controls: StemControls): void {
		_validateControls(controls);
		const now = this.#context.currentTime;
		this.#setPartGains(controls, now);
		const sends = stemPartSends(controls, this.#layout);
		for (const part of this.#parts) {
			this.#sends[part]?.gain.setTargetAtTime(sends[part] ?? 0, now, 0.01);
		}
		const copy = (state: StemControls[StemControl]) => ({ ...state, fx_send: state.fx_send ?? 0 });
		this.#controls = {
			vocal: copy(controls.vocal),
			instrumental: copy(controls.instrumental),
			drums: copy(controls.drums),
			bass: copy(controls.bass),
			other: copy(controls.other)
		};
	}

	/** #14376: drop the waiting gain automation, from now on, of every part that one control drives. */
	cancelStemGain(stem: StemControl): void {
		const muted = stemPartGains({ ...this.#controls, [stem]: { ...this.#controls[stem], gain: 0 } }, this.#layout);
		const full = stemPartGains({ ...this.#controls, [stem]: { ...this.#controls[stem], gain: 1, muted: false } }, this.#layout);
		for (const part of this.#parts) {
			if (muted[part] === full[part]) continue;
			this.#gains[part]?.gain.cancelScheduledValues(this.#context.currentTime);
			this.#waitingGains.delete(part);
		}
	}

	/**
	 * #14217: the part gains from now on, for plan stem steps that wait on the audio clock: each entry's controls start
	 * on its context time (time order; of the entries already due, the last starts now). Only the part gains: the sends
	 * and the held controls stay as the DJ set them. A part's automation after now is dropped only when what it waits
	 * for changed, so a move on one part leaves another part's waiting step in place (#14376).
	 */
	setGainTimeline(entries: readonly { atSec: number; controls: StemControls }[]): void {
		const now = this.#context.currentTime;
		const due = entries.filter((_, i) => entries[i + 1] === undefined || entries[i + 1].atSec > now);
		const laid = due.map(({ atSec, controls }) => ({ atSec: Math.max(atSec, now), gains: stemPartGains(controls, this.#layout) }));
		for (const part of this.#parts) {
			const node = this.#gains[part];
			const first = laid[0]?.gains[part];
			if (laid.length === 0) continue;
			if (first === undefined || node === undefined) {
				throw new Error(`stem gain missing for part ${part} in layout ${this.#layout}`);
			}
			// The values this part waits for after now: an entry that leaves the part's gain as it was lays nothing.
			const waiting: { atSec: number; value: number }[] = [];
			let before = first;
			for (const { atSec, gains } of laid.slice(1)) {
				const value = gains[part];
				if (value === undefined) throw new Error(`stem gain missing for part ${part} in layout ${this.#layout}`);
				if (value !== before) waiting.push({ atSec, value });
				before = value;
			}
			const was = (this.#waitingGains.get(part) ?? []).filter((event) => event.atSec > now);
			const same = was.length === waiting.length && was.every((event, i) => event.atSec === waiting[i].atSec && event.value === waiting[i].value);
			if (was.length > 0 && !same) node.gain.cancelScheduledValues(now);
			node.gain.setTargetAtTime(first, now, 0.01);
			if (!same) for (const { atSec, value } of waiting) node.gain.setTargetAtTime(value, atSec, 0.01);
			this.#waitingGains.set(part, waiting);
		}
	}

	#setPartGains(controls: StemControls, atSec: number): void {
		const gains = stemPartGains(controls, this.#layout);
		for (const part of this.#parts) {
			const value = gains[part];
			const node = this.#gains[part];
			if (value === undefined || node === undefined) {
				throw new Error(`stem gain missing for part ${part} in layout ${this.#layout}`);
			}
			node.gain.setTargetAtTime(value, atSec, 0.01);
		}
	}

	/** STEMPERF-11663: ramp one control's FX send. Touches only the send nodes
	 * whose level changes; the part gains (the dry path) are never ramped. */
	setStemFxSend(stem: StemControl, value: number): void {
		assertUnitRange('setStemFxSend', value);
		if (!STEM_LAYOUT_CONTROLS[this.#layout].includes(stem)) {
			throw new TypeError(`stem layout ${this.#layout} has no ${stem} control`);
		}
		const before = stemPartSends(this.#controls, this.#layout);
		const next: StemControls = {
			...this.#controls,
			[stem]: { ...this.#controls[stem], fx_send: value }
		};
		const after = stemPartSends(next, this.#layout);
		for (const part of this.#parts) {
			const level = after[part] ?? 0;
			if (level === (before[part] ?? 0)) continue;
			this.#sends[part]?.gain.setTargetAtTime(level, this.#context.currentTime, 0.01);
		}
		this.#controls = next;
	}

	controls(): StemControls {
		return {
			vocal: { ...this.#controls.vocal },
			instrumental: { ...this.#controls.instrumental },
			drums: { ...this.#controls.drums },
			bass: { ...this.#controls.bass },
			other: { ...this.#controls.other }
		};
	}
}

/** STEMPERF-11663: wire a stem processor's FX sends to the channel's stemFxSend
 * bus. Lives here so the instanceof uses the class's own module. */
export function connectStemFxSend(
	processor: unknown,
	nodes: { stemFxSend?: GainNode } | null | undefined
): void {
	if (!(processor instanceof AlignedStemDeckProcessor)) return;
	if (nodes === null || nodes === undefined || nodes.stemFxSend === undefined) return;
	processor.connectFxSend(nodes.stemFxSend);
}
