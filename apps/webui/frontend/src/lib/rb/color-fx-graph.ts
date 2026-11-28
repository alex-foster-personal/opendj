/**
 * Color FX, graph half (COLORFX-01..03): the per-channel SPACE / ECHO nodes and
 * the targets -> AudioParam drive. No Svelte state, so the same module runs in
 * the node tests (fake context) and in the headless Chromium render test (real
 * OfflineAudioContext), which is what the objective checks measure.
 *
 * Spliced once per channel per audio context, on the first non-FILTER use,
 * beside the channel's color bus (the sum of the FILTER branches):
 *
 *   colorBus -+-> dryGate (1.0 idle; echo_out closes it) -> cue / fader -------+
 *             +-> toneDark (lowpass)    -> darkSend   -+                         |
 *             +-> toneBright (highpass) -> brightSend -+-> fxIn -+-> echoIn -> echo kernel (loop sum -> two
 *                                                               |            crossfaded lines <-> loopHp -> loopLp -> feedback)
 *                                                               |            -> echoReturn ----------> cue / fader
 *                                                               +-> spaceIn -> space (convolver) -> spaceReturn -> cue / fader
 *
 * Placement (COLORFX-10754): the deck's stems sum upstream of trim, so the send
 * hears the stem balance and a muted stem sends nothing new while the loop
 * rings out. The send taps `colorBus`, after EQ and FILTER. Both returns feed
 * the channel's cue and fader only, so the phones hear the effect and the
 * channel fader cuts the wet tail (a pre-fader insert, DJM-A9 behaviour,
 * private-path-redacted section 3). Pre-EQ placement (the A9
 * diagram) is an open question. tests/unit/color-fx-placement.test.mjs and
 * tests/e2e/color-fx-placement-render.spec.ts pin this, so a move must change
 * them on purpose.
 *
 * The convolver is attached only when a SPACE send first opens: it is the
 * expensive node (current send-open and send-closed CPU measurements are in
 * private-path-redacted, FX CPU table),
 * so a channel that only ever echoes never pays for it. Once the send
 * has been closed for the whole tail plus a hold (`spaceDetachDelaySec`), the
 * convolver is detached again (`detachIdleSpace`); the next real turn attaches
 * a fresh one. Both happen while every send into it is closed, so neither can
 * click, and the detach waits until the tail is below -90 dB.
 *
 * SPACE variants (#10078, reverb-variants.ts): an RT60 change while attached
 * swaps voices, never the buffer (a reassigned buffer cuts the tail): the new
 * voice fades in behind its own gate over COLOR_FX_RAMP_SEC while the old gate
 * fades out, and the old voice rings out into the return until its tail is
 * gone (`spaceRetired`, `releaseRetiredSpace`). The full-wet offset ramps the
 * return. The engine (convolver or the #9817 FDN, space-fdn.ts) changes only
 * once the send has been closed for `spaceEngineSwitchWaitSec`.
 *
 * Native nodes only: DelayNode, ConvolverNode and BiquadFilterNode render inside
 * the browser's audio thread with buffers sized at splice, so nothing allocates
 * per render quantum. The returns are fixed gains: the knob only ever moves the
 * sends and the effect inputs, so an effect switch or a return to center
 * crossfades what goes IN and lets what is already in the loop ring out. A retune
 * crossfades the two echo lines over 30 ms and never ramps a delay time.
 *
 * CRUSH (SNDCOL-10655) is a separate branch, tapped BEFORE the FILTER from the
 * channel's `high` EQ node and returned into the color bus, crossfaded
 * linearly against `filterDry` (`color-fx-crush.ts`):
 *
 *   high -+-> filterDry / filterLp / filterHp -> colorBus
 *         +-> crush worklet -> highpass -> crushWet -> colorBus
 */
import { filterSideCorners } from './filter-slope';
import {
	COLOR_FX_ECHO_BEATS,
	COLOR_FX_MIN_BPM,
	colorFxTargets,
	echoDelaySeconds,
	type ColorFxSettings,
	type ColorFxTargets
} from './color-fx';
import {
	COLORFX_SEND_TONE_ENDS,
	COLORFX_SEND_TONE_VARIANT,
	COLORFX_WET_RETURN_GAIN,
	COLORFX_WET_RETURN_VARIANT
} from './color-fx-variants';
import {
	ECHO_DEFAULT_DIVISION_BEATS,
	ECHO_DEFAULT_DIVISION_VARIANT,
	ECHO_FEEDBACK_VARIANT,
	ECHO_FEEDBACK_VOICING,
	ECHO_LOOP_TONE_HZ,
	ECHO_LOOP_TONE_VARIANT,
	ECHO_TAPE_GLIDE_VARIANT,
	ECHO_TAPE_GLIDE_VOICING
} from './fx/echo-variants';
import { onVariantChange } from './variant-prefs';
import {
	CRUSH_CLOSED,
	applyCrushTargets,
	buildCrushGraph,
	crushTargets,
	type CrushGraph,
	type CrushVoicing
} from './color-fx-crush';
import { buildEchoKernel, type EchoKernel } from './fx/echo-kernel';
import { glideCorner } from './filter-glide';
import { SPACE_IMPULSE_SEED, spaceImpulse } from './space-impulse';
import {
	FILTER_GLIDE_DOMAIN_BY_VARIANT,
	FILTER_GLIDE_DOMAIN_VARIANT,
	FILTER_GLIDE_SEC_BY_VARIANT,
	FILTER_GLIDE_TIME_VARIANT
} from './filter-variants';
import {
	REVERB_ENGINE_VARIANT,
	REVERB_FULL_WET_OFFSET_DB,
	REVERB_FULL_WET_VARIANT,
	REVERB_RT60_MID_SEC,
	REVERB_RT60_MID_VARIANT,
	type SpaceEngine
} from './reverb-variants';
import { SPACE_FDN_LEVEL_MATCH, createSpaceFdnNode } from './space-fdn';
import { FILTER_GLIDE_DOMAIN, FILTER_GLIDE_S, type FilterGlideDomain } from '$lib/player/constants';

/** Longest echo line: the longest division at the slowest accepted tempo. */
export const COLOR_FX_ECHO_MAX_DELAY_SEC = Math.max(...COLOR_FX_ECHO_BEATS) * (60 / COLOR_FX_MIN_BPM);

/** Echo feedback per repeat (0.55 = about -5.2 dB a repeat) and the loop's tone. */
export const ECHO_FEEDBACK = 0.55;
export const ECHO_LOOP_HP_HZ = 180;
export const ECHO_LOOP_LP_HZ = 3000;
export const ECHO_WET_GAIN = 0.8;

/** SPACE tail: the low band decays 60 dB over this many seconds, the highs in half (space-impulse.ts). */
export const SPACE_RT60_SEC = 2.6;
export const SPACE_WET_GAIN = 0.8;

/** How long a SPACE send must stay closed AFTER its tail has gone before the
 * convolver detaches: long enough that a DJ parking the knob at center between
 * phrases does not pay a re-attach on every turn. */
export const SPACE_DETACH_HOLD_SEC = 3;
/** Level the tail must be under before a detach (dB re full send). */
export const SPACE_DETACH_FLOOR_DB = -90;

/** Time constant for knob and effect-switch moves (matches PARAM_SMOOTH_S). */
export const COLOR_FX_RAMP_SEC = 0.01;

/** Seconds a COLOR_FX_RAMP_SEC ramp takes to fall `db` (negative) below its start. */
function _rampToDbSec(db: number): number {
	return COLOR_FX_RAMP_SEC * Math.log(10 ** (-db / 20));
}

/** Voicing overrides, for the blind A/B page's variants. The shipped voicing is the defaults. */
export interface ColorFxGraphOptions {
	/** Checked by the kernel's setFeedback law: a value outside [0, 0.95] throws. */
	echoFeedback?: number;
	spaceSeconds?: number;
	echoWet?: number;
	spaceWet?: number;
	/** SPACE full-wet offset (dB) on top of `spaceWet` (#10078); 0 when absent. */
	spaceFullWetDb?: number;
	/** Engine a SPACE attach builds (#10078); the convolver when absent. */
	spaceEngine?: SpaceEngine;
	/** Loop corners (#10067 loop tone); ECHO_LOOP_HP_HZ / ECHO_LOOP_LP_HZ when absent. */
	echoLoopHpHz?: number;
	echoLoopLpHz?: number;
	/** TAPE glide time constant, or null to crossfade TAPE retunes (#10067); the kernel's when absent. */
	echoTapeGlideSec?: number | null;
	/** Test/A-B override of the idle-detach delay (seconds after the send closed). */
	spaceIdleDetachSec?: number;
	/** A/B override of the tone sweep's far end points (Hz), passed to colorFxTargets. */
	darkHzFar?: number;
	brightHzFar?: number;
	/** FILTER corner glide (#10081); FILTER_GLIDE_DOMAIN / FILTER_GLIDE_S when absent. */
	filterGlideDomain?: FilterGlideDomain;
	filterGlideSec?: number;
}

export interface ColorFxGraph {
	toneDark: BiquadFilterNode;
	toneBright: BiquadFilterNode;
	darkSend: GainNode;
	brightSend: GainNode;
	fxIn: GainNode;
	echoIn: GainNode;
	/** The shared echo loop; retunes crossfade its two lines. */
	echo: EchoKernel;
	echoLoopHp: BiquadFilterNode;
	echoLoopLp: BiquadFilterNode;
	echoFeedback: GainNode;
	echoReturn: GainNode;
	spaceIn: GainNode;
	/** The attached SPACE voice's engine input; null until the channel first selects SPACE (see attachSpace). */
	space: ConvolverNode | AudioWorkletNode | null;
	/** The attached SPACE voice, or null. */
	spaceVoice: SpaceVoice | null;
	/** Voices an RT60 change replaced, ringing out into the return until `releaseAt`. */
	spaceRetired: SpaceVoice[];
	spaceReturn: GainNode;
	/** Every node, for disposal. */
	nodes: AudioNode[];
}

/** One SPACE engine instance: a convolver, or the FDN worklet behind its level match. */
export interface SpaceVoice {
	engine: SpaceEngine;
	seconds: number;
	input: ConvolverNode | AudioWorkletNode;
	/** Between spaceIn and `input` once a retune crossfades this voice; null on the direct path. */
	gate: GainNode | null;
	/** Every node of the voice, for disposal. */
	nodes: AudioNode[];
	/** Context time a retired voice's tail is below SPACE_DETACH_FLOOR_DB. */
	releaseAt: number;
}

type GraphContext = Pick<
	BaseAudioContext,
	| 'createGain' | 'createDelay' | 'createBiquadFilter' | 'createWaveShaper' | 'createChannelMerger' | 'createConvolver'
	| 'createBuffer' | 'sampleRate'
>;

function _gain(ctx: GraphContext, value: number): GainNode {
	const node = ctx.createGain();
	node.gain.value = value;
	return node;
}

function _biquad(ctx: GraphContext, type: BiquadFilterType, hz: number): BiquadFilterNode {
	const node = ctx.createBiquadFilter();
	node.type = type;
	node.frequency.value = hz;
	return node;
}

/** The SPACE impulse response (space-impulse.ts v2), built once per splice (never per render quantum). */
export function spaceImpulseBuffer(ctx: GraphContext, seconds = SPACE_RT60_SEC, level = 1): AudioBuffer {
	const [left, right] = spaceImpulse(ctx.sampleRate, seconds, SPACE_IMPULSE_SEED);
	if (level !== 1) for (const channel of [left, right]) for (let i = 0; i < channel.length; i++) channel[i] *= level;
	const buffer = ctx.createBuffer(2, left.length, ctx.sampleRate);
	buffer.copyToChannel(left, 0);
	buffer.copyToChannel(right, 1);
	return buffer;
}

/**
 * Build the SPACE / ECHO nodes, fed from `source` (the channel's color bus) and
 * returning into each of `destinations` (the channel's cue and fader). Built
 * closed: every send and effect input at 0, so splicing is silent.
 */
export function buildColorFxGraph(
	ctx: GraphContext,
	source: AudioNode,
	destinations: readonly AudioNode[],
	options: ColorFxGraphOptions = {}
): ColorFxGraph {
	const toneDark = _biquad(ctx, 'lowpass', 20000);
	const toneBright = _biquad(ctx, 'highpass', 20);
	const darkSend = _gain(ctx, 0);
	const brightSend = _gain(ctx, 0);
	const fxIn = _gain(ctx, 1);
	const echoIn = _gain(ctx, 0);
	const echo = buildEchoKernel(ctx, {
		mode: 'echo',
		maxDelaySec: COLOR_FX_ECHO_MAX_DELAY_SEC,
		feedback: options.echoFeedback ?? ECHO_FEEDBACK,
		loopHpHz: options.echoLoopHpHz ?? ECHO_LOOP_HP_HZ,
		loopLpHz: options.echoLoopLpHz ?? ECHO_LOOP_LP_HZ
	});
	if (options.echoTapeGlideSec !== undefined) echo.setTapeGlide(options.echoTapeGlideSec);
	const echoLoopHp = echo.loopHp;
	const echoLoopLp = echo.loopLp;
	const echoFeedback = echo.feedback;
	const echoReturn = _gain(ctx, options.echoWet ?? ECHO_WET_GAIN);
	const spaceIn = _gain(ctx, 0);
	const spaceReturn = _gain(ctx, spaceReturnGain(options));

	source.connect(toneDark);
	source.connect(toneBright);
	toneDark.connect(darkSend);
	toneBright.connect(brightSend);
	darkSend.connect(fxIn);
	brightSend.connect(fxIn);
	fxIn.connect(echoIn);
	echoIn.connect(echo.input);
	echo.output.connect(echoReturn);
	fxIn.connect(spaceIn);
	for (const destination of destinations) {
		echoReturn.connect(destination);
		spaceReturn.connect(destination);
	}
	return {
		toneDark, toneBright, darkSend, brightSend, fxIn, echoIn, echo, echoLoopHp, echoLoopLp, echoFeedback,
		echoReturn, spaceIn, space: null, spaceVoice: null, spaceRetired: [], spaceReturn,
		nodes: [
			toneDark, toneBright, darkSend, brightSend, fxIn, echoIn, echoReturn, spaceIn, spaceReturn,
			...echo.nodes
		]
	};
}

/** The SPACE return gain: the wet-return row's gain with the full-wet offset (#10078). */
export function spaceReturnGain(options: ColorFxGraphOptions): number {
	return (options.spaceWet ?? SPACE_WET_GAIN) * 10 ** ((options.spaceFullWetDb ?? 0) / 20);
}

/**
 * Build one SPACE voice feeding the return, not yet fed. The convolver impulse is
 * scaled by sqrt(SPACE_RT60_SEC / seconds), so every RT60 carries the 2.6 s wet
 * energy (factor 1, today's impulse, at 2.6 s); the FDN is unit-energy at any RT60.
 */
function _buildSpaceVoice(ctx: GraphContext, graph: ColorFxGraph, engine: SpaceEngine, seconds: number): SpaceVoice {
	if (engine === 'fdn') {
		const node = createSpaceFdnNode(ctx as unknown as BaseAudioContext, seconds);
		const level = _gain(ctx, SPACE_FDN_LEVEL_MATCH);
		node.connect(level);
		level.connect(graph.spaceReturn);
		return { engine, seconds, input: node, gate: null, nodes: [node, level], releaseAt: Infinity };
	}
	const convolver = ctx.createConvolver();
	convolver.normalize = false; // before the buffer: the impulse carries its own level (space-impulse.ts)
	convolver.buffer = spaceImpulseBuffer(ctx, seconds, Math.sqrt(SPACE_RT60_SEC / seconds));
	convolver.connect(graph.spaceReturn);
	return { engine, seconds, input: convolver, gate: null, nodes: [convolver], releaseAt: Infinity };
}

function _adoptSpaceVoice(graph: ColorFxGraph, voice: SpaceVoice): void {
	graph.space = voice.input;
	graph.spaceVoice = voice;
	graph.nodes.push(...voice.nodes);
}

function _disposeSpaceVoice(graph: ColorFxGraph, voice: SpaceVoice): void {
	graph.spaceIn.disconnect(voice.gate ?? voice.input);
	for (const node of voice.nodes) {
		node.disconnect();
		graph.nodes.splice(graph.nodes.indexOf(node), 1);
	}
}

/** Attach the SPACE voice (the convolver and its impulse, or the FDN) on first use.
 * Silent: its input gain is still closed when it joins the graph. */
export function attachSpace(
	ctx: GraphContext,
	graph: ColorFxGraph,
	options: ColorFxGraphOptions = {}
): ConvolverNode | AudioWorkletNode {
	if (graph.space !== null) return graph.space;
	const voice = _buildSpaceVoice(ctx, graph, options.spaceEngine ?? 'convolver', options.spaceSeconds ?? SPACE_RT60_SEC);
	graph.spaceIn.connect(voice.input);
	_adoptSpaceVoice(graph, voice);
	return voice.input;
}

/**
 * An RT60 change on an attached SPACE (#10078): a new voice of the same engine
 * fades in behind a gate over COLOR_FX_RAMP_SEC while the old one's gate fades
 * out, and the old voice keeps ringing into the return until its tail is below
 * SPACE_DETACH_FLOOR_DB. Returns whether a voice was swapped.
 */
export function retuneSpace(ctx: GraphContext, graph: ColorFxGraph, options: ColorFxGraphOptions, now: number): boolean {
	const current = graph.spaceVoice;
	const seconds = options.spaceSeconds ?? SPACE_RT60_SEC;
	if (current === null || current.seconds === seconds) return false;
	if (current.gate === null) {
		// Same task, same signal: the old voice moves behind a unity gate without a click.
		const gate = _gain(ctx, 1);
		graph.spaceIn.disconnect(current.input);
		graph.spaceIn.connect(gate);
		gate.connect(current.input);
		current.gate = gate;
		current.nodes.push(gate);
		graph.nodes.push(gate);
	}
	_ramp(current.gate.gain, 0, now, COLOR_FX_RAMP_SEC);
	current.releaseAt = now + current.seconds + _rampToDbSec(SPACE_DETACH_FLOOR_DB);
	graph.spaceRetired.push(current);
	const next = _buildSpaceVoice(ctx, graph, current.engine, seconds);
	const gate = _gain(ctx, 0);
	graph.spaceIn.connect(gate);
	gate.connect(next.input);
	next.gate = gate;
	next.nodes.push(gate);
	_ramp(gate.gain, 1, now, COLOR_FX_RAMP_SEC);
	_adoptSpaceVoice(graph, next);
	return true;
}

/** Disconnect the retired voices whose tails are gone by `now`; returns how many still ring. */
export function releaseRetiredSpace(graph: ColorFxGraph, now: number): number {
	for (const voice of graph.spaceRetired.filter((v) => v.releaseAt <= now)) {
		_disposeSpaceVoice(graph, voice);
		graph.spaceRetired.splice(graph.spaceRetired.indexOf(voice), 1);
	}
	return graph.spaceRetired.length;
}

/** Detach every SPACE voice now, attached and retired (the idle detach and the tail cut). */
export function detachSpace(graph: ColorFxGraph): void {
	for (const voice of graph.spaceRetired) _disposeSpaceVoice(graph, voice);
	graph.spaceRetired = [];
	if (graph.spaceVoice !== null) _disposeSpaceVoice(graph, graph.spaceVoice);
	graph.spaceVoice = null;
	graph.space = null;
}

function _ramp(param: AudioParam, value: number, now: number, tau: number): void {
	param.cancelScheduledValues(now);
	param.setTargetAtTime(value, now, tau);
}

/** The FILTER nodes the color knob also drives (the channel graph's own). */
export interface ColorFilterNodes {
	filterLp: BiquadFilterNode;
	filterHp: BiquadFilterNode;
	/** FXFILT-09: second sections at 24 dB/oct; absent or null at 12. */
	filterLp2?: BiquadFilterNode | null;
	filterHp2?: BiquadFilterNode | null;
	filterDry: GainNode;
	filterLpWet: GainNode;
	filterHpWet: GainNode;
}

/** How a knob move's FILTER corner glides: domain and time constant (s). */
export interface FilterGlide {
	domain: FilterGlideDomain;
	tauS: number;
}

/** The shipped FILTER glide (the variants' defaults). */
export const FILTER_GLIDE_SHIPPED: FilterGlide = { domain: FILTER_GLIDE_DOMAIN, tauS: FILTER_GLIDE_S };

/** Drive the FILTER nodes to their part of the targets: corners on `glide`, gains on the smoothing ramp. */
export function applyColorFilterTargets(
	nodes: ColorFilterNodes,
	targets: ColorFxTargets,
	now: number,
	sampleRate: number,
	glide: FilterGlide
): void {
	const f = targets.filter;
	for (const p of filterSideCorners(nodes.filterLp, nodes.filterLp2))
		glideCorner(p, f.lpHz, now, sampleRate, glide.domain, glide.tauS);
	for (const p of filterSideCorners(nodes.filterHp, nodes.filterHp2))
		glideCorner(p, f.hpHz, now, sampleRate, glide.domain, glide.tauS);
	_ramp(nodes.filterDry.gain, f.dryGain, now, COLOR_FX_RAMP_SEC);
	_ramp(nodes.filterLpWet.gain, f.lpWetGain, now, COLOR_FX_RAMP_SEC);
	_ramp(nodes.filterHpWet.gain, f.hpWetGain, now, COLOR_FX_RAMP_SEC);
}

/** Drive the SPACE / ECHO nodes to the targets; `echoSeconds` sets the line when known. */
export function applyColorFxTargets(
	graph: ColorFxGraph,
	targets: ColorFxTargets,
	echoSeconds: number | null,
	now: number
): void {
	_ramp(graph.toneDark.frequency, targets.darkHz, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.toneBright.frequency, targets.brightHz, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.darkSend.gain, targets.darkSend, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.brightSend.gain, targets.brightSend, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.echoIn.gain, targets.echoIn, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.spaceIn.gain, targets.spaceIn, now, COLOR_FX_RAMP_SEC);
	if (echoSeconds !== null) graph.echo.setTime(echoSeconds, now);
}

/** The voicing the color-knob variants pick: return gains and far send end points (#10063), the
 * ECHO loop feedback, loop tone, TAPE glide and default division (#10067), and the FILTER corner
 * glide (#10081). */
export interface ColorFxVoicing
	extends Required<
		Pick<
			ColorFxGraphOptions,
			| 'echoWet' | 'spaceWet' | 'darkHzFar' | 'brightHzFar' | 'echoFeedback' | 'echoLoopHpHz' | 'echoLoopLpHz' | 'echoTapeGlideSec'
			| 'filterGlideDomain' | 'filterGlideSec' | 'spaceSeconds' | 'spaceFullWetDb' | 'spaceEngine'
		>
	> {
	/** Beats a channel's ECHO starts on when none was picked; read on the next engage only. */
	echoDefaultBeats: 0.5 | 0.75;
}

/** Each variant id and the part of the voicing its value sets (an unknown value falls back to Reference). */
const VOICING_PATCHES: ReadonlyArray<readonly [string, (value: string) => Partial<ColorFxVoicing>]> = [
	[
		COLORFX_WET_RETURN_VARIANT.id,
		(value) => {
			const gain = COLORFX_WET_RETURN_GAIN[value] ?? ECHO_WET_GAIN;
			return { echoWet: gain, spaceWet: gain };
		}
	],
	[COLORFX_SEND_TONE_VARIANT.id, (value) => ({ ...(COLORFX_SEND_TONE_ENDS[value] ?? COLORFX_SEND_TONE_ENDS.reference) })],
	[ECHO_FEEDBACK_VARIANT.id, (value) => ({ echoFeedback: ECHO_FEEDBACK_VOICING[value] ?? ECHO_FEEDBACK })],
	[
		ECHO_LOOP_TONE_VARIANT.id,
		(value) => {
			const tone = ECHO_LOOP_TONE_HZ[value] ?? ECHO_LOOP_TONE_HZ.reference;
			return { echoLoopHpHz: tone.hpHz, echoLoopLpHz: tone.lpHz };
		}
	],
	[
		ECHO_TAPE_GLIDE_VARIANT.id,
		(value) => ({
			echoTapeGlideSec: Object.hasOwn(ECHO_TAPE_GLIDE_VOICING, value)
				? ECHO_TAPE_GLIDE_VOICING[value]
				: ECHO_TAPE_GLIDE_VOICING.reference
		})
	],
	[
		ECHO_DEFAULT_DIVISION_VARIANT.id,
		(value) => ({ echoDefaultBeats: ECHO_DEFAULT_DIVISION_BEATS[value] ?? ECHO_DEFAULT_DIVISION_BEATS.dotted })
	],
	[
		FILTER_GLIDE_DOMAIN_VARIANT.id,
		(value) => ({ filterGlideDomain: FILTER_GLIDE_DOMAIN_BY_VARIANT[value] ?? FILTER_GLIDE_DOMAIN })
	],
	[FILTER_GLIDE_TIME_VARIANT.id, (value) => ({ filterGlideSec: FILTER_GLIDE_SEC_BY_VARIANT[value] ?? FILTER_GLIDE_S })],
	[REVERB_RT60_MID_VARIANT.id, (value) => ({ spaceSeconds: REVERB_RT60_MID_SEC[value] ?? SPACE_RT60_SEC })],
	[REVERB_FULL_WET_VARIANT.id, (value) => ({ spaceFullWetDb: REVERB_FULL_WET_OFFSET_DB[value] ?? 0 })],
	[REVERB_ENGINE_VARIANT.id, (value) => ({ spaceEngine: value === 'fdn' ? 'fdn' : 'convolver' })]
];

/** The voicing the variant settings name, each read once (at first use, never per render quantum). */
export function colorFxVoicing(readVariant: (id: string) => string): ColorFxVoicing {
	return Object.assign({}, ...VOICING_PATCHES.map(([id, patch]) => patch(readVariant(id)))) as ColorFxVoicing;
}

/** Call `onVoicing` with the changed part of the voicing on each variant change; returns the unsubscribe. */
export function bindColorFxVoicing(onVoicing: (patch: Partial<ColorFxVoicing>) => void): () => void {
	const offs = VOICING_PATCHES.map(([id, patch]) => onVariantChange(id, (_id, _from, to) => onVoicing(patch(to))));
	return () => {
		for (const off of offs) off();
	};
}

/** Apply the ECHO part of a voicing change to a spliced graph: feedback through setFeedback and the
 * loop tone on the kernel's 10 ms ramp; a tape glide change touches no node value. */
export function applyColorFxEchoVoicing(graph: ColorFxGraph, patch: Partial<ColorFxVoicing>, now: number): void {
	if (patch.echoFeedback !== undefined) graph.echo.setFeedback(patch.echoFeedback, now);
	if (patch.echoLoopHpHz !== undefined && patch.echoLoopLpHz !== undefined) {
		graph.echo.setLoopTone(patch.echoLoopHpHz, patch.echoLoopLpHz, now);
	}
	if (patch.echoTapeGlideSec !== undefined) graph.echo.setTapeGlide(patch.echoTapeGlideSec);
}

/** Whether a variant is heard on this graph now: the tape glide only while the echo runs in TAPE. */
export function colorFxVariantActive(graph: ColorFxGraph | null, id: string): boolean {
	if (id !== ECHO_TAPE_GLIDE_VARIANT.id) return true;
	return graph !== null && graph.echo.tapeGlideActive();
}

/** Ramp the ECHO and SPACE returns to a voicing's gains over COLOR_FX_RAMP_SEC; no node is rebuilt. */
export function applyColorFxWetReturn(graph: ColorFxGraph, options: ColorFxGraphOptions, now: number): void {
	_ramp(graph.echoReturn.gain, options.echoWet ?? ECHO_WET_GAIN, now, COLOR_FX_RAMP_SEC);
	_ramp(graph.spaceReturn.gain, spaceReturnGain(options), now, COLOR_FX_RAMP_SEC);
}

/** The channel nodes the color knob drives: the FILTER nodes plus the color
 * bus and the two destinations the SPACE / ECHO returns feed. */
export interface ColorChannelNodes extends ColorFilterNodes {
	/** The pre-color EQ stage, CRUSH's tap. */
	high: AudioNode;
	colorBus: GainNode;
	/** FXTRANS-01: the dry path's gate, after the send taps (1.0 idle). */
	dryGate: GainNode;
	cue: GainNode;
	fader: GainNode;
	/** STEMPERF-11663: stem FX sends -> stemFxSend -> fxIn (connected at splice). */
	stemFxSend?: GainNode;
}

/** One channel's color FX runtime: its nodes and, once spliced, its graph. */
export interface ColorChannelRuntime {
	nodes: ColorChannelNodes;
	graph: ColorFxGraph | null;
	/** CRUSH nodes, spliced once its worklet has loaded on this context (spliceCrush). */
	crush: CrushGraph | null;
	/** Context time the SPACE send last closed (input or both sends at 0), or null while open. */
	spaceQuietSince: number | null;
}

/**
 * Seconds a SPACE send must stay closed before an engine switch (#10078): until
 * the tail is below -60 dB (its RT60 plus the send ramp falling 60 dB), capped
 * at 1.5 x RT60.
 */
export function spaceEngineSwitchWaitSec(seconds: number): number {
	return Math.min(seconds + _rampToDbSec(-60), 1.5 * seconds);
}

/** Swap an attached SPACE voice whose engine is not `engine` once the send has been
 * closed for `spaceEngineSwitchWaitSec`: detached now, the next real turn attaches
 * `engine`. Returns whether it detached. */
export function switchIdleSpaceEngine(rt: ColorChannelRuntime, engine: SpaceEngine, now: number): boolean {
	const voice = rt.graph?.spaceVoice ?? null;
	if (rt.graph === null || voice === null || voice.engine === engine || rt.spaceQuietSince === null) return false;
	if (now - rt.spaceQuietSince < spaceEngineSwitchWaitSec(voice.seconds)) return false;
	detachSpace(rt.graph);
	return true;
}

/**
 * Seconds from a SPACE send closing to a safe detach: the impulse length (the
 * convolver's output is exactly the tail of what went in), plus the send ramp
 * falling below SPACE_DETACH_FLOOR_DB, plus SPACE_DETACH_HOLD_SEC.
 */
export function spaceDetachDelaySec(options: ColorFxGraphOptions = {}): number {
	if (options.spaceIdleDetachSec !== undefined) return options.spaceIdleDetachSec;
	return (options.spaceSeconds ?? SPACE_RT60_SEC) + _rampToDbSec(SPACE_DETACH_FLOOR_DB) + SPACE_DETACH_HOLD_SEC;
}

/**
 * Detach this channel's SPACE voice when its send has been closed for
 * `spaceDetachDelaySec` and no retired voice still rings. Returns whether it
 * detached. Called by the live module's timer and by the render harness at its
 * checkpoints.
 */
export function detachIdleSpace(rt: ColorChannelRuntime, now: number, options: ColorFxGraphOptions = {}): boolean {
	const graph = rt.graph;
	if (graph === null || graph.space === null || rt.spaceQuietSince === null) return false;
	if (releaseRetiredSpace(graph, now) > 0) return false;
	if (now - rt.spaceQuietSince < spaceDetachDelaySec(options)) return false;
	detachSpace(graph);
	return true;
}

/** Splice this channel's CRUSH nodes (once; the worklet module must already be
 * loaded on the channel's context). Silent: built with its wet gain at 0. */
export function spliceCrush(
	rt: ColorChannelRuntime,
	voicing?: CrushVoicing,
	onProcessorError?: (graph: CrushGraph) => void
): CrushGraph {
	if (rt.crush !== null) return rt.crush;
	rt.crush = buildCrushGraph(rt.nodes.colorBus.context, rt.nodes.high, rt.nodes.colorBus, voicing, onProcessorError);
	return rt.crush;
}

/**
 * Drive one channel to `settings` at knob `value`, the echo timed to
 * `tempoBpm`: the FILTER nodes always, the SPACE / ECHO graph once the channel
 * selects SPACE or ECHO (spliced then, on the channel's own context), and the
 * CRUSH nodes whenever they are spliced, at PARAMETER `crushParameter`. The
 * live module and the render test both call this, so the render measures
 * shipped code.
 */
export function driveColorChannel(
	rt: ColorChannelRuntime,
	settings: ColorFxSettings,
	tempoBpm: number | null,
	value: number,
	crushParameter: number,
	options: ColorFxGraphOptions = {}
): void {
	const echoSeconds = echoDelaySeconds(settings.echo_beats, tempoBpm);
	const targets = colorFxTargets(settings.effect, value, echoSeconds !== null, options);
	const ctx = rt.nodes.colorBus.context;
	const now = ctx.currentTime;
	applyColorFilterTargets(rt.nodes, targets, now, ctx.sampleRate, {
		domain: options.filterGlideDomain ?? FILTER_GLIDE_DOMAIN,
		tauS: options.filterGlideSec ?? FILTER_GLIDE_S
	});
	if ((settings.effect === 'space' || settings.effect === 'echo') && rt.graph === null) {
		const graph = buildColorFxGraph(ctx, rt.nodes.colorBus, [rt.nodes.cue, rt.nodes.fader], options);
		rt.graph = graph;
		rt.nodes.stemFxSend?.connect(graph.fxIn);
	}
	const spaceOpen = targets.spaceIn > 0 && (targets.darkSend > 0 || targets.brightSend > 0);
	if (spaceOpen) rt.spaceQuietSince = null;
	else if (rt.spaceQuietSince === null) rt.spaceQuietSince = now;
	// Attached on a real turn only (never at the detent), so a detached SPACE
	// stays detached until the DJ actually turns the knob.
	if (spaceOpen && rt.graph !== null) attachSpace(ctx, rt.graph, options);
	// An already-spliced graph is driven even in FILTER, so leaving SPACE/ECHO
	// closes their inputs on the ramp and lets the tails ring out.
	if (rt.graph !== null) applyColorFxTargets(rt.graph, targets, echoSeconds, now);
	// After the FILTER drive: on CRUSH this replaces the dry ramp just scheduled
	// with the linear crossfade, so dry and wet stay complementary. A failed
	// processor is driven closed, so the FILTER-bypass dry ramp stands.
	if (rt.crush !== null) {
		const onCrush = settings.effect === 'crush' && rt.crush.failure === null;
		const crush = onCrush ? crushTargets(value, crushParameter) : CRUSH_CLOSED;
		applyCrushTargets(rt.crush, rt.nodes.filterDry.gain, crush, onCrush, now, COLOR_FX_RAMP_SEC);
	}
}

// ----- FXTRANS-01 echo out --------------------------------------------------

/** The schedule `planEchoOut` (echo-out.ts) produces, as the graph needs it. */
/** Frames Chromium adds to a DelayNode inside a feedback cycle (one render quantum). */
export const ECHO_LOOP_QUANTUM_FRAMES = 128;

export interface EchoOutGraphPlan {
	sendStartCtxSec: number;
	exitCtxSec: number;
	sendPeak: number;
	closeSec: number;
	/** The repeat spacing the tail must hold (seconds). */
	echoSeconds: number;
	guard: { fadeStartCtxSec: number; fadeEndCtxSec: number } | null;
}

/**
 * Schedule an echo out on an ECHO-driven channel at the detent: the dark send
 * ramps 0 -> peak over the window ending at the exit downbeat E, then at E the
 * dry gate and the echo input close linearly over `closeSec`, so only the loop
 * keeps ringing into cue / fader. With a guard, the return and the feedback
 * fade to 0 so the tail is gone by the deadline at any tempo.
 */
/** Destinations the echo return feeds (cue and fader); tail duck inserts before them. */
export function echoReturnDestinations(nodes: ColorChannelNodes): AudioNode[] {
	return [nodes.cue, nodes.fader];
}

export function scheduleEchoOutGraph(nodes: { dryGate: GainNode }, graph: ColorFxGraph, plan: EchoOutGraphPlan): void {
	const E = plan.exitCtxSec;
	const send = graph.darkSend.gain;
	// The kernel's feedback cycle adds one render quantum per pass, so the line
	// is shortened by that quantum to hold the repeats at `echoSeconds` apart.
	graph.echo.setTime(plan.echoSeconds - ECHO_LOOP_QUANTUM_FRAMES / graph.darkSend.context.sampleRate, plan.sendStartCtxSec);
	send.cancelScheduledValues(plan.sendStartCtxSec);
	send.setValueAtTime(0, plan.sendStartCtxSec);
	send.linearRampToValueAtTime(plan.sendPeak, E);
	for (const param of [nodes.dryGate.gain, graph.echoIn.gain]) {
		param.cancelScheduledValues(E);
		param.setValueAtTime(1, E);
		param.linearRampToValueAtTime(0, E + plan.closeSec);
	}
	if (plan.guard !== null) {
		for (const param of [graph.echoReturn.gain, graph.echo.feedback.gain]) {
			param.setValueAtTime(param.value, plan.guard.fadeStartCtxSec);
			param.linearRampToValueAtTime(0, plan.guard.fadeEndCtxSec);
		}
	}
}

/**
 * Undo an echo out at `atCtxSec`: the dry gate back to 1 (a step while the
 * deck is paused and the loop is silent, a `rampSec` linear reopen when the
 * deck plays again early), the echo return and feedback back to their voicing.
 */
export function restoreEchoOutGraph(
	nodes: { dryGate: GainNode },
	graph: ColorFxGraph,
	atCtxSec: number,
	options: ColorFxGraphOptions & { rampSec?: number } = {}
): void {
	const dry = nodes.dryGate.gain;
	dry.cancelScheduledValues(atCtxSec);
	if (options.rampSec !== undefined) {
		dry.setValueAtTime(0, atCtxSec);
		dry.linearRampToValueAtTime(1, atCtxSec + options.rampSec);
	} else {
		dry.setValueAtTime(1, atCtxSec);
	}
	const voicing: [AudioParam, number][] = [
		[graph.echoReturn.gain, options.echoWet ?? ECHO_WET_GAIN],
		[graph.echo.feedback.gain, options.echoFeedback ?? ECHO_FEEDBACK]
	];
	for (const [param, value] of voicing) {
		param.cancelScheduledValues(atCtxSec);
		param.setValueAtTime(value, atCtxSec);
	}
}
