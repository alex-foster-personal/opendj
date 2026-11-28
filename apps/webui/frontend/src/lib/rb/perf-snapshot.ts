/**
 * The bounded perf snapshot a feedback pin carries (#11207, Refs #535).
 *
 * A pin that says "the UI felt laggy" used to arrive with no numbers. This
 * picks the newest deck-load and transport rows out of the perf ring, maps
 * each to the server's closed row shape (never a spread: a ring-only key such
 * as `series` or `id` is a 422 there), and drops the oldest rows until the
 * whole snapshot serialises under `maxBytes`.
 *
 * Pure: the ring and the Hz / memory / surface readings are passed in, so a
 * node unit test can drive it without a browser.
 */

import type { components } from '../api-types';
import type { PerfEvent } from './perf-event-buckets';

/** Below the server's 4096-byte cap so float or encoding drift never 422s. */
export const PERF_SNAPSHOT_MAX_BYTES = 3584;
/** Rows per list; matches the server's PERF_SNAPSHOT_MAX_ROWS. */
export const PERF_SNAPSHOT_MAX_ROWS = 4;
const MESSAGE_MAX_CHARS = 512;
const SURFACE_MAX_CHARS = 256;

export type PerfSnapshot = components['schemas']['PinPerfSnapshot'];
type PerfSnapshotRow = components['schemas']['PinPerfRow'];

export interface PerfSnapshotContext {
	hz: number | null;
	memoryMb: number | null;
	surface: string;
}

function toSnapshotRow(event: PerfEvent): PerfSnapshotRow {
	const row: PerfSnapshotRow = {
		t: event.t,
		kind: event.kind,
		deck: event.deck,
		message: event.message.slice(0, MESSAGE_MAX_CHARS)
	};
	if (event.severity) row.severity = event.severity;
	if (event.stages) row.stages = event.stages;
	if (event.facts) row.facts = event.facts;
	if (event.blocking_stages) row.blocking_stages = event.blocking_stages;
	if (event.labels) row.labels = event.labels;
	return row;
}

function newestOfKind(events: readonly PerfEvent[], prefix: string): PerfSnapshotRow[] {
	const out: PerfSnapshotRow[] = [];
	for (let i = events.length - 1; i >= 0 && out.length < PERF_SNAPSHOT_MAX_ROWS; i--) {
		if (events[i].kind.startsWith(prefix)) out.push(toSnapshotRow(events[i]));
	}
	return out;
}

function byteLength(snapshot: PerfSnapshot): number {
	return new TextEncoder().encode(JSON.stringify(snapshot)).length;
}

/** Drop the oldest row of whichever list holds the older last row. */
function dropOldestRow(deckLoads: PerfSnapshotRow[], transport: PerfSnapshotRow[]): void {
	const lastLoad = deckLoads.at(-1);
	const lastTransport = transport.at(-1);
	if (lastLoad === undefined) transport.pop();
	else if (lastTransport === undefined) deckLoads.pop();
	else if (lastLoad.t <= lastTransport.t) deckLoads.pop();
	else transport.pop();
}

/**
 * Newest deck-load and transport rows (newest first, at most
 * PERF_SNAPSHOT_MAX_ROWS each) plus Hz, memory and surface, never serialising
 * above `maxBytes`.
 */
export function buildPerfSnapshot(
	events: readonly PerfEvent[],
	context: PerfSnapshotContext,
	maxBytes: number = PERF_SNAPSHOT_MAX_BYTES
): PerfSnapshot {
	const deckLoads = newestOfKind(events, 'deck-load');
	const transport = newestOfKind(events, 'transport-schedule');
	const snapshot: PerfSnapshot = {
		deck_loads: deckLoads,
		transport,
		hz: context.hz,
		memory_mb: context.memoryMb,
		surface: context.surface.slice(0, SURFACE_MAX_CHARS)
	};
	while (byteLength(snapshot) > maxBytes && deckLoads.length + transport.length > 0) {
		dropOldestRow(deckLoads, transport);
	}
	while (byteLength(snapshot) > maxBytes && snapshot.surface.length > 1) {
		const over = byteLength(snapshot) - maxBytes;
		snapshot.surface = snapshot.surface.slice(0, Math.max(1, snapshot.surface.length - over));
	}
	return snapshot;
}
