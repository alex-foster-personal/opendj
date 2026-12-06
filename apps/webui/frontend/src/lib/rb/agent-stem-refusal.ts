/**
 * AGENT-17258: a stem control an agent sends to a deck that cannot take it is
 * refused with a stable code and the next step, never silently dropped.
 *
 * Found in the 1.0.0-alpha.3 build-3 walk: `opendj stem_mute 1 vocal true` on a
 * deck with no stems answered "accepted" and nothing happened. The engine's
 * stem apply (stem-engine-controls.ts) keeps its quiet no-op for an empty deck
 * and a track without stems, on purpose: session and rescue restore replay
 * saved stem controls onto every deck, and a plan's stem step on such a deck
 * plays the full mix (PERFMODE-17229). The refusal is therefore made where an
 * agent's order enters the page (agent-orders.ts), the one door the CLI, the
 * MCP `command` tool and `POST /api/v1/commands` all come through, and the
 * failed step carries `code` beside its text.
 *
 * Codes: `no_track` (empty deck), `no_stems` (the track has no stems loaded),
 * `stems_loading`, `stems_failed`, `unsupported` (the bundle has no such
 * part). A ready bundle still waiting for its first use in Practice is not
 * refused: the touch builds it (PERFMODE-17229).
 */
import type { DeckId } from './deck-id';
import type { StemControl, StemDeckState } from './stem-types';

export const STEM_CONTROL_COMMANDS: ReadonlySet<string> = new Set([
	'stem_mute',
	'stem_solo',
	'stem_gain',
	'stem_fx_send'
]);

export type AgentStemRefusalCode =
	'no_track' | 'no_stems' | 'stems_loading' | 'stems_failed' | 'unsupported';

/** An order the page will not run; `code` is what agents branch on. */
export class AgentCommandRefusal extends Error {
	readonly code: AgentStemRefusalCode;

	constructor(code: AgentStemRefusalCode, message: string) {
		super(message);
		this.name = 'AgentCommandRefusal';
		this.code = code;
	}
}

export interface StemRefusalDeckView {
	stable_id: string | null;
	stems: Pick<StemDeckState, 'status' | 'error' | 'layout' | 'available_controls'>;
}

/** The refusal for one agent order, or null when it may run. */
export function agentStemCommandRefusal(
	order: { type?: unknown; deck?: unknown; stem?: unknown },
	decks: Record<DeckId, StemRefusalDeckView>
): AgentCommandRefusal | null {
	if (typeof order.type !== 'string' || !STEM_CONTROL_COMMANDS.has(order.type)) return null;
	const deckId = order.deck;
	if (deckId !== 1 && deckId !== 2 && deckId !== 3 && deckId !== 4) return null; // the parser names a bad deck
	const deck = decks[deckId];
	const verb = order.type;
	if (deck.stable_id === null) {
		return new AgentCommandRefusal(
			'no_track',
			`deck ${deckId} is empty; load a track first (opendj load ${deckId} <stable_id>), then stem_separate ${deckId} for its stems`
		);
	}
	const stems = deck.stems;
	if (stems.status === 'unavailable') {
		return new AgentCommandRefusal(
			'no_stems',
			`deck ${deckId} has no stems yet; run stem_separate ${deckId} first (or stem_load ${deckId} once a separation has finished), then ${verb}`
		);
	}
	if (stems.status === 'loading') {
		return new AgentCommandRefusal(
			'stems_loading',
			`deck ${deckId} stems are still loading; send ${verb} again once decks.${deckId}.stems.status is ready`
		);
	}
	if (stems.status === 'error') {
		return new AgentCommandRefusal(
			'stems_failed',
			`deck ${deckId} stems failed to load (${stems.error ?? 'no reason given'}); run stem_load ${deckId} to retry or stem_separate ${deckId} to make them again`
		);
	}
	const stem = order.stem as StemControl;
	if (typeof order.stem === 'string' && !stems.available_controls.includes(stem)) {
		return new AgentCommandRefusal(
			'unsupported',
			`deck ${deckId} stems (${String(stems.layout)}) have no ${order.stem} part; available: ${stems.available_controls.join(', ')}`
		);
	}
	return null;
}
