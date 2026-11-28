/** STEMPERF-11755: deck stem row MUTE / SOLO mode (issue #10316). In MUTE mode a
 * plain click toggles mute and Shift+click toggles solo (unchanged). In SOLO mode
 * a plain click sends exclusive solo, or clears the only solo on a repeat click;
 * Shift+click toggles mute. Pure command selection only; the engine applies them.
 */
import type { DeckId } from './deck-id';
import type { PerformanceCommand } from './performance-ipc.svelte';
import { STEM_CONTROL_IDS, type StemControl, type StemDeckState } from './stem-types';

export type StemRowMode = 'mute' | 'solo';
export const STEM_ROW_MODES: readonly StemRowMode[] = ['mute', 'solo'];
export const DEFAULT_STEM_ROW_MODE: StemRowMode = 'mute';
export type StemRowStems = Pick<StemDeckState, 'available_controls' | 'controls'>;
export type StemRowCommand = Extract<PerformanceCommand, { type: 'stem_solo' | 'stem_mute' }>;

function _live(stems: StemRowStems): StemControl[] {
	return STEM_CONTROL_IDS.filter((id) => stems.available_controls.includes(id));
}

function _liveSolos(stems: StemRowStems): StemControl[] {
	return _live(stems).filter((id) => stems.controls[id].solo);
}

export function isStemRowMode(value: unknown): value is StemRowMode {
	return value === 'mute' || value === 'solo';
}

export function nextStemRowMode(mode: StemRowMode): StemRowMode {
	return mode === 'mute' ? 'solo' : 'mute';
}

export function stemRowClickHint(mode: StemRowMode): string {
	if (mode === 'mute') return 'Click to mute, Shift+click to solo';
	return 'Click to solo (only this stem plays; click it again for all stems), Shift+click to mute';
}

export function stemRowModeTip(mode: StemRowMode): string {
	const label = mode === 'solo' ? 'SOLO' : 'MUTE';
	return `Stem button mode: ${label}. ${stemRowClickHint(mode)}`;
}

/** The one command a plain or Shift click on `stem` sends, or null when the
 * layout cannot drive `stem` (roformer2 DRUMS): such a chip stays inert in both modes. */
export function stemRowClickCommand(
	deck: DeckId,
	mode: StemRowMode,
	shiftKey: boolean,
	stem: StemControl,
	stems: StemRowStems
): StemRowCommand | null {
	if (!stems.available_controls.includes(stem)) return null;
	const ctrl = stems.controls[stem];
	const wantMute = (mode === 'mute' && !shiftKey) || (mode === 'solo' && shiftKey);
	if (wantMute) {
		return { type: 'stem_mute', deck, stem, muted: !ctrl.muted };
	}
	if (mode === 'mute') {
		return { type: 'stem_solo', deck, stem, solo: !ctrl.solo };
	}
	const liveSolos = _liveSolos(stems);
	if (liveSolos.length === 1 && liveSolos[0] === stem) {
		return { type: 'stem_solo', deck, stem, solo: false };
	}
	return { type: 'stem_solo', deck, stem, solo: true, exclusive: true };
}
