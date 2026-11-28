/**
 * Echo out (FXTRANS-01), live half: takes the deck's color channel over,
 * schedules the send ramp and the quantized dry close, pauses the deck once the
 * dry has closed, and gives the channel back when the tail is below -90 dB (or
 * at once, with a ramped dry reopen, when the deck plays again or loads a new
 * track). The schedule is `planEchoOut` (pure, echo-out.ts); the engine is
 * reached through `EchoOutPort` so the flow is testable with a fake. The Rust
 * engine is refused by the dispatcher before this runs (`echo_out` is WEB_AUDIO_ONLY).
 */
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { deckEffectiveBpm, deckStates } from '$lib/player/state.svelte';
import {
	audioContextNowSec,
	deckAudioClockPositionMs,
	peekDeckChannelFader,
	engine,
	waitForContextSec
} from './audio-engine.svelte';
import {
	holdColorChannelForEchoOut,
	releaseColorChannel,
	colorChannelHeld
} from './color-fx.svelte';
import {
	restoreEchoOutGraph,
	scheduleEchoOutGraph,
	type ColorChannelRuntime
} from './color-fx-graph';
import {
	ECHO_OUT_CLOSE_SEC,
	EchoOutRefused,
	echoOutDeckView,
	planEchoOut,
	type EchoOutCommand,
	type EchoOutDeckView,
	type EchoOutInput,
	type EchoOutPlan,
	type EchoOutState
} from './echo-out';
import { recordPerfEvent } from './perf-event-log';
import { tailDuckDepthDb } from './tail-duck-prefs';
import {
	attachTailDuckSidechain,
	pickIncomingDeckForTailDuck,
	type TailDuckSidechain
} from './tail-duck';
import { echoReturnDestinations } from './color-fx-graph';

// ----- configuration ------------------------------------------------------
/** How often the tail watcher checks for a replay or a new track. */
const TAIL_POLL_SEC = 0.02;

// ----- port ---------------------------------------------------------------
export interface EchoOutPort {
	now(): number;
	input(deck: DeckId): EchoOutInput;
	transport(deck: DeckId): { playing: boolean; stable_id: string | null };
	pause(deck: DeckId): Promise<void> | void;
	waitUntilContextSec(sec: number): Promise<void>;
	holdChannel(deck: DeckId, division: EchoOutPlan['division']): ColorChannelRuntime;
	releaseChannel(deck: DeckId): void;
	channelHeld(deck: DeckId): boolean;
	reportError(error: unknown): void;
}

function _now(): number {
	const now = audioContextNowSec();
	if (now === null) throw new Error('echo_out: audio graph not initialised');
	return now;
}

let _webAudioPort: EchoOutPort | null = null;

export function webAudioEchoOutPort(): EchoOutPort {
	_webAudioPort ??= {
		now: _now,
		input: (deck) => {
			const st = deckStates[deck];
			return {
				deck,
				playing: st.playing,
				loopEngaged: st.loop?.engaged ?? false,
				beats: st.anlz?.beatgrid.beats ?? null,
				positionSec: deckAudioClockPositionMs(deck) / 1000,
				tempoRatio: st.pitch,
				bpm: deckEffectiveBpm(deck),
				nowCtxSec: _now()
			};
		},
		transport: (deck) => ({
			playing: deckStates[deck].playing,
			stable_id: deckStates[deck].stable_id
		}),
		pause: (deck) => engine.pause(deck),
		waitUntilContextSec: (sec) => waitForContextSec(sec),
		holdChannel: holdColorChannelForEchoOut,
		releaseChannel: releaseColorChannel,
		channelHeld: colorChannelHeld,
		reportError: (error) => recordPerfEvent('echo-out-failed', String(error), null, 'warn')
	};
	return _webAudioPort!;
}

let _port: EchoOutPort | null = null;
function _activePort(): EchoOutPort {
	return _port ?? webAudioEchoOutPort();
}

// ----- state --------------------------------------------------------------
interface ActiveEchoOut {
	state: Exclude<EchoOutState, 'idle'>;
	plan: EchoOutPlan;
	rt: ColorChannelRuntime;
	tailDuck: TailDuckSidechain | null;
	done: Promise<void>;
}
const _active = new Map<DeckId, ActiveEchoOut>();

export const echoOut = $state<Record<DeckId, EchoOutDeckView>>(
	Object.fromEntries(DECK_IDS.map((deck) => [deck, echoOutDeckView('idle', null)])) as Record<
		DeckId,
		EchoOutDeckView
	>
);

function _publish(deck: DeckId): void {
	const active = _active.get(deck);
	Object.assign(
		echoOut[deck],
		active === undefined
			? echoOutDeckView('idle', null)
			: echoOutDeckView(active.state, active.plan)
	);
}

/** Per-deck view for the ui-mirror's `echo_out`. */
export function echoOutView(): Record<DeckId, EchoOutDeckView> {
	return Object.fromEntries(DECK_IDS.map((deck) => [deck, { ...echoOut[deck] }])) as Record<
		DeckId,
		EchoOutDeckView
	>;
}

// ----- run ----------------------------------------------------------------
async function _attachEchoTailDuck(
	outgoing: DeckId,
	graph: NonNullable<ColorChannelRuntime['graph']>,
	channelNodes: ColorChannelRuntime['nodes']
): Promise<TailDuckSidechain | null> {
	const depthDb = tailDuckDepthDb();
	if (depthDb <= 0) return null;
	const incoming = pickIncomingDeckForTailDuck(outgoing);
	if (incoming === null) return null;
	const incomingFader = peekDeckChannelFader(incoming);
	if (incomingFader === null) return null;
	const ctx = channelNodes.colorBus.context;
	return attachTailDuckSidechain(
		ctx,
		depthDb,
		incomingFader,
		graph.echoReturn,
		echoReturnDestinations(channelNodes)
	);
}

/** Start an echo out; refuses (EchoOutRefused) rather than restarting one in flight. */
export function startEchoOut(command: EchoOutCommand): EchoOutDeckView {
	const port = _activePort();
	const { deck } = command;
	if (_active.has(deck)) {
		throw new EchoOutRefused(
			'ECHO_OUT_ACTIVE',
			deck,
			`is already echoing out (${_active.get(deck)?.state}); it is not restarted`
		);
	}
	const plan = planEchoOut(command, port.input(deck));
	const rt = port.holdChannel(deck, plan.division);
	const graph = rt.graph;
	if (graph === null) throw new Error(`deck ${deck} color graph is not spliced`);
	scheduleEchoOutGraph(rt.nodes, graph, plan);
	const active: ActiveEchoOut = {
		state: 'sending',
		plan,
		rt,
		tailDuck: null,
		done: Promise.resolve()
	};
	_active.set(deck, active);
	_publish(deck);
	active.done = _run(port, deck, active).catch((error: unknown) => {
		port.reportError(error);
		_finish(port, deck, active, null);
	});
	void _attachEchoTailDuck(deck, graph, rt.nodes)
		.then((tailDuck) => {
			if (_active.get(deck) === active) active.tailDuck = tailDuck;
		})
		.catch((error: unknown) => port.reportError(error));
	return echoOutDeckView(active.state, plan);
}

function _finish(
	port: EchoOutPort,
	deck: DeckId,
	active: ActiveEchoOut,
	rampSec: number | null
): void {
	if (_active.get(deck) !== active) return;
	_active.delete(deck);
	// A rebuilt channel already dropped the hold; its old nodes are dead, so leave them.
	active.tailDuck?.dispose();
	active.tailDuck = null;
	if (port.channelHeld(deck) && active.rt.graph !== null) {
		restoreEchoOutGraph(
			active.rt.nodes,
			active.rt.graph,
			port.now(),
			rampSec === null ? {} : { rampSec }
		);
		port.releaseChannel(deck);
	}
	_publish(deck);
}

async function _run(port: EchoOutPort, deck: DeckId, active: ActiveEchoOut): Promise<void> {
	const { plan } = active;
	await port.waitUntilContextSec(plan.closeEndCtxSec);
	if (_active.get(deck) !== active) return;
	const stableId = port.transport(deck).stable_id;
	await port.pause(deck);
	active.state = 'tail';
	_publish(deck);
	while (port.now() < plan.restoreCtxSec) {
		if (_active.get(deck) !== active || !port.channelHeld(deck))
			return _finish(port, deck, active, null);
		const transport = port.transport(deck);
		if (transport.playing || transport.stable_id !== stableId)
			return _finish(port, deck, active, ECHO_OUT_CLOSE_SEC);
		await port.waitUntilContextSec(Math.min(plan.restoreCtxSec, port.now() + TAIL_POLL_SEC));
	}
	_finish(port, deck, active, null);
}

// ----- test seams ---------------------------------------------------------
export function _setEchoOutPortForTests(port: EchoOutPort | null): void {
	_port = port;
}
export function _echoOutDoneForTests(deck: DeckId): Promise<void> {
	return _active.get(deck)?.done ?? Promise.resolve();
}
export function _resetEchoOutForTests(): void {
	_active.clear();
	_port = null;
	for (const deck of DECK_IDS) _publish(deck);
}
