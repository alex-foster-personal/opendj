/**
 * Name the Camelot move from the harmonic reference to a row's key (issue #10401), so the hover
 * card and a later chip show it without their own wheel logic. The rule table is the shared
 * generated one (`CAMELOT_RULES`, from apps/shared/harmonic.py) and matching is
 * `camelotRulesAllow`'s own: the first rule in table order that allows the pair names it.
 *
 * Requirements (mini-PRD):
 *   ? A semitone shift moves the row key before it is compared.
 *   ? Glyphs: "=" same key, "+1"/"-1" adjacent, "rel" relative, "+2"/"-2" energy boost or drop,
 *     "~" any other matched rule, "x" (label "No match") when none matches.
 *     [if] a missing or unparsable key yields a relation [then ⛔️]
 */

import { camelotRulesAllow, effectiveCamelotKey, parseCamelotKey } from '$lib/player/key/camelot';
import { CAMELOT_RULES, type CamelotRuleId } from '$lib/player/key/camelot-rules.generated';

export interface KeyRelation {
	id: CamelotRuleId | null;
	label: string;
	glyph: string;
}

const NO_MATCH: KeyRelation = Object.freeze({ id: null, label: 'No match', glyph: 'x' });

const GLYPHS: Partial<Record<CamelotRuleId, string>> = {
	same_key: '=',
	relative: 'rel',
	energy_boost: '+2',
	energy_drop: '-2'
};

/** The named Camelot move from `referenceKey` to `rowKey` shifted by `shift` semitones, or null when a key is missing. */
export function keyRelation(
	referenceKey: string | null,
	rowKey: string | null,
	shift = 0
): KeyRelation | null {
	const reference = parseCamelotKey(referenceKey);
	if (reference === null || parseCamelotKey(rowKey) === null) return null;
	const shifted = effectiveCamelotKey(rowKey, shift);
	const row = parseCamelotKey(shifted);
	if (row === null) return null;
	const rule = CAMELOT_RULES.find((candidate) =>
		camelotRulesAllow(referenceKey, shifted, [candidate.id])
	);
	if (rule === undefined) return NO_MATCH;
	let glyph = GLYPHS[rule.id] ?? '~';
	if (rule.id === 'adjacent') glyph = (row.number - reference.number + 12) % 12 === 1 ? '+1' : '-1';
	return { id: rule.id, label: rule.label, glyph };
}
