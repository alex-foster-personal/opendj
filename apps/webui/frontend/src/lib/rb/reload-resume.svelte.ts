/**
 * RESCUE-07 reactive holder: the "Resume N decks" offer shown after a reload
 * stopped playing decks. Pure decisions live in reload-resume.ts.
 */
import type { DeckId } from '$lib/rb/deck-id';
import { recordPerfEvent } from '$lib/rb/perf-event-log';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';
import {
	recordingContinueAction,
	reloadResumeOfferMessage,
	type ReloadResumeOffer
} from '$lib/rb/reload-resume';
import { reloadResume } from '$lib/rb/performance-rescue-restore.svelte';
import { answerRecorderContinue, getRecorderStatus } from '../../routes/sets/sets-api';

export { reloadResume };

export function offerReloadResume(offer: ReloadResumeOffer | null, autoPlayOn: boolean): void {
	reloadResume.offer = offer;
	reloadResume.error = null;
	reloadResume.auto_play_on = autoPlayOn;
	if (offer === null) return;
	const message = reloadResumeOfferMessage(offer, autoPlayOn);
	recordPerfEvent('reload-resume-offered', message, null, 'warn');
	console.warn(message);
}

export function dismissReloadResume(): void {
	reloadResume.offer = null;
	reloadResume.error = null;
}

/**
 * The banner's Resume button. Plays each offered deck in order through the
 * ordinary `play` command, so the first one takes master by play-claim and
 * Beat Sync followers lock to it, exactly as `opendj play <deck>` would.
 * A refusal stays on screen with its reason rather than vanishing.
 */
export async function acceptReloadResume(
	dispatch: (command: PerformanceCommand) => Promise<unknown>
): Promise<DeckId[]> {
	const offer = reloadResume.offer;
	if (offer === null) return [];
	const started: DeckId[] = [];
	try {
		// SETREC-15677: these plays restore the session; they are not the
		// first play that starts a recording (SETREC-11802b).
		(await import('$lib/sets/auto-rec')).consumeAutoRecForSessionRestore();
		for (const deck of offer.decks) {
			await dispatch({ type: 'play', deck, playing: true });
			started.push(deck);
		}
	} catch (error: unknown) {
		const message = error instanceof Error ? error.message : String(error);
		reloadResume.error = `Resume stopped at deck ${offer.decks[started.length]}: ${message}`;
		recordPerfEvent('reload-resume-failed', `[reload-resume] ${reloadResume.error}`, null, 'error');
		console.error(`[reload-resume] ${reloadResume.error}`);
		return started;
	}
	recordPerfEvent(
		'reload-resume-accepted',
		`[reload-resume] resumed deck(s) ${started.join(',')}; deck ${started[0]} plays first and takes master`,
		null,
		'info'
	);
	reloadResume.offer = null;
	return started;
}

/**
 * SETREC-15677: after the start-up restore, a recording the last shutdown
 * closed is asked about in this banner (restored session) or stopped (none).
 * The engine writes no audio until it is answered.
 */
export async function settleRecordingContinue(sessionRestored: boolean): Promise<void> {
	const pending = (await getRecorderStatus()).continue_pending ?? null;
	const action = recordingContinueAction({
		pending: pending !== null,
		session_restored: sessionRestored
	});
	if (action === 'ask') {
		reloadResume.recording_continue = pending;
		recordPerfEvent(
			'recording-continue-asked',
			`[reload-resume] recording ${pending?.session_id} was running when Open DJ closed; asking to continue`,
			null,
			'warn'
		);
	} else if (action === 'stop') {
		await answerRecorderContinue('stop');
		recordPerfEvent(
			'recording-continue-stopped',
			`[reload-resume] recording ${pending?.session_id} stays closed: no session was restored`,
			null,
			'info'
		);
	}
}

/** The banner's Continue / Stop recording buttons (and `opendj rec continue`'s twin). */
export async function answerRecordingContinue(answer: 'continue' | 'stop'): Promise<void> {
	try {
		await answerRecorderContinue(answer);
	} catch (error: unknown) {
		const message = error instanceof Error ? error.message : String(error);
		reloadResume.error = `Recording ${answer} failed: ${message}`;
		console.error(`[reload-resume] ${reloadResume.error}`);
		return;
	}
	reloadResume.recording_continue = null;
}
