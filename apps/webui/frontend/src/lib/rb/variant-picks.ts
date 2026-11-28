/**
 * Runtime dwell transport log and boot hook (issue #15402).
 */
import {
	computeDwellS,
	type TransportTransition,
	type VariantPick,
	type VariantPicksExport
} from './variant-picks-core';

export {
	VARIANT_PICKS_CAP,
	appendVariantPick,
	computeDwellS,
	downloadVariantPicksExport,
	type TransportTransition,
	type VariantPick,
	type VariantPicksExport
} from './variant-picks-core';

const transportLog: TransportTransition[] = [];

export function recordTransportTransition(live: boolean, atMs: number = Date.now()): void {
	const last = transportLog[transportLog.length - 1];
	if (last !== undefined && last.live === live) return;
	transportLog.push({ at: atMs, live });
}

/** Test hook: replace the in-memory transport log. */
export function _setTransportLogForTests(entries: TransportTransition[]): void {
	transportLog.length = 0;
	for (const entry of entries) transportLog.push(entry);
}

export function dwellSeconds(
	id: string,
	picks: VariantPick[],
	currentValues: Record<string, string>,
	nowMs: number = Date.now()
): Record<string, number> {
	return computeDwellS(picks, [...transportLog], currentValues, nowMs)[id] ?? {};
}

export function exportVariantPicks(
	picks: VariantPick[],
	variants: Record<string, string>,
	nowMs: number = Date.now()
): VariantPicksExport {
	return {
		rater: 'maintainer',
		exported_at: new Date(nowMs).toISOString(),
		picks: [...picks],
		dwell_s: computeDwellS(picks, [...transportLog], variants, nowMs)
	};
}

/** `watchLive` is injected (app-init passes `watchLiveTransport`) so this module has no rune deps. */
export function bootVariantPickDwell(
	watchLive: (onChange: (live: boolean) => void) => () => void
): () => void {
	return watchLive((live) => recordTransportTransition(live));
}
