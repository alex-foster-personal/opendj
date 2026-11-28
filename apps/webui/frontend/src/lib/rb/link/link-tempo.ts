/**
 * Ableton Link tempo sync (LINK-10, LINK-11), pure half: who follows whom on
 * each poll. The daemon carries the Link session through a Carabiner sidecar
 * (`apps/ableton_link/`); `link-tempo.svelte.ts` polls it and acts on `decideLinkStep`.
 *
 * The rule, one poll at a time:
 * - The session tempo moved since the last poll and there are peers: the
 *   master deck FOLLOWS (a `tempo` command on it; Beat Sync followers follow it).
 * - Otherwise the master deck's tempo moved, or nobody else is in the session:
 *   this machine LEADS (proposes its master tempo to the session).
 * - Inside the tolerance: nothing, so a settled session sends no traffic.
 */

export const LINK_FLAG_ID = 'link.tempo_sync';

/** Tempos closer than this are the same tempo (Link itself rounds to ~1e-6). */
export const LINK_TEMPO_TOLERANCE_BPM = 0.02;

export interface LinkPollInput {
	/** Link session tempo now, and at the previous poll (null on the first). */
	sessionBpm: number;
	previousSessionBpm: number | null;
	peers: number;
	/** Master deck effective BPM now, and at the previous poll. Null: no master. */
	masterBpm: number | null;
	previousMasterBpm: number | null;
}

export type LinkStep =
	{ kind: 'idle' } | { kind: 'follow'; bpm: number } | { kind: 'lead'; bpm: number };

function moved(now: number | null, before: number | null): boolean {
	return now !== null && before !== null && Math.abs(now - before) > LINK_TEMPO_TOLERANCE_BPM;
}

export function decideLinkStep(input: LinkPollInput): LinkStep {
	const { sessionBpm, masterBpm, peers } = input;
	if (masterBpm === null) return { kind: 'idle' };
	if (Math.abs(sessionBpm - masterBpm) <= LINK_TEMPO_TOLERANCE_BPM) return { kind: 'idle' };
	const sessionMoved = moved(sessionBpm, input.previousSessionBpm);
	const masterMoved = moved(masterBpm, input.previousMasterBpm);
	if (peers > 0 && (sessionMoved || !masterMoved)) return { kind: 'follow', bpm: sessionBpm };
	return { kind: 'lead', bpm: masterBpm };
}

/**
 * The `tempo` ratio that puts a deck playing `currentBpm` at `pitch` onto
 * `targetBpm`: the grid BPM (current / pitch) scaled to the target.
 */
export function followRatio(targetBpm: number, currentBpm: number, pitch: number): number {
	if (!(targetBpm > 0) || !(currentBpm > 0) || !(pitch > 0)) {
		throw new RangeError(
			`Link follow needs positive tempos; got target ${targetBpm}, deck ${currentBpm}, pitch ${pitch}`
		);
	}
	return targetBpm / (currentBpm / pitch);
}
