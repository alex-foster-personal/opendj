/**
 * Pure variant pick ring helpers (no live-transport / audio-engine deps).
 */

export const VARIANT_PICKS_CAP = 500;

export interface VariantPick {
	id: string;
	from: string;
	to: string;
	at: string;
	any_deck_playing: boolean;
}

export interface TransportTransition {
	at: number;
	live: boolean;
}

export interface VariantPicksExport {
	rater: 'maintainer';
	exported_at: string;
	picks: VariantPick[];
	dwell_s: Record<string, Record<string, number>>;
}

export function appendVariantPick(ring: VariantPick[], entry: VariantPick): VariantPick[] {
	return [...ring, entry].slice(-VARIANT_PICKS_CAP);
}

type TimelineEvent =
	| { kind: 'transport'; at: number; live: boolean }
	| { kind: 'pick'; at: number; id: string; to: string };

function _pickAtMs(pick: VariantPick): number {
	const ms = Date.parse(pick.at);
	if (!Number.isFinite(ms)) {
		throw new Error(`variant pick at is not parseable: ${pick.at}`);
	}
	return ms;
}

/** Start values for the replay: each picked id starts at its earliest pick's `from`. */
function _startValues(
	picks: VariantPick[],
	currentValues: Record<string, string>
): Record<string, string> {
	const out: Record<string, string> = { ...currentValues };
	const earliest = new Map<string, { at: number; from: string }>();
	for (const pick of picks) {
		const at = _pickAtMs(pick);
		const seen = earliest.get(pick.id);
		if (seen === undefined || at < seen.at) earliest.set(pick.id, { at, from: pick.from });
	}
	for (const [id, first] of earliest) out[id] = first.from;
	return out;
}

/**
 * Pure dwell accumulator: seconds per variant id and value while transport is live.
 *
 * `currentValues` are the variant values NOW, as `uiPrefs.variants` holds them. An id
 * with no pick held its current value for the whole window; a picked id starts at its
 * first pick's `from`, so time before a mid-set pick is not credited to the current value.
 */
export function computeDwellS(
	picks: VariantPick[],
	transport: TransportTransition[],
	currentValues: Record<string, string>,
	nowMs: number
): Record<string, Record<string, number>> {
	const dwell: Record<string, Record<string, number>> = {};
	const bump = (id: string, value: string, seconds: number) => {
		if (seconds <= 0) return;
		let byValue = dwell[id];
		if (byValue === undefined) {
			byValue = {};
			dwell[id] = byValue;
		}
		byValue[value] = (byValue[value] ?? 0) + seconds;
	};

	const events: TimelineEvent[] = [
		...transport.map((t) => ({ kind: 'transport' as const, at: t.at, live: t.live })),
		...picks.map((p) => ({
			kind: 'pick' as const,
			at: _pickAtMs(p),
			id: p.id,
			to: p.to
		}))
	];
	events.sort(
		(a, b) => a.at - b.at || (a.kind === 'transport' ? -1 : 1) - (b.kind === 'transport' ? -1 : 1)
	);

	const sessionStart = events.length > 0 ? Math.min(...events.map((e) => e.at)) : nowMs;

	let live = false;
	let currentValue = _startValues(picks, currentValues);
	let t = sessionStart;

	const accumulate = (fromMs: number, toMs: number) => {
		if (!live || toMs <= fromMs) return;
		const seconds = (toMs - fromMs) / 1000;
		for (const id of Object.keys(currentValue)) {
			bump(id, currentValue[id]!, seconds);
		}
	};

	for (const ev of events) {
		if (ev.at > t) {
			accumulate(t, ev.at);
			t = ev.at;
		}
		if (ev.kind === 'transport') live = ev.live;
		else currentValue = { ...currentValue, [ev.id]: ev.to };
	}
	if (nowMs > t) accumulate(t, nowMs);

	return dwell;
}

export function downloadVariantPicksExport(doc: Document, payload: VariantPicksExport): void {
	const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
	const a = doc.createElement('a');
	const stamp = payload.exported_at.replace(/[:.]/g, '-');
	a.href = URL.createObjectURL(blob);
	a.download = `variant-picks-${stamp}.json`;
	a.click();
	URL.revokeObjectURL(a.href);
}
