/**
 * AutoPlay's load-then-play handoff, with the arming re-checked between steps.
 *
 * Mini-PRD
 *   ✔︎ The handoff loads, beat-syncs and plays the follower in that order, and
 *     says whether it finished or was abandoned.
 *     [if] an armed handoff does not load and play the follower [then ⛔️] broken
 *   ✔︎ Switching AutoPlay off while a handoff is in flight abandons it: nothing
 *     is loaded after the switch, nothing is played after it, and a track it
 *     already loaded is unloaded again, so no half-done deck is left behind.
 *     [if] a deck loads after AutoPlay was switched off [then ⛔️] broken
 *     [if] a deck starts playing after AutoPlay was switched off [then ⛔️] broken
 *     [if] a track loaded for an abandoned handoff stays on the deck [then ⛔️] broken
 *   ✔︎ Volume handoff (#11181): fader and crossfader steps span 4-8 bars, not a
 *     hard cut at follower play; off mid-fade abandons scheduled mixer steps
 *     like load/play.
 *   ✔︎ A follower that is still settling is waited for, never silently given up
 *     on: stems still loading are waited for up to FOLLOWER_READY_WAIT_MS and
 *     then the full mix plays; a track that never finished loading fails the
 *     handoff loudly (a named commit error), it does not abandon and retry.
 *     [if] the follower's stems are still loading after the load [then ⛔️ if] the handoff abandons or never plays
 *     [if] the follower never finishes loading [then ⛔️ if] the handoff ends without a named error
 *     [if] AutoPlay is switched off while the handoff waits [then ⛔️ if] it plays anyway
 *
 * Why: every step here awaits the engine, and under load a single step has
 * been measured taking seconds. `_tick` checked the arming once, before the
 * first step, so an off pressed mid-handoff still loaded and played a track.
 *
 * Pure apart from the injected steps, so it is unit-tested without an engine.
 * The controller (auto-play.svelte.ts) supplies the real dispatches.
 */
import { AutoPlayHandoffError } from '$lib/rb/auto-play-handoff-error';
import type { AutoPlayCrossfadeCommand } from '$lib/rb/auto-play-crossfade';

export type AutoPlayHandoffOutcome = 'handed-off' | 'abandoned-disarmed';

/** The longest a handoff waits for the follower to settle (its stems, mostly) before it plays the full mix. */
export const FOLLOWER_READY_WAIT_MS = 6_000;
export const FOLLOWER_READY_POLL_MS = 100;

export interface AutoPlayHandoffSteps {
	/** True while the arming that started this handoff is still current. */
	stillArmed: () => boolean;
	/** The follower deck's current track, read fresh at each step. */
	followerStableId: () => string | null;
	unload: () => Promise<unknown>;
	load: () => Promise<unknown>;
	/** Resolves to a skip message to show, or null. */
	beatSync: () => Promise<string | null>;
	/** True when the follower holds the next track, decoded, so play can start. */
	followerReadyForPlay: () => boolean;
	/** True once the follower's stems are no longer loading; the full mix plays meanwhile. */
	followerStemsSettled: () => boolean;
	sleep: (ms: number) => Promise<void>;
	/** Mute the follower fader before play so the overlap is not a hard cut. */
	primeFollowerFader: () => Promise<unknown>;
	play: () => Promise<unknown>;
	/** Build the 4-8 bar fader/crossfader schedule, or [] when the anchor is missing. */
	buildCrossfade: () => AutoPlayCrossfadeCommand[];
	/** Arm the schedule on the presentation clock; the returned fn abandons it. */
	runCrossfade: (schedule: readonly AutoPlayCrossfadeCommand[]) => () => void;
	notifySyncSkip: (message: string) => void;
	onPlayDispatched: () => void;
	/** Abandon cleanup could not unload the track; says why. Never a handoff failure. */
	notifyCleanupFailed: (message: string) => void;
}

/**
 * Load + start the follower. Throws AutoPlayHandoffError('load') when nothing
 * landed on the deck and ('commit') once something did, as before.
 *
 * Abandon cleanup unloads ONLY a track this handoff loaded itself (Sol P1 on
 * #5646): if `nextId` was already on the follower, it belongs to whoever put it
 * there, and an off must leave it alone. A track that was on the follower before
 * the handoff is unloaded on purpose BEFORE the load; an off before that unload
 * leaves it untouched.
 */
export async function runAutoPlayHandoff(
	nextId: string,
	steps: AutoPlayHandoffSteps
): Promise<AutoPlayHandoffOutcome> {
	let loadedHere = false;
	let cancelCrossfade: (() => void) | null = null;
	const abandonCrossfade = (): void => {
		cancelCrossfade?.();
		cancelCrossfade = null;
	};
	try {
		if (!steps.stillArmed()) return 'abandoned-disarmed';
		const occupied = steps.followerStableId();
		if (occupied !== null && occupied !== nextId) {
			try {
				await steps.unload();
			} catch (error: unknown) {
				throw new AutoPlayHandoffError('follower-unload', error);
			}
			if (!steps.stillArmed()) return 'abandoned-disarmed';
		}
		if (steps.followerStableId() !== nextId) {
			await steps.load();
			loadedHere = true;
		}
	} catch (error: unknown) {
		if (error instanceof AutoPlayHandoffError) throw error;
		throw new AutoPlayHandoffError('load', error);
	}
	// ---- commit point: nextId is on the follower deck from here down ----
	const abandon = async (): Promise<AutoPlayHandoffOutcome> => {
		abandonCrossfade();
		if (loadedHere && steps.followerStableId() === nextId) {
			try {
				await steps.unload();
			} catch (error: unknown) {
				steps.notifyCleanupFailed(error instanceof Error ? error.message : String(error));
			}
		}
		return 'abandoned-disarmed';
	};
	try {
		if (!steps.stillArmed()) return await abandon();
		const syncSkip = await steps.beatSync();
		if (!steps.stillArmed()) return await abandon();
		if (syncSkip !== null) steps.notifySyncSkip(syncSkip);
		const follower = await _awaitFollower(steps);
		if (follower === 'disarmed') return await abandon();
		if (follower === 'not-loaded') {
			throw new Error(
				`the next track did not finish loading within ${FOLLOWER_READY_WAIT_MS / 1000} s`
			);
		}
		await steps.primeFollowerFader();
		if (!steps.stillArmed()) return await abandon();
		const schedule = steps.buildCrossfade();
		cancelCrossfade = steps.runCrossfade(schedule);
		await steps.play();
		if (!steps.stillArmed()) return await abandon();
		steps.onPlayDispatched();
	} catch (error: unknown) {
		abandonCrossfade();
		throw new AutoPlayHandoffError('commit', error);
	}
	return 'handed-off';
}

/** Wait for the follower to settle: the track decoded and, within the bound, its stems. */
async function _awaitFollower(
	steps: AutoPlayHandoffSteps
): Promise<'ready' | 'not-loaded' | 'disarmed'> {
	for (let waited = 0; ; waited += FOLLOWER_READY_POLL_MS) {
		if (!steps.stillArmed()) return 'disarmed';
		const loaded = steps.followerReadyForPlay();
		if (loaded && steps.followerStemsSettled()) return 'ready';
		if (waited >= FOLLOWER_READY_WAIT_MS) return loaded ? 'ready' : 'not-loaded';
		await steps.sleep(FOLLOWER_READY_POLL_MS);
	}
}
