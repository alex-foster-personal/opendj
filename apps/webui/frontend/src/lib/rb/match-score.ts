/**
 * The Match column's 0-100 compatibility, in the browser (issue #10407; djay Matching Songs and
 * Mixed In Key sort-by-match, behaviour mimicked). A port of `track_compatibility` in
 * apps/shared/harmonic.py, pinned to `tests/fixtures/match-score.json`, which
 * `scripts/gen_match_fixture.py` writes from the Python scorer: key (the first Camelot rule from
 * the reference to the row, in the shared generated table, else the clash floor), BPM (quadratic
 * falloff to 10 %, half and double tempo at a small penalty) and energy (star ratings). A term
 * that cannot be measured is left out and the weights renormalise over the rest (AGENT-33).
 *
 * Requirements (mini-PRD):
 *   ? No measurable term is null, never a neutral 50.
 *     [if] a pair with no key, BPM or rating scores 50 [then ⛔️]
 */

import { camelotRulesAllow, parseCamelotKey } from '$lib/player/key/camelot';
import { CAMELOT_RULES } from '$lib/player/key/camelot-rules.generated';

export interface MatchTrack {
	key: string | null;
	bpm: number | null;
	rating: number | null;
}

/** harmonic.CLASH_SCORE: the score of a key pair no Camelot rule covers. */
const CLASH_SCORE = 0.1;
const WEIGHTS = { key: 0.5, bpm: 0.3, energy: 0.2 } as const;
const MAX_BPM_DIFF_PCT = 10;
const TEMPO_SHIFT_PENALTY = 0.15;

function keyScore(reference: string | null, row: string | null): number | null {
	if (!reference || !row || parseCamelotKey(reference) === null || parseCamelotKey(row) === null)
		return null;
	const rule = CAMELOT_RULES.find((candidate) => camelotRulesAllow(reference, row, [candidate.id]));
	return rule === undefined ? CLASH_SCORE : rule.score;
}

function bpmScore(reference: number | null, row: number | null): number | null {
	if (reference === null || row === null || !(reference > 0) || !(row > 0)) return null;
	const pct = (a: number, b: number) => (Math.max(a, b) / Math.min(a, b) - 1) * 100;
	const direct = pct(reference, row);
	const halfDouble = Math.min(pct(reference, row * 2), pct(reference, row * 0.5));
	const [diff, penalty] = halfDouble < direct ? [halfDouble, TEMPO_SHIFT_PENALTY] : [direct, 0];
	if (diff > MAX_BPM_DIFF_PCT) return 0;
	return Math.max(0, 1 - (diff / MAX_BPM_DIFF_PCT) ** 2 - penalty);
}

function energyScore(reference: number | null, row: number | null): number | null {
	if (reference === null || row === null || reference === 0 || row === 0) return null;
	return 1 - (Math.abs(reference - row) / 4) * 0.75;
}

/** 0-100 compatibility of mixing from `reference` to `row`, or null when no term can be measured. */
export function matchScore(reference: MatchTrack, row: MatchTrack): number | null {
	const terms: [number, number | null][] = [
		[WEIGHTS.key, keyScore(reference.key, row.key)],
		[WEIGHTS.bpm, bpmScore(reference.bpm, row.bpm)],
		[WEIGHTS.energy, energyScore(reference.rating, row.rating)]
	];
	const measured = terms.filter((term): term is [number, number] => term[1] !== null);
	if (measured.length === 0) return null;
	const weight = measured.reduce((sum, [w]) => sum + w, 0);
	return (measured.reduce((sum, [w, value]) => sum + w * value, 0) / weight) * 100;
}
