/**
 * Live mix edits on the sample edit page (EDGESAMP-16448, owner Thu 19 Nov 2026: "the edits take
 * effect straight away not just after hitting save").
 *
 * Requirements (mini-PRD):
 *   ✔︎ a knob or fader move reaches the playing voice at once, before any save
 *     [if] the low band moves while a save is still pending [then] `apply` ran with the new mix
 *         and `save` has not [else ⛔️]
 *   ✔︎ the save is debounced: one save SAVE_DEBOUNCE_MS after the last move, and at once on close
 *     [if] five moves land 100 ms apart [then] exactly one save runs, with the last mix [else ⛔️]
 *     [if] the page closes 200 ms after a move [then] the save runs on close, not later [else ⛔️]
 *   ✔︎ cancel puts the mix back to how the page opened, in the audio and on disk
 *     [if] a move was already saved and cancel is pressed [then] `apply` and `save` both run with
 *         the opening mix [else ⛔️]
 *     [if] nothing was saved yet [then] cancel applies the opening mix and saves nothing [else ⛔️]
 *   ✔︎ a failed save puts the audio back to the last saved mix (the store already toasts and rolls
 *     the slot back)
 *     [if] `save` rejects [then] `apply` runs with the last saved mix and `current` reads it [else ⛔️]
 * Pure: the component injects apply (store mixSlotLive), save (store updateSlot) and the timers.
 */

import {
	METER_FLOOR_DBFS,
	dbfsFromAmplitude,
	isClipping,
	stepBallistics
} from '$lib/rb/meter-math';
import type { SlotPatch } from './api-sampler';
import type { SamplerSlot, SamplerVector } from './sampler-types';

/** Quiet time after the last move before the mix is saved. */
export const SAVE_DEBOUNCE_MS = 500;

/** What the edit page's channel strip moves: the slot's vector and its level (0..100). */
export interface LiveMix {
	vector: SamplerVector | null;
	level: number;
}

export interface LiveMixPorts {
	/** send the mix to the sounding voice now (no save) */
	apply(mix: LiveMix): void;
	/** persist the mix; rejects when the save failed */
	save(mix: LiveMix): Promise<unknown>;
	setTimeout(fn: () => void, ms: number): unknown;
	clearTimeout(handle: unknown): void;
}

export interface LiveMixSession {
	/** the mix the strip shows and the voice plays */
	readonly current: LiveMix;
	/** true once the mix differs from how the page opened */
	readonly dirty: boolean;
	move(mix: LiveMix): void;
	/** save now when a save is pending (the page closing) */
	flush(): Promise<void>;
	/** back to the opening mix, in the audio and, when anything was saved, on disk */
	cancel(): Promise<void>;
	/** take a mix saved elsewhere (Reset mix's server answer) as current and saved */
	adopt(mix: LiveMix): void;
}

const sameMix = (a: LiveMix, b: LiveMix): boolean =>
	a.level === b.level && JSON.stringify(a.vector) === JSON.stringify(b.vector);

/** One edit page's live mix: apply at once, save once things go quiet, revert on cancel or failure. */
export function createLiveMix(
	opening: LiveMix,
	ports: LiveMixPorts,
	onChange: (mix: LiveMix) => void = () => undefined
): LiveMixSession {
	let current = opening;
	let saved = opening;
	let timer: unknown = null;

	const show = (mix: LiveMix): void => {
		current = mix;
		onChange(mix);
	};
	const disarm = (): void => {
		if (timer !== null) ports.clearTimeout(timer);
		timer = null;
	};
	const persist = async (mix: LiveMix): Promise<void> => {
		if (sameMix(mix, saved)) return;
		const before = saved;
		saved = mix;
		try {
			await ports.save(mix);
		} catch {
			// The store toasted and rolled the slot back; the audio follows it.
			saved = before;
			if (sameMix(current, mix)) {
				show(before);
				ports.apply(before);
			}
		}
	};

	return {
		get current() {
			return current;
		},
		get dirty() {
			return !sameMix(current, opening);
		},
		move(mix) {
			show(mix);
			ports.apply(mix);
			disarm();
			timer = ports.setTimeout(() => {
				timer = null;
				void persist(current);
			}, SAVE_DEBOUNCE_MS);
		},
		async flush() {
			if (timer === null) return;
			disarm();
			await persist(current);
		},
		async cancel() {
			disarm();
			show(opening);
			ports.apply(opening);
			await persist(opening);
		},
		adopt(mix) {
			disarm();
			saved = mix;
			show(mix);
			ports.apply(mix);
		}
	};
}

//----- the slot's patch and its level meter

/** The PATCH a live mix needs: only the parts that differ from the slot as it is now. */
export function liveMixPatch(
	slot: { vector: SamplerVector | null; settings: SamplerSlot['settings'] },
	mix: LiveMix
): SlotPatch {
	const patch: SlotPatch = {};
	if (JSON.stringify(mix.vector) !== JSON.stringify(slot.vector)) patch.vector = mix.vector;
	if (mix.level !== slot.settings.level) patch.settings = { ...slot.settings, level: mix.level };
	return patch;
}

/** The sample meter's step: it reads the voice at most this often (30 Hz). */
export const METER_STEP_MS = 33;

/** What a channel level meter reads each frame (the deck meter tap's shape, meter-tap.ts). */
export interface PeakMeterReading {
	heardDb: number;
	heardClipSeq: number;
}

/**
 * A meter reading from a voice's linear peak (`peak`, null when silent) with the deck meter's PPM
 * ballistics (meter-math), so the edit page meter moves like a mixer channel's.
 */
export function createPeakMeterReader(
	peak: () => number | null,
	nowMs: () => number
): () => PeakMeterReading {
	let db = METER_FLOOR_DBFS;
	let clipSeq = 0;
	let at = nowMs();
	let stepped = false;
	return () => {
		const now = nowMs();
		// 30 Hz is plenty for PPM ballistics; between steps the reading holds, so the meter redraws nothing.
		if (stepped && now - at < METER_STEP_MS) return { heardDb: db, heardClipSeq: clipSeq };
		stepped = true;
		const p = peak();
		const observed =
			p === null ? METER_FLOOR_DBFS : Math.max(METER_FLOOR_DBFS, dbfsFromAmplitude(p));
		db = stepBallistics(db, observed, Math.max(0, now - at) / 1000);
		at = now;
		if (isClipping(observed)) clipSeq += 1;
		return { heardDb: db, heardClipSeq: clipSeq };
	};
}
