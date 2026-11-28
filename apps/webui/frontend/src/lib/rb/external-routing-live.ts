/**
 * Issue #10119: the deck map the live graph wired, where it came from (`?extroute=` or the saved
 * Mixer Mode), and the output's channel count. The engine records it at each graph build and
 * clears it on teardown; the I/O panel and the mixer mirror read it here, outside the engine file.
 */
import type { DeckId } from '$lib/rb/deck-slots';

/**
 * The graph build's one routing read: the URL `?extroute=` for this load, else the saved external
 * Mixer Mode map. Re-exported here so the engine takes its routing imports from one module.
 */
export { resolveExternalRouting } from '$lib/rb/mixer-mode';

export interface ExternalRoutingLive {
	routing: ReadonlyMap<DeckId, number> | null;
	source: 'url' | 'saved' | null;
	output_channels: number | null;
	/** Issue #16021: a URL `?djio=` load left the saved external map unwired. */
	yielded_to_djio: boolean;
}

const NONE: ExternalRoutingLive = {
	routing: null,
	source: null,
	output_channels: null,
	yielded_to_djio: false
};
let _live: ExternalRoutingLive = NONE;

/** Record what the graph build wired (null routing when it wired none). */
export function setExternalRoutingLive(live: ExternalRoutingLive): void {
	_live = live;
}

/** Forget the wired map when the graph is torn down. */
export function clearExternalRoutingLive(): void {
	_live = NONE;
}

/** The map the live graph wired, its source, and the output's channel count. */
export function externalRoutingView(): ExternalRoutingLive {
	return _live;
}

/** The live map in the `?extroute=` form the level handoff reads ('' when none is wired). */
export function extrouteQueryFor(routing: ReadonlyMap<DeckId, number> | null): string {
	if (routing === null) return '';
	return `?extroute=${[...routing].map(([deck, left]) => `${deck}:${left}`).join(',')}`;
}
