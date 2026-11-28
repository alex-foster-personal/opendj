/**
 * Sampler pad mode (SAMPLER #9991): the eight performance pads play the classic sampler unit.
 *
 * Mimics the rekordbox SAMPLER pad mode: pads 1-8 trigger slots 1-8 of the active bank, a page
 * control reaches slots 9-16, the bank (A to D) is chosen in the pad header, and a sampler volume
 * sits with it. A pad press sends `sampler_unit_trigger` with `held: true` and its release
 * `held: false`, so a gate slot plays while the pad is down. A lit pad mirrors the slot's
 * `playing` phase. Every control is a typed sampler_unit_* command, so agents take the same path.
 */

import type { DeckState } from './deck-state-types';
import type { PerformanceCommand } from './performance-ipc-types';
import type { BankMode } from '$lib/player/sampler/api-sampler-banks';
import type { ClassicSlot, SlotAddress } from '$lib/player/sampler/classic-sampler-logic';

export const SAMPLER_BANK_LETTERS = ['A', 'B', 'C', 'D'] as const;
export const SAMPLER_PAD_MODES: readonly BankMode[] = ['one_shot', 'loop', 'gate'];
export const SAMPLER_MODE_LABELS: Record<BankMode, string> = {
	one_shot: 'One Shot',
	loop: 'Loop',
	gate: 'Gate'
};

/** The label on a pad: the slot's title, or its 1-based number when the slot is empty. */
export function samplerPadLabel(slot: ClassicSlot | null, a: SlotAddress): string {
	return slot?.title ?? String(a.slot + 1);
}

/** The page toggle's label: the slot range the pads play now. */
export function samplerPageLabel(page: 0 | 1): string {
	return page === 0 ? '1-8' : '9-16';
}

/** A pad press (`held: true`) or release (`held: false`). */
export function samplerPadCommand(a: SlotAddress, held: boolean): PerformanceCommand {
	return { type: 'sampler_unit_trigger', bank: a.bank, slot: a.slot, held };
}

export function samplerBankCommand(bank: number): PerformanceCommand {
	return { type: 'sampler_unit_bank', bank };
}

/** The page toggle: the other half of the bank. */
export function samplerPageToggleCommand(page: 0 | 1): PerformanceCommand {
	return { type: 'sampler_unit_page', page: page === 0 ? 1 : 0 };
}

export function samplerVolumeCommand(gain_db: number): PerformanceCommand {
	return { type: 'sampler_unit_master_gain', gain_db };
}

export type SamplerPadMenuAction =
	{ kind: 'load' } | { kind: 'clear' } | { kind: 'mode'; mode: BankMode };

/**
 * The command a pad's context menu item sends. `load` puts the deck's loaded track in the slot
 * (null when the deck is empty); `clear` empties it; a mode sets its play mode.
 */
export function samplerPadMenuCommand(
	a: SlotAddress,
	action: SamplerPadMenuAction,
	deck: Pick<DeckState, 'stable_id' | 'title' | 'duration_ms'>
): PerformanceCommand | null {
	if (action.kind === 'clear') return { type: 'sampler_unit_load', bank: a.bank, slot: a.slot };
	if (action.kind === 'mode')
		return { type: 'sampler_unit_mode', bank: a.bank, slot: a.slot, mode: action.mode };
	if (deck.stable_id === null) return null;
	return {
		type: 'sampler_unit_load',
		bank: a.bank,
		slot: a.slot,
		stable_id: deck.stable_id,
		...(deck.title !== null && deck.title.trim() !== '' ? { title: deck.title } : {}),
		...(deck.duration_ms !== null && deck.duration_ms > 0 ? { duration_ms: deck.duration_ms } : {})
	};
}
