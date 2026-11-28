/**
 * The ui-mirror's `sampler_unit` section: the classic 4 x 16 sampler unit as the Sampler pad mode
 * shows it (#9991, agent parity).
 *
 * Requirements (mini-PRD):
 *   ✔︎ an agent reads the active bank, the pad page and the master gain without the UI
 *     [if] the pads show bank B slots 9-16 [then] `bank` is 1 and `page` is 1 [else ⛔️]
 *   ✔︎ `pads` lists the eight slots the pads play now, with each one's title (null when empty),
 *     mode and `playing`, the flag a lit pad follows
 *     [if] slot B11 sounds [then] pad 3 of page 1 reads playing true [else ⛔️]
 *   ✔︎ the section is plain JSON: no live store proxies leak into the published document
 * Pure: the store and its phase read are passed in, so node tests load it directly.
 */

import type { BankMode } from './api-sampler-banks';
import { slotAt, slotLabel, type ClassicUnit, type SlotAddress } from './classic-sampler-logic';
import type { SlotPhase } from './sampler-engine-seam';

/** Pads per page; page 0 plays slots 0..7 of the active bank, page 1 slots 8..15. */
export const SAMPLER_PADS_PER_PAGE = 8;

export interface ClassicSamplerMirrorSource {
	unit: ClassicUnit;
	loaded: boolean;
	master_gain_db: number;
	page: 0 | 1;
}

export interface SamplerPadMirror {
	/** 0-based slot in the active bank */
	slot: number;
	/** rekordbox pad label, e.g. `B11` */
	label: string;
	title: string | null;
	mode: BankMode | null;
	playing: boolean;
}

export interface ClassicSamplerMirror {
	loaded: boolean;
	bank: number;
	page: 0 | 1;
	master_gain_db: number;
	pads: SamplerPadMirror[];
}

/** The addresses the eight pads play on `page` of `bank`. */
export function samplerPadAddresses(bank: number, page: 0 | 1): SlotAddress[] {
	return Array.from({ length: SAMPLER_PADS_PER_PAGE }, (_, i) => ({
		bank,
		slot: page * SAMPLER_PADS_PER_PAGE + i
	}));
}

/** Build the section from the store and a phase read (classicSlotPhase in the app). */
export function buildClassicSamplerMirror(
	source: ClassicSamplerMirrorSource,
	phase: (a: SlotAddress) => SlotPhase
): ClassicSamplerMirror {
	const bank = source.unit.active_bank;
	return {
		loaded: source.loaded,
		bank,
		page: source.page,
		master_gain_db: source.master_gain_db,
		pads: samplerPadAddresses(bank, source.page).map((a) => {
			const s = slotAt(source.unit, a);
			return {
				slot: a.slot,
				label: slotLabel(a),
				title: s?.title ?? null,
				mode: s?.mode ?? null,
				playing: s !== null && phase(a) === 'playing'
			};
		})
	};
}
