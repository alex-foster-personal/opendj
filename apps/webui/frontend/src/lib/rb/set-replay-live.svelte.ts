/**
 * SETREC-17109: the live replay driver. `/performance?replay=<session id or bundle URL>`
 * (flag `sets.replay_live`, OFF by default) loads a recorded set's replay bundle, plays
 * the recorded mix through an <audio> element with the master muted, and on every tick:
 *
 *  - dispatches each recorded mixer event whose time has come through
 *    `dispatchReplayEvent` (so a control the DJ touches is taken over and left alone),
 *  - reconciles every deck the set used against the recorded deck view (load, play,
 *    pause, re-seek on drift), so the real decks, waveforms and mixer move as recorded.
 *
 * `?replay_audio=decks` skips the mix: the decks are heard and the clock is wall time.
 * The pure planning lives in `$lib/sets/replay-live-plan.ts`.
 */
import { buildFlags } from '$lib/api/store-build.svelte';
import {
	parseReplayDoc,
	replayDecks,
	replayStateAt,
	type ReplayDoc
} from '$lib/sets/replay-bundle';
import {
	REPLAY_LIVE_FLAG_ID,
	REPLAY_LIVE_PARAM,
	eventsBetween,
	planDeckCommands,
	replayBundleBase,
	replayCommandFor,
	startingCommands
} from '$lib/sets/replay-live-plan';
import { dispatchPerformanceCommand, queryPerformanceState } from './performance-ipc.svelte';
import type { PerformanceCommand } from './performance-ipc-types';
import { dispatchReplayEvent, startReplay, stopReplay } from './set-replay.svelte';

const TICK_MS = 50;
/** How long the replay waits for the page's session restore before starting anyway. */
const RESTORE_WAIT_MS = 20_000;

export const replayLive = $state({
	running: false,
	t: 0,
	duration_s: 0,
	title: '',
	audio: 'mix' as 'mix' | 'decks',
	error: null as string | null
});

function _fail(message: string): void {
	replayLive.error = message;
	console.error(`[replay-live] ${message}`);
}

/** Dispatch one replay command; a refusal is shown in the take-over bar, never swallowed. */
async function _send(command: PerformanceCommand): Promise<boolean> {
	try {
		await dispatchReplayEvent(command);
		return true;
	} catch (error) {
		const deck = 'deck' in command ? ` on deck ${command.deck}` : '';
		_fail(`replay ${command.type}${deck} refused: ${String(error)}`);
		return false;
	}
}

/**
 * Start the replay the URL names, once the build flags say the feature is on and `restoreSettled`
 * (this mount's session restore) has settled: a restore landing after the start would re-load
 * decks and read as a live take-over. Returns a dispose.
 */
export function installLiveReplayFromSearch(
	search: string,
	restoreSettled: Promise<void>
): () => void {
	const param = new URLSearchParams(search).get(REPLAY_LIVE_PARAM);
	if (param === null || param === '') return () => {};
	let disposed = false;
	let dispose: () => void = () => {};
	void (async () => {
		await buildFlags.load();
		if (disposed) return;
		if (buildFlags.flag(REPLAY_LIVE_FLAG_ID)?.enabled !== true) {
			console.warn(`[replay-live] ?replay= ignored: feature flag ${REPLAY_LIVE_FLAG_ID} is off`);
			return;
		}
		const settled = await Promise.race([
			restoreSettled.then(() => true),
			new Promise<boolean>((resolve) => setTimeout(() => resolve(false), RESTORE_WAIT_MS))
		]);
		if (!settled)
			console.warn(
				`[replay-live] session restore did not settle in ${RESTORE_WAIT_MS} ms; starting anyway`
			);
		if (disposed) return;
		const audioMode = new URLSearchParams(search).get('replay_audio') === 'decks' ? 'decks' : 'mix';
		try {
			const base = replayBundleBase(param);
			const res = await fetch(`${base}replay.json`, { cache: 'no-store' });
			if (!res.ok)
				throw new Error(`GET ${base}replay.json answered ${res.status}: ${await res.text()}`);
			const doc = parseReplayDoc(await res.json());
			if (disposed) return;
			dispose = runLiveReplay(doc, base, audioMode);
		} catch (error) {
			_fail(String(error));
		}
	})();
	return () => {
		disposed = true;
		dispose();
	};
}

/** The driver's own master mute: sent outside the replay session so it neither takes over nor is dropped. */
function _muteMaster(muted: boolean): void {
	void dispatchPerformanceCommand({ type: 'master_mute', muted, persist: false }).catch(
		(error: unknown) => _fail(`master ${muted ? 'mute' : 'unmute'} refused: ${String(error)}`)
	);
}

function runLiveReplay(doc: ReplayDoc, base: string, audioMode: 'mix' | 'decks'): () => void {
	// Put back whatever mute the DJ had, not always "unmuted".
	const mutedBefore = queryPerformanceState().master.muted;
	if (audioMode === 'mix' && !mutedBefore) _muteMaster(true);
	startReplay();
	Object.assign(replayLive, {
		running: true,
		t: 0,
		duration_s: doc.audio.duration_s,
		title: doc.title,
		audio: audioMode,
		error: null
	});
	const decks = replayDecks(doc).filter((d): d is 1 | 2 | 3 | 4 => d >= 1 && d <= 4);
	// A refused load stays here, so it is reported once rather than re-sent every tick.
	const requestedLoad = new Map<number, string>();
	const audio = audioMode === 'mix' ? new Audio(`${base}${doc.audio.file}`) : null;
	const wallStart = performance.now();
	let lastT = -1;
	let busy = false;
	let stopped = false;
	let resumeOnPress: (() => void) | null = null;

	const clock = (): number =>
		audio !== null ? audio.currentTime : (performance.now() - wallStart) / 1000;
	const playMix = (): void => {
		if (audio === null || stopped) return;
		audio.play().then(
			() => {
				replayLive.error = null;
			},
			(error: unknown) => {
				if (stopped) return;
				if (!(error instanceof DOMException && error.name === 'NotAllowedError')) {
					_fail(`the recorded mix cannot play: ${String(error)}`);
					return;
				}
				// Autoplay policy: the mix waits for the first press anywhere on the page.
				_fail('the recorded mix needs a click to start (browser autoplay policy)');
				resumeOnPress = playMix;
				window.addEventListener('pointerdown', playMix, { once: true, capture: true });
			}
		);
	};
	playMix();
	for (const command of startingCommands(doc, decks)) void _send(command);

	const tick = async (): Promise<void> => {
		if (busy || stopped) return;
		busy = true;
		try {
			const t = clock();
			replayLive.t = t;
			for (const ev of eventsBetween(doc, lastT, t)) {
				const command = replayCommandFor(ev.control, ev.value);
				if (command !== null) await _send(command);
			}
			lastT = t;
			const state = replayStateAt(doc, t, 0);
			const live = queryPerformanceState().decks;
			for (const deck of decks) {
				const planned = planDeckCommands(
					deck,
					state.decks[deck],
					live[deck],
					requestedLoad.get(deck) ?? null
				);
				for (const command of planned) {
					if (command.type === 'load') requestedLoad.set(deck, command.stable_id);
					await _send(command);
				}
			}
			if (t >= doc.audio.duration_s) stop();
		} finally {
			busy = false;
		}
	};
	const timer = setInterval(() => void tick(), TICK_MS);

	function stop(): void {
		if (stopped) return;
		stopped = true;
		clearInterval(timer);
		if (resumeOnPress !== null)
			window.removeEventListener('pointerdown', resumeOnPress, { capture: true });
		audio?.pause();
		replayLive.running = false;
		stopReplay();
		if (audioMode === 'mix' && !mutedBefore) _muteMaster(false);
	}
	return stop;
}
