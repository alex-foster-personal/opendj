/**
 * Color FX (COLORFX-01..05), live state: which effect each channel's color knob
 * plays, the echo division, the tempo the echo is timed to, and the splice of
 * the SPACE / ECHO nodes into a channel the first time it needs them.
 *
 * The knob itself is still the `filter` command (`AudioEngine.setFilter`), which
 * calls `applyColorKnob` here; the `color_fx` command changes the effect or the
 * echo division (and may carry a knob `value`), reaching
 * `applyColorFxSettings` through the typed dispatcher, so the channel strip's
 * selector, HTTP (`POST /api/v1/commands`) and `opendj color_fx` drive one path.
 *
 * Selection is per channel and sticky across track loads. FILTER (the default)
 * never builds the SPACE / ECHO nodes, so a channel that never leaves FILTER
 * renders exactly as before plus one unity gain (the color bus).
 *
 * CRUSH (SNDCOL-10655) loads its AudioWorklet module once per AudioContext, the
 * first time a channel selects it. Until the module is ready (or if it fails)
 * the channel plays dry, FILTER-bypassed, and the view's `inert_reason` says why.
 *
 * SPACE variants (#10078): an RT60 change retunes an attached SPACE at once (a
 * voice crossfade, the old tail rings out), a full-wet change ramps its return,
 * and an engine change waits for the tail (`engine_switch_pending`). The FDN
 * engine loads its worklet once per context; with no worklet the pick is
 * refused (`space_engine_refusal`) and the row goes back to the convolver.
 */
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { deckEffectiveBpm } from '$lib/player/state.svelte';
import {
	COLOR_FX_CENTER,
	COLOR_FX_LABELS,
	COLOR_FX_MAX_BPM,
	COLOR_FX_MIN_BPM,
	DEFAULT_COLOR_FX_SETTINGS,
	colorFxTargets,
	echoDelaySeconds,
	type ColorFxCommand,
	type ColorFxEchoBeats,
	type ColorFxEffect,
	type ColorFxSettings
} from './color-fx';
import {
	CRUSH_PARAMETER_NOMINAL,
	crushLoadState,
	loadCrushWorklet,
	type CrushGraph
} from './color-fx-crush';
import { pushToast } from '$lib/stores.svelte';
import crushProcessorUrl from './color-fx-crush-processor.js?url';
import fdnProcessorUrl from './reverb-fdn-processor.js?url';
import { REVERB_ENGINE_VARIANT, type SpaceEngine } from './reverb-variants';
import { loadReverbFdnWorklet, reverbFdnRefusal } from './space-fdn';
import {
	applyColorFxEchoVoicing,
	applyColorFxWetReturn,
	bindColorFxVoicing,
	colorFxVoicing,
	detachIdleSpace,
	detachSpace,
	driveColorChannel,
	releaseRetiredSpace,
	retuneSpace,
	spaceEngineSwitchWaitSec,
	spaceReturnGain,
	spliceCrush,
	spaceDetachDelaySec,
	switchIdleSpaceEngine,
	type ColorChannelNodes,
	type ColorChannelRuntime,
	type ColorFxGraph,
	type ColorFxVoicing
} from './color-fx-graph';
import { readVariant, setVariant } from './prefs.svelte';
import { afterAudioClock, applyReverbTailEvent, type ReverbTailHost } from './reverb-tail-policy';

/** How often a channel on ECHO re-reads its deck tempo. Polled, not reactive:
 * the effective BPM is derived from the playhead (see beat-fx.svelte.ts). */
const TEMPO_POLL_MS = 250;
const TEMPO_EPSILON_BPM = 0.05;

export const ECHO_NO_TEMPO_REASON =
	'echo is timed in beats and this deck has no tempo: load a track with a BPM or beatgrid';

export const CRUSH_LOADING_REASON = 'crush is loading its audio worklet; the channel plays dry until it is ready';
export const CRUSH_UNAVAILABLE = 'CRUSH_UNAVAILABLE';

/** CRUSH's PARAMETER, fixed at the calibrated curve until #9796 brings the channel's `param`. */
const CRUSH_PARAMETER = CRUSH_PARAMETER_NOMINAL;

export interface ColorFxDeckView extends ColorFxSettings {
	/** Whether this channel's SPACE / ECHO nodes are in the current graph. */
	spliced: boolean;
	/** Whether the SPACE convolver is attached (it detaches when idle, COLORFX-08). */
	space_attached: boolean;
	/** The SPACE engine attached, or the one the next attach builds (#10078). */
	space_engine: SpaceEngine;
	/** Whether a picked SPACE engine waits for the attached tail to ring out (#10078). */
	engine_switch_pending: boolean;
	/** Why the FDN engine pick was refused, or null (#10078). */
	space_engine_refusal: string | null;
	/** The tempo the echo is timed to, or null with no tempo. */
	tempo_bpm: number | null;
	/** The echo line in ms, or null when the echo has no tempo. */
	echo_ms: number | null;
	/** Why the selected effect does nothing right now, or null. */
	inert_reason: string | null;
}

export const colorFx = $state<Record<DeckId, ColorFxSettings & { tempo_bpm: number | null }>>(
	Object.fromEntries(DECK_IDS.map((deck) => [deck, { ...DEFAULT_COLOR_FX_SETTINGS, tempo_bpm: null }])) as Record<
		DeckId,
		ColorFxSettings & { tempo_bpm: number | null }
	>
);

/** Per channel: the nodes last driven, the knob value, the spliced graph and its idle clock. */
interface ChannelRuntime extends ColorChannelRuntime {
	value: number;
	/** Whether a splice is already waiting on this context's CRUSH load. */
	crushPending: boolean;
	/** Whether a re-drive is already waiting on this context's FDN load. */
	fdnPending: boolean;
}
const _runtime = new Map<DeckId, ChannelRuntime>();
/** FXTRANS-01: decks an echo out owns, with the settings and knob to restore after the tail. */
interface EchoOutHold extends ColorFxSettings {
	value: number;
}
const _held = new Map<DeckId, EchoOutHold>();
let _tempoTimer: ReturnType<typeof setInterval> | null = null;

function _deckTempo(deck: DeckId): number | null {
	const bpm = deckEffectiveBpm(deck);
	return bpm !== null && bpm >= COLOR_FX_MIN_BPM && bpm <= COLOR_FX_MAX_BPM ? bpm : null;
}

const _detachTimers = new Map<DeckId, ReturnType<typeof setTimeout>>();

/** On CRUSH: load the worklet (once per context) and splice when it is ready. */
function _ensureCrush(deck: DeckId, rt: ChannelRuntime): void {
	// A failed node is never rebuilt on the same context.
	if (colorFx[deck].effect !== 'crush' || rt.crush !== null) return;
	const load = loadCrushWorklet(rt.nodes.colorBus.context, crushProcessorUrl);
	if (load.state === 'ready') spliceCrush(rt, undefined, (graph) => _crushProcessorFailed(deck, rt, graph));
	else if (load.state === 'loading' && !rt.crushPending) {
		rt.crushPending = true;
		void load.promise.then(() => {
			rt.crushPending = false;
			if (_runtime.get(deck) === rt && load.state === 'ready') _drive(deck, rt);
		});
	}
}

function _crushFailureReason(message: string): string {
	return `${CRUSH_UNAVAILABLE}: the crush audio worklet stopped with a processor error: ${message}`;
}

/** Terminal processorerror: log, toast, and re-drive so the channel plays dry at once. */
function _crushProcessorFailed(deck: DeckId, rt: ChannelRuntime, graph: CrushGraph): void {
	const reason = _crushFailureReason(graph.failure ?? '');
	console.error(`[color-fx] ${reason}`);
	pushToast(`Deck ${deck}: ${reason}`, 'error');
	if (_runtime.get(deck) === rt) _drive(deck, rt);
}

/** Decks whose echo division was picked (a command or a restore): the default-division voicing
 * (#10067) no longer applies to them. */
const _beatsPicked = new Set<DeckId>();

/** The color-knob variant voicing (#10063, #10067), read once on first use and then only on a change. */
let _voicing: ColorFxVoicing | null = null;

function _options(): ColorFxVoicing {
	return (_voicing ??= colorFxVoicing(readVariant));
}

/** The FDN refusal shown in the view until the next FDN pick (#10078). */
let _spaceEngineRefusal: string | null = null;

/** The engine an attach on this channel builds: the picked one, or the convolver
 * while the FDN worklet is not ready on its context. */
function _attachEngine(rt: ChannelRuntime): SpaceEngine {
	if (_options().spaceEngine !== 'fdn') return 'convolver';
	return loadReverbFdnWorklet(rt.nodes.colorBus.context, fdnProcessorUrl).state === 'ready' ? 'fdn' : 'convolver';
}

/** On an FDN pick: load the worklet (once per context), re-drive when ready, refuse on failure. */
function _ensureSpaceEngine(deck: DeckId, rt: ChannelRuntime): void {
	if (_options().spaceEngine !== 'fdn') return;
	const load = loadReverbFdnWorklet(rt.nodes.colorBus.context, fdnProcessorUrl);
	if (load.state === 'failed') _refuseFdn(load.error ?? '');
	else if (load.state === 'loading' && !rt.fdnPending) {
		rt.fdnPending = true;
		void load.promise.then(() => {
			rt.fdnPending = false;
			if (_runtime.get(deck) !== rt) return;
			if (load.state === 'failed') _refuseFdn(load.error ?? '');
			else _scheduleSpaceDetach(deck, rt);
		});
	}
}

/** Refuse the FDN visibly and put the row back on the convolver (after the current dispatch). */
function _refuseFdn(error: string): void {
	if (_options().spaceEngine !== 'fdn') return;
	const reason = reverbFdnRefusal(error);
	_spaceEngineRefusal = reason;
	_voicing = { ..._options(), spaceEngine: 'convolver' };
	console.error(`[color-fx] ${reason}`);
	pushToast(reason, 'error');
	queueMicrotask(() => setVariant(REVERB_ENGINE_VARIANT.id, 'convolver'));
}

// A voicing change ramps the spliced graphs in place: the returns over
// COLOR_FX_RAMP_SEC, the send end points through the normal drive. An RT60
// change swaps an attached SPACE voice; an engine change waits for the tail.
bindColorFxVoicing((patch) => {
	_voicing = { ..._options(), ...patch };
	if (patch.spaceEngine === 'fdn') _spaceEngineRefusal = null;
	for (const [deck, rt] of _runtime) {
		if (patch.spaceEngine !== undefined) {
			_ensureSpaceEngine(deck, rt);
			_scheduleSpaceDetach(deck, rt);
		}
		if (rt.graph === null) continue;
		const ctx = rt.nodes.colorBus.context;
		const now = ctx.currentTime;
		if (patch.echoWet !== undefined || patch.spaceFullWetDb !== undefined) applyColorFxWetReturn(rt.graph, _voicing, now);
		if (patch.spaceSeconds !== undefined && retuneSpace(ctx, rt.graph, _voicing, now)) _scheduleSpaceDetach(deck, rt);
		applyColorFxEchoVoicing(rt.graph, patch, now);
		if (patch.darkHzFar !== undefined) _drive(deck, rt);
	}
});

function _drive(deck: DeckId, rt: ChannelRuntime): void {
	const settings = colorFx[deck];
	_ensureCrush(deck, rt);
	_ensureSpaceEngine(deck, rt);
	driveColorChannel(rt, settings, settings.tempo_bpm, rt.value, CRUSH_PARAMETER, {
		..._options(),
		spaceEngine: _attachEngine(rt)
	});
	_scheduleSpaceDetach(deck, rt);
}

/** How often the cut re-checks the audio clock before it detaches (a one-shot wait, not a watch). */
const TAIL_CUT_RECHECK_MS = 20;

/** SPACE as a reverb tail host: its return, and the same unhook the idle detach uses. */
function _spaceTailHost(rt: ChannelRuntime): ReverbTailHost {
	const graph = rt.graph as ColorFxGraph;
	return {
		returnGain: graph.spaceReturn.gain,
		restoreGain: spaceReturnGain(_options()),
		attached: () => graph.space !== null,
		detach: () => detachSpace(graph)
	};
}

/**
 * FXVERB-05: a track load or eject on `deck` runs the tail policy on its SPACE.
 * Called from the load and unload command hook (performance-ipc `_execute`) and
 * the deck-move port, the two places a deck's track changes; no polling.
 */
export function reverbTailOnDeckEvent(deck: DeckId, event: 'track_load' | 'eject'): void {
	const rt = _runtime.get(deck);
	if (rt === undefined || (rt.graph?.space ?? null) === null) return;
	const ctx = rt.nodes.colorBus.context;
	applyReverbTailEvent(event, _spaceTailHost(rt), ctx.currentTime, (sec, done) =>
		afterAudioClock(ctx, sec, TAIL_CUT_RECHECK_MS, (now) => {
			done(now);
			// A send still open re-attaches a fresh, empty convolver for the new track.
			if (_runtime.get(deck) === rt) _drive(deck, rt);
		})
	);
}

/** Context time this channel's SPACE next needs the timer: a retired tail gone,
 * an engine switch due, or the idle detach; null when nothing is due. */
function _spaceDueAt(rt: ChannelRuntime): number | null {
	const graph = rt.graph;
	if (graph === null || graph.spaceVoice === null) return null;
	const due = graph.spaceRetired.map((voice) => voice.releaseAt);
	if (rt.spaceQuietSince !== null) {
		due.push(rt.spaceQuietSince + spaceDetachDelaySec(_options()));
		if (graph.spaceVoice.engine !== _attachEngine(rt))
			due.push(rt.spaceQuietSince + spaceEngineSwitchWaitSec(graph.spaceVoice.seconds));
	}
	return due.length === 0 ? null : Math.min(...due);
}

/** Release gone tails, then switch the engine or detach SPACE when its wait is over. */
function _spaceHousekeeping(rt: ChannelRuntime, now: number): void {
	if (rt.graph === null) return;
	releaseRetiredSpace(rt.graph, now);
	if (!switchIdleSpaceEngine(rt, _attachEngine(rt), now)) detachIdleSpace(rt, now, _options());
}

/** One timer per channel, armed while SPACE has something due. It re-checks
 * against the audio clock, so a suspended context never detaches early. */
function _scheduleSpaceDetach(deck: DeckId, rt: ChannelRuntime): void {
	const pending = _detachTimers.get(deck);
	if (pending !== undefined) clearTimeout(pending);
	_detachTimers.delete(deck);
	const dueAt = _spaceDueAt(rt);
	if (dueAt === null) return;
	const ctx = rt.nodes.colorBus.context;
	const waitSec = Math.max(0, dueAt - ctx.currentTime);
	const timer = setTimeout(() => {
		_detachTimers.delete(deck);
		if (_runtime.get(deck) !== rt) return;
		_spaceHousekeeping(rt, ctx.currentTime);
		_scheduleSpaceDetach(deck, rt);
	}, waitSec * 1000 + 50);
	_detachTimers.set(deck, timer);
}

/** WAVE-EQ-16447: CRUSH's wet high-pass while CRUSH plays on `deck` (spliced, healthy), else null. */
export function colorChannelCrushHighpass(deck: DeckId): BiquadFilterNode | null {
	const crush = _runtime.get(deck)?.crush ?? null;
	const plays = colorFx[deck].effect === 'crush' && crush !== null && crush.failure === null;
	return plays ? crush.highpass : null;
}

/**
 * COLORFX-09: in Rust engine mode the engine has only the FILTER, so a knob on
 * a SPACE or ECHO channel must be refused visibly, never sent there as a
 * filter move. Returns the refusal, or null when the knob may go to the engine.
 */
export function colorFxRustRefusal(deck: DeckId): string | null {
	const effect = colorFx[deck].effect;
	if (effect === 'filter') return null;
	return `RUST_ENGINE_UNAVAILABLE: deck ${deck}'s color knob is on ${COLOR_FX_LABELS[effect]}, which plays in Web Audio only, so the Rust engine would filter instead; the selection returns to FILTER when the page reloads - see PARITY-TODO`;
}

/**
 * The color knob moved (the `filter` command). Drives the FILTER nodes, or the
 * SPACE / ECHO sends, per this channel's selected effect.
 */
export type { ColorChannelNodes } from './color-fx-graph';

export function applyColorKnob(deck: DeckId, nodes: ColorChannelNodes, value: number): void {
	const current = _runtime.get(deck);
	const rt: ChannelRuntime =
		current !== undefined && current.nodes === nodes
			? current
			: { nodes, value, graph: null, crush: null, crushPending: false, fdnPending: false, spaceQuietSince: null };
	_runtime.set(deck, rt);
	const hold = _held.get(deck);
	// An echo out owns the channel: a knob turn now is what the restore plays.
	if (hold !== undefined && rt === current) {
		hold.value = value;
		return;
	}
	rt.value = value;
	if (colorFx[deck].effect === 'echo') colorFx[deck].tempo_bpm = _deckTempo(deck) ?? colorFx[deck].tempo_bpm;
	_drive(deck, rt);
	_syncTempoPoll();
}

/**
 * A channel graph was (re)built: a new context, so the old SPACE / ECHO nodes
 * went with the old one. Re-splice at once when the channel is not on FILTER.
 */
export function colorFxChannelBuilt(deck: DeckId, nodes: ColorChannelNodes, value: number): void {
	_runtime.delete(deck);
	const hold = _held.get(deck);
	if (hold !== undefined) {
		// The held graph went with the old context: the echo out is over.
		_held.delete(deck);
		Object.assign(colorFx[deck], { effect: hold.effect, echo_beats: hold.echo_beats });
		value = hold.value;
	}
	// Always registered, so an echo out can take over a channel that never left FILTER.
	_runtime.set(deck, { nodes, value, graph: null, crush: null, crushPending: false, fdnPending: false, spaceQuietSince: null });
	if (colorFx[deck].effect !== 'filter') applyColorKnob(deck, nodes, value);
}

/**
 * FXTRANS-01: an echo out takes the channel over (rekordbox "Apply RELEASE FX
 * on CFX"): ECHO at `division`, knob at the detent, spliced now. Every other
 * driver leaves the channel alone until `releaseColorChannel`, so nothing
 * cancels the scheduled send ramp and close. The mixer's filter value is never
 * written. Returns the runtime with its graph.
 */
export function holdColorChannelForEchoOut(deck: DeckId, division: ColorFxEchoBeats): ColorChannelRuntime {
	const rt = _runtime.get(deck);
	if (rt === undefined) throw new Error(`deck ${deck} has no channel graph to echo out on`);
	if (_held.has(deck)) throw new Error(`deck ${deck} is already held by an echo out`);
	const settings = colorFx[deck];
	_held.set(deck, { effect: settings.effect, echo_beats: settings.echo_beats, value: rt.value });
	settings.effect = 'echo';
	settings.echo_beats = division;
	settings.tempo_bpm = _deckTempo(deck);
	rt.value = COLOR_FX_CENTER;
	_drive(deck, rt);
	if (rt.graph === null) throw new Error(`deck ${deck} color graph did not splice for echo out`);
	return rt;
}

/** Whether an echo out holds this deck's channel. */
export function colorChannelHeld(deck: DeckId): boolean {
	return _held.has(deck);
}

/** End an echo out's hold: the pre-command effect, division and knob (or a knob turned meanwhile) drive again. */
export function releaseColorChannel(deck: DeckId): void {
	const hold = _held.get(deck);
	if (hold === undefined) return;
	_held.delete(deck);
	const settings = colorFx[deck];
	settings.effect = hold.effect;
	settings.echo_beats = hold.echo_beats;
	settings.tempo_bpm = settings.effect === 'echo' ? _deckTempo(deck) : null;
	const rt = _runtime.get(deck);
	if (rt !== undefined) {
		rt.value = hold.value;
		_drive(deck, rt);
	}
	_syncTempoPoll();
}

/** The FILTER part of the targets for a channel being built, so a rebuilt
 * channel on SPACE / ECHO starts bypassed rather than as FILTER at its value. */
export function colorFilterParamsForBuild(deck: DeckId, value: number): ReturnType<typeof colorFxTargets>['filter'] {
	return colorFxTargets(colorFx[deck].effect, value, false).filter;
}

/** A `color_fx` command after `planColorFxSwitch`: a concrete effect, and the
 * knob position the switch rule chose (COLORFX-8341). */
export interface ColorFxSettingsUpdate {
	deck: DeckId;
	effect?: ColorFxEffect;
	echo_beats?: ColorFxCommand['echo_beats'];
	value?: number;
}

/**
 * Execute a resolved `color_fx` command's settings half (effect, echo
 * division). The knob half (`value`) is the dispatcher's `setFilter`, which
 * then drives the channel with these settings; `value` is applied here too, so
 * a switch drives the new effect at the chosen position in the same ramp
 * rather than briefly at the depth the old effect was left at.
 */
export function applyColorFxSettings(update: ColorFxSettingsUpdate): ColorFxDeckView {
	const hold = _held.get(update.deck);
	if (hold !== undefined) {
		// Held by an echo out: the change is what the restore plays.
		if (update.effect !== undefined) hold.effect = update.effect;
		if (update.echo_beats !== undefined) hold.echo_beats = update.echo_beats;
		if (update.value !== undefined) hold.value = update.value;
		return colorFxView()[update.deck];
	}
	const settings = colorFx[update.deck];
	const engagingEcho = update.effect === 'echo' && settings.effect !== 'echo';
	if (update.effect !== undefined) settings.effect = update.effect;
	if (update.echo_beats !== undefined) {
		settings.echo_beats = update.echo_beats;
		_beatsPicked.add(update.deck);
	} else if (engagingEcho && !_beatsPicked.has(update.deck)) {
		// The default-division voicing applies on an engage only, never to a ringing ECHO.
		settings.echo_beats = _options().echoDefaultBeats;
	}
	settings.tempo_bpm = settings.effect === 'echo' ? _deckTempo(update.deck) : null;
	const rt = _runtime.get(update.deck);
	if (rt !== undefined) {
		if (update.value !== undefined) rt.value = update.value;
		_drive(update.deck, rt);
	}
	_syncTempoPoll();
	return colorFxView()[update.deck];
}

/** Acknowledged settings and knob depth, without copying graph nodes. */
export interface ColorFxSnapshot {
	settings: ColorFxSettings & { tempo_bpm: number | null };
	value: number;
}

export function snapshotColorFx(deck: DeckId, acknowledgedValue: number): ColorFxSnapshot {
	return { settings: { ...colorFx[deck] }, value: _runtime.get(deck)?.value ?? acknowledgedValue };
}

/** Restore the affected channel and its timer ownership after a failed command. */
export function restoreColorFx(deck: DeckId, snapshot: ColorFxSnapshot): void {
	Object.assign(colorFx[deck], snapshot.settings);
	_beatsPicked.add(deck);
	const rt = _runtime.get(deck);
	try {
		if (rt !== undefined) {
			rt.value = snapshot.value;
			_drive(deck, rt);
		}
	} finally {
		_syncTempoPoll();
	}
}

function _crushInertReason(deck: DeckId): string | null {
	const rt = _runtime.get(deck);
	if (rt === undefined) return null;
	if (rt.crush !== null) return rt.crush.failure === null ? null : _crushFailureReason(rt.crush.failure);
	const load = crushLoadState(rt.nodes.colorBus.context);
	if (load === null) return null;
	if (load.state === 'failed') return `${CRUSH_UNAVAILABLE}: the crush audio worklet failed to load: ${load.error}`;
	return CRUSH_LOADING_REASON;
}

function _deckView(deck: DeckId): ColorFxDeckView {
	const settings = colorFx[deck];
	const rt = _runtime.get(deck);
	const voice = rt?.graph?.spaceVoice ?? null;
	const nextEngine = rt === undefined ? 'convolver' : _attachEngine(rt);
	const echoSeconds = echoDelaySeconds(settings.echo_beats, settings.tempo_bpm);
	const echo = settings.effect === 'echo';
	return {
		effect: settings.effect,
		echo_beats: settings.echo_beats,
		spliced: (_runtime.get(deck)?.graph ?? null) !== null,
		space_attached: (_runtime.get(deck)?.graph?.space ?? null) !== null,
		space_engine: voice?.engine ?? nextEngine,
		engine_switch_pending: voice !== null && voice.engine !== _options().spaceEngine,
		space_engine_refusal: _spaceEngineRefusal,
		tempo_bpm: echo ? settings.tempo_bpm : null,
		echo_ms: echo && echoSeconds !== null ? Math.round(echoSeconds * 100000) / 100 : null,
		inert_reason:
			echo && echoSeconds === null
				? ECHO_NO_TEMPO_REASON
				: settings.effect === 'crush'
					? _crushInertReason(deck)
					: null
	};
}

/** Per-deck view for the ui-mirror and the channel strip. */
export function colorFxView(): Record<DeckId, ColorFxDeckView> {
	return Object.fromEntries(DECK_IDS.map((deck) => [deck, _deckView(deck)])) as Record<DeckId, ColorFxDeckView>;
}

function _tick(): void {
	for (const deck of DECK_IDS) {
		const settings = colorFx[deck];
		if (settings.effect !== 'echo') continue;
		// An echo out keeps the press tempo; a re-drive would cancel its schedule.
		if (_held.has(deck)) continue;
		const tempo = _deckTempo(deck);
		// The tempo went away mid-echo (a deck unload): keep the last timing so the
		// tail rings out at the time it was played, rather than guessing a new one.
		if (tempo === null) continue;
		if (settings.tempo_bpm !== null && Math.abs(settings.tempo_bpm - tempo) < TEMPO_EPSILON_BPM) continue;
		settings.tempo_bpm = tempo;
		const rt = _runtime.get(deck);
		if (rt !== undefined) _drive(deck, rt);
	}
}

function _syncTempoPoll(): void {
	const want = DECK_IDS.some((deck) => colorFx[deck].effect === 'echo');
	if (want && _tempoTimer === null) _tempoTimer = setInterval(_tick, TEMPO_POLL_MS);
	if (!want && _tempoTimer !== null) {
		clearInterval(_tempoTimer);
		_tempoTimer = null;
	}
}

/** Test seams. */
export function _tickColorFxTempoForTests(): void {
	_tick();
}
export function _detachIdleSpaceForTests(deck: DeckId): boolean {
	const rt = _runtime.get(deck);
	return rt !== undefined && detachIdleSpace(rt, rt.nodes.colorBus.context.currentTime, _options());
}
/** Run the SPACE timer's check now (retired tails, engine switch, idle detach). */
export function _spaceHousekeepingForTests(deck: DeckId): void {
	const rt = _runtime.get(deck);
	if (rt !== undefined) _spaceHousekeeping(rt, rt.nodes.colorBus.context.currentTime);
}
export function _colorFxGraphForTests(deck: DeckId): ColorFxGraph | null {
	return _runtime.get(deck)?.graph ?? null;
}
export function _crushGraphForTests(deck: DeckId): CrushGraph | null {
	return _runtime.get(deck)?.crush ?? null;
}
export function _resetColorFxForTests(): void {
	if (_tempoTimer !== null) clearInterval(_tempoTimer);
	_tempoTimer = null;
	for (const timer of _detachTimers.values()) clearTimeout(timer);
	_detachTimers.clear();
	_runtime.clear();
	_held.clear();
	_voicing = null;
	_spaceEngineRefusal = null;
	_beatsPicked.clear();
	for (const deck of DECK_IDS) Object.assign(colorFx[deck], DEFAULT_COLOR_FX_SETTINGS, { tempo_bpm: null });
}
