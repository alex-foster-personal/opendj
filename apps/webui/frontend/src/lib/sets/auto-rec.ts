/** SETREC-11802b: start REC once on the first play of a /performance session.
 *  Practice memory profile (the maintainer, Sat 5 Dec 2026): only in Gig. Practice is the
 *  same surface (`?context=practice`) and never starts a recording by itself. */

import { rustMode } from '$lib/audio-engine/rust-mode.svelte';
import {
	getRecorderAutoSettings,
	getRecorderAutoStart,
	getRecorderStatus,
	stopRecorder
} from '../../routes/sets/sets-api';
import { DECK_IDS } from '$lib/player/constants';
import { performanceContextFromSearch } from '$lib/rb/app-mode';
import { deckWasHeard, externallyRoutedDecks } from './deck-audibility';
import { createSilenceAutoStop } from './silence-auto-stop';
import { setRecordingEnabled } from './recording-flag';
import {
	defaultChoiceForMode,
	getRememberedInput,
	initialRecordSelection,
	listRecorderDevices,
	masterMixUnavailableReason,
	startPerformanceRecorder,
	type RecordInputChoice,
	type RecordMode
} from './record-input-choice';

/** The build switch. `vite.config.ts` sets it in ONE place: `on` unless
 *  `MUSIC_DJ_SET_AUTO_REC=off`. A browser suite sharing one engine sets it
 *  off: a recording outlives the page that started it, stalls when that page
 *  closes, and every later page then shows the failed recording. Unset (a node
 *  harness with no bundler define) keeps the SETREC-11802b default, on. */
type SetAutoRecFlag = 'on' | 'off';

export function setAutoRecFlag(configured: unknown): SetAutoRecFlag {
	if (configured === undefined) return 'on';
	if (configured !== 'on' && configured !== 'off') {
		throw new TypeError(`VITE_SET_AUTO_REC must be on or off, got ${String(configured)}`);
	}
	return configured;
}

let autoRecEnabled =
	setAutoRecFlag(import.meta.env === undefined ? undefined : import.meta.env.VITE_SET_AUTO_REC) ===
	'on';
let autoRecConsumed = false;
let sessionGeneration = 0;
let disposeSilenceStop: (() => void) | null = null;

/** Test seam: default on in production (SETREC-11802b). */
export function setSetAutoRecEnabledForTest(enabled: boolean): void {
	autoRecEnabled = enabled;
}

/** Cancel page-owned work before the SPA's deferred IPC cleanup completes. */
export function retireSetAutoRecSession(): void {
	sessionGeneration += 1;
	disposeSilenceStop?.();
	autoRecConsumed = true;
}

export function resetSetAutoRecSession(): void {
	retireSetAutoRecSession();
	autoRecConsumed = false;
}

export function setAutoRecConsumedForTest(consumed: boolean): void {
	autoRecConsumed = consumed;
}

export function autoRecSessionConsumed(): boolean {
	return autoRecConsumed;
}

/** SETREC-15677: the plays a session restore makes (the reload Resume
 *  click) are not a first play, so they never start a recording. */
export function consumeAutoRecForSessionRestore(): void {
	autoRecConsumed = true;
}

async function choiceForAutoRec(): Promise<{ choice: RecordInputChoice; mode: RecordMode } | null> {
	const masterAvailable = masterMixUnavailableReason(rustMode.enabled) === null;
	const remembered = await getRememberedInput();
	const devices = masterAvailable ? null : await listRecorderDevices();
	const { mode, choice } = initialRecordSelection(remembered, devices, masterAvailable);
	if (choice !== null) return { choice, mode };
	if (masterAvailable) return { choice: { kind: 'master' }, mode: 'machine' };
	const fallback = defaultChoiceForMode('loopback', devices, false);
	return fallback === null ? null : { choice: fallback, mode: 'loopback' };
}

/** Page-owned, one-shot stop using the existing room-audibility and timer contracts. */
async function armSilenceStop(sessionId: string, generation: number): Promise<void> {
	const ipc = typeof window === 'undefined' ? undefined : window.musicDjToolsPerformance;
	const current = (): boolean =>
		generation === sessionGeneration && ipc !== undefined && window.musicDjToolsPerformance === ipc;
	let timeout: ReturnType<typeof setTimeout> | null = null;
	let disposed = false;
	const dispose = (): void => {
		disposed = true;
		if (timeout !== null) clearTimeout(timeout);
		if (typeof window !== 'undefined') window.removeEventListener('pagehide', dispose);
		if (disposeSilenceStop === dispose) disposeSilenceStop = null;
	};
	disposeSilenceStop?.();
	disposeSilenceStop = dispose;
	if (typeof window !== 'undefined') window.addEventListener('pagehide', dispose);
	try {
		const { silence_stop_min: minutes } = await getRecorderAutoSettings();
		if (disposed || minutes === null || !current()) {
			dispose();
			return;
		}
		// A missing setting is a broken response, not an implicit opt-out.
		if (minutes === undefined) throw new Error('silence_stop_min missing from auto-REC settings');
		const timer = createSilenceAutoStop({ minutes });
		const routedDecks = externallyRoutedDecks(window.location.search);
		const sample = (): 'stop' | null => {
			if (ipc === undefined) throw new Error('performance IPC unavailable');
			const state = ipc.query();
			return timer.observe(
				DECK_IDS.some((deck) => deckWasHeard(state, deck, routedDecks)),
				performance.now()
			);
		};
		const tick = async (): Promise<void> => {
			if (disposed || !current()) {
				dispose();
				return;
			}
			try {
				const decision = sample();
				// No next tick is scheduled until this work settles, including the stop.
				timeout = null;
				const status = await getRecorderStatus();
				if (
					!current() ||
					disposed ||
					!status.active ||
					!status.owned ||
					status.session_id !== sessionId
				) {
					dispose();
					return;
				}
				if (decision === 'stop') {
					dispose();
					await stopRecorder(sessionId);
				} else
					timeout = setTimeout(() => {
						void tick();
					}, 1000);
			} catch (error) {
				dispose();
				console.error(`set auto-REC silence stop failed for ${sessionId}`, error);
			}
		};
		// Establish the silence origin now, rather than one sampling interval late.
		sample();
		timeout = setTimeout(() => {
			void tick();
		}, 1000);
	} catch (error) {
		dispose();
		console.error(`set auto-REC silence stop failed for ${sessionId}`, error);
	}
}

/** Fire-and-forget: never block play latency (SETREC-11802b). `search` is the
 *  page's location search: a Practice play neither records nor uses up the first play. */
export function maybeStartAutoRecOnFirstPlay(
	search: string = typeof window === 'undefined' ? '' : window.location.search
): void {
	if (performanceContextFromSearch(search) === 'practice') return;
	if (!autoRecEnabled || autoRecConsumed || !setRecordingEnabled()) return;
	autoRecConsumed = true;
	const generation = sessionGeneration;
	void (async () => {
		try {
			const status = await getRecorderStatus();
			if (generation !== sessionGeneration) return;
			if (status.active) return;
			// SETREC-15677: a recording a restart closed waits on the owner's
			// answer, and an agent or the owner can switch the first-play start off.
			// Either way this play starts nothing; a later play asks again.
			const autoStart =
				(status.continue_pending ?? null) === null && (await getRecorderAutoStart());
			if (generation !== sessionGeneration) return;
			if (!autoStart) {
				autoRecConsumed = false;
				return;
			}
			const picked = await choiceForAutoRec();
			if (picked === null || generation !== sessionGeneration) return;
			const started = await startPerformanceRecorder(picked.choice, picked.mode);
			if (started.session_id === null || generation !== sessionGeneration) return;
			if (started.capture_source === 'master') {
				const capture = await import('./master-mix-capture');
				if (generation !== sessionGeneration) return;
				await capture.ensureMasterMixCapture(started.session_id);
			}
			if (generation === sessionGeneration) await armSilenceStop(started.session_id, generation);
		} catch (error) {
			console.warn('set auto-REC failed', error);
		}
	})();
}
