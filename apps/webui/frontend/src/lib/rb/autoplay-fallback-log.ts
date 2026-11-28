/**
 * AUTOPLAY-16250: the last time AutoPlay fell back, which rung it fell to and why, for the mirror and the health read
 * (`GET /api/v1/dj/autoplay-health`, `opendj dj autoplay-health`).
 *
 * Mini-PRD
 *   ✔︎ Every fallback is recorded once, with a rising seq, the rung, the reason and one plain sentence.
 *     [if] a fallback is noted [then ⛔️ if] the mirror's autoplay_fallback does not carry it with a new seq
 *     [if] two fallbacks are noted [then ⛔️ if] the second does not replace the first
 *     [if] a rung is not one of the three [then ⛔️ if] it is accepted
 *
 * Rungs, from the planned style down: `plain_blend` (the plan was refused or could not be made, so the end-of-track
 * handoff blends), `timed_fade` (the outgoing deck has no beat grid, so that blend runs on the clock), and
 * `handoff_failed` (the next track could not be started; the AutoPlay stall says what to do).
 */

export const AUTOPLAY_FALLBACK_RUNGS = ['plain_blend', 'timed_fade', 'handoff_failed'] as const;
export type AutoPlayFallbackRung = (typeof AUTOPLAY_FALLBACK_RUNGS)[number];

export interface AutoPlayFallback {
	seq: number;
	at: string;
	rung: AutoPlayFallbackRung;
	reason: string;
	sentence: string;
}

let _last: AutoPlayFallback | null = null;
let _seq = 0;

export function autoPlayFallbackSentence(rung: AutoPlayFallbackRung, reason: string): string {
	switch (rung) {
		case 'plain_blend':
			return `Auto DJ could not plan this mix (${reason}), so it blends into the next track at the end of this one.`;
		case 'timed_fade':
			return 'The playing track has no beat grid, so Auto DJ fades into the next track by the clock.';
		case 'handoff_failed':
			return `Auto DJ could not start the next track: ${reason}.`;
		default: {
			const _exhaustive: never = rung;
			throw new Error(`unhandled AutoPlay fallback rung: ${String(_exhaustive)}`);
		}
	}
}

export function noteAutoPlayFallback(
	rung: AutoPlayFallbackRung,
	reason: string,
	now: Date = new Date()
): AutoPlayFallback {
	if (!AUTOPLAY_FALLBACK_RUNGS.includes(rung))
		throw new Error(`unknown AutoPlay fallback rung: ${String(rung)}`);
	_seq += 1;
	_last = {
		seq: _seq,
		at: now.toISOString(),
		rung,
		reason,
		sentence: autoPlayFallbackSentence(rung, reason)
	};
	console.info(`[autoplay] fallback ${rung}: ${reason}`);
	return _last;
}

export function readAutoPlayFallback(): AutoPlayFallback | null {
	return _last === null ? null : { ..._last };
}
