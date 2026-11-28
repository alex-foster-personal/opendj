/**
 * B2BSLO-05 continuity recorder, pure half (wire format: apps/b2b_sync/link_continuity.py).
 *
 * A bounded queue of samples plus at most ONE pending batch. The live half
 * (`link-continuity.svelte.ts`) takes a batch, POSTs it, and settles it:
 * - accepted: the batch is done.
 * - retry (network, 5xx, 408, 429): the SAME batch (same `batch_id`) is sent
 *   again next flush, so a failed flush never loses it and a lost answer is not
 *   stored twice; new samples queue up behind it.
 * - refused (any other 4xx, a contract bug): the batch is given up and its
 *   samples are counted as dropped, so the engine still learns of the hole.
 * The queue drops its OLDEST sample when full and counts it. Every drop is
 * reported exactly once, in `dropped` of the next batch taken.
 */
import type { components } from '$lib/api-types';
import { GAP_PERF_KINDS } from './link-constants.generated';

export type ContinuityBatch = components['schemas']['ContinuityBatchIn'];
export type ContinuitySample = ContinuityBatch['samples'][number];
export type ContinuityRole = 'on_air' | 'following';
export type ContinuityDropPhase = 'normal' | 'held' | 'solo' | 'restored';
export type ContinuityTempoKind = 'tempo_proposed' | 'tempo_seen' | 'tempo_applied';
export type BatchOutcome = 'accepted' | 'retry' | 'refused';

/** The page's Link host time estimate (us) and the session beat there, either null when unknown. */
export interface ContinuityStamp {
	t_link_us: number | null;
	session_beat: number | null;
}

/** About 80 min of 4 Hz phase samples with the engine unreachable. */
export const CONTINUITY_QUEUE_MAX = 20_000;
/** The wire's `samples` max_length (ContinuityBatchIn). */
export const CONTINUITY_BATCH_MAX = 2000;
export const CONTINUITY_FLUSH_MS = 1000;

export interface ContinuityQueue {
	readonly max: number;
	samples: ContinuitySample[];
	/** Dropped since the last batch was taken: not reported to the engine yet. */
	dropped: number;
	/** The batch in flight or waiting for a retry; no new batch is taken while it exists. */
	pending: ContinuityBatch | null;
}

export function createContinuityQueue(max: number = CONTINUITY_QUEUE_MAX): ContinuityQueue {
	if (!Number.isInteger(max) || max <= 0)
		throw new RangeError(`continuity queue max must be a positive integer, got ${max}`);
	return { max, samples: [], dropped: 0, pending: null };
}

/** Append `sample`; when full, the oldest queued sample is dropped and counted. */
export function enqueueSample(queue: ContinuityQueue, sample: ContinuitySample): void {
	queue.samples.push(sample);
	const over = queue.samples.length - queue.max;
	if (over > 0) {
		queue.samples.splice(0, over);
		queue.dropped += over;
	}
}

/**
 * The batch to POST now: the pending one again (same `batch_id`, so the engine stores a retry
 * whose first POST did arrive only once), else a new one with a fresh id (null when there is
 * nothing to say).
 */
export function takeBatch(
	queue: ContinuityQueue,
	pageId: string,
	newBatchId: () => string = () => crypto.randomUUID()
): ContinuityBatch | null {
	if (queue.pending !== null) return queue.pending;
	if (queue.samples.length === 0 && queue.dropped === 0) return null;
	queue.pending = {
		page_id: pageId,
		batch_id: newBatchId(),
		dropped: queue.dropped,
		samples: queue.samples.splice(0, CONTINUITY_BATCH_MAX)
	};
	queue.dropped = 0;
	return queue.pending;
}

export function settleBatch(queue: ContinuityQueue, outcome: BatchOutcome): void {
	const pending = queue.pending;
	if (pending === null) throw new Error('settleBatch: no batch is pending');
	if (outcome === 'accepted') queue.pending = null;
	else if (outcome === 'refused') {
		queue.dropped += pending.dropped + pending.samples.length;
		queue.pending = null;
	} else if (outcome === 'retry') return;
	else {
		const unhandled: never = outcome;
		throw new Error(`settleBatch: unhandled outcome ${String(unhandled)}`);
	}
}

/** The browser's budget for keepalive request bodies in flight from one page (64 KiB), less margin. */
export const KEEPALIVE_BUDGET_BYTES = 60_000;

function _bytes(batch: ContinuityBatch): number {
	return new TextEncoder().encode(JSON.stringify(batch)).length;
}

/**
 * Everything the page still holds, as keepalive-safe batches for `pagehide`, emptying the queue.
 * The pending batch goes first unchanged (same `batch_id`: if its in-flight copy lands too, it is
 * stored once), then ONE new batch with the queue from its head while the total stays within
 * `maxBytes`. Every sample that does not fit is counted in that batch's `dropped`, so a backlog
 * after an engine outage becomes a reported hole, never a silent one.
 */
export function unloadBatches(
	queue: ContinuityQueue,
	pageId: string,
	maxBytes: number = KEEPALIVE_BUDGET_BYTES,
	newBatchId: () => string = () => crypto.randomUUID()
): ContinuityBatch[] {
	const out: ContinuityBatch[] = [];
	let used = 0;
	let dropped = queue.dropped;
	// Room the second batch needs at minimum (no samples, every queued sample counted dropped): the
	// pending batch is sent only if it fits BESIDE that, so both bodies share one keepalive budget.
	const nextId = newBatchId();
	const needsNext = queue.samples.length > 0 || queue.dropped > 0;
	const reserve = needsNext
		? _bytes({
				page_id: pageId,
				batch_id: nextId,
				dropped:
					dropped +
					queue.samples.length +
					(queue.pending?.samples.length ?? 0) +
					(queue.pending?.dropped ?? 0),
				samples: []
			})
		: 0;
	if (queue.pending !== null) {
		const size = _bytes(queue.pending);
		if (size + reserve <= maxBytes) {
			out.push(queue.pending);
			used += size;
		} else dropped += queue.pending.dropped + queue.pending.samples.length;
		queue.pending = null;
	}
	const next: ContinuityBatch = { page_id: pageId, batch_id: nextId, dropped: 0, samples: [] };
	const base = _bytes({ ...next, dropped: dropped + queue.samples.length });
	let room = maxBytes - used - base;
	let kept = 0;
	for (const sample of queue.samples) {
		const size = new TextEncoder().encode(JSON.stringify(sample)).length + 1;
		if (size > room || kept >= CONTINUITY_BATCH_MAX) break;
		room -= size;
		kept += 1;
	}
	next.samples = queue.samples.slice(0, kept);
	next.dropped = dropped + (queue.samples.length - kept);
	queue.samples = [];
	queue.dropped = 0;
	if (next.samples.length > 0 || next.dropped > 0) out.push(next);
	return out;
}

/** How a failed POST is settled, from its HTTP status (null: no response, a network failure). */
export function outcomeForStatus(status: number | null): BatchOutcome {
	if (status === null || status >= 500 || status === 408 || status === 429) return 'retry';
	if (status >= 400) return 'refused';
	throw new RangeError(`outcomeForStatus: ${status} is not a failure`);
}

//------------------------------------------------------------------ samples

function _finite(name: string, value: number): number {
	if (!Number.isFinite(value))
		throw new RangeError(`continuity sample: ${name} must be finite, got ${value}`);
	return value;
}

/** The wire stamp: integer us, or null for a gap measured before the first clock ping. */
function _stamp(stamp: ContinuityStamp): { t_link_us: number | null; session_beat: number | null } {
	return {
		t_link_us: stamp.t_link_us === null ? null : Math.round(_finite('t_link_us', stamp.t_link_us)),
		session_beat: stamp.session_beat === null ? null : _finite('session_beat', stamp.session_beat)
	};
}

/** Phase, tempo and drop samples need Link time; without it there is nothing to place (null). */
function _timed(stamp: ContinuityStamp): { t_link_us: number; session_beat: number | null } | null {
	const wire = _stamp(stamp);
	return wire.t_link_us === null
		? null
		: { t_link_us: wire.t_link_us, session_beat: wire.session_beat };
}

export function phaseSample(
	stamp: ContinuityStamp,
	fields: { role: ContinuityRole; lockState: string; deck: number; bpm: number; errorMs: number }
): ContinuitySample | null {
	const timed = _timed(stamp);
	if (timed === null) return null;
	return {
		kind: 'phase',
		...timed,
		role: fields.role,
		lock_state: fields.lockState,
		deck: fields.deck,
		bpm: _finite('bpm', fields.bpm),
		error_ms: _finite('error_ms', fields.errorMs)
	};
}

export function tempoSample(
	stamp: ContinuityStamp,
	kind: ContinuityTempoKind,
	bpm: number,
	deck: number | null
): ContinuitySample | null {
	const timed = _timed(stamp);
	if (timed === null) return null;
	return { kind, ...timed, bpm: _finite('bpm', bpm), deck };
}

export function dropSample(
	stamp: ContinuityStamp,
	fields: {
		from: ContinuityDropPhase;
		to: ContinuityDropPhase;
		dropKind: string | null;
		bpm: number | null;
	}
): ContinuitySample | null {
	const timed = _timed(stamp);
	if (timed === null) return null;
	return {
		kind: 'drop',
		...timed,
		phase_from: fields.from,
		phase_to: fields.to,
		drop_kind: fields.dropKind,
		bpm: fields.bpm === null ? null : _finite('bpm', fields.bpm)
	};
}

/** LINKCONST-01: generated from apps/shared/link_constants.json, the one source the engine reads too. */
export { GAP_PERF_KINDS };

/**
 * A perf row the DJ may have HEARD: a gap kind at `error` severity. `error` is the
 * recording sites' own "audible" verdict: silence, dead-output and persistent-dead
 * rows are only ever recorded at `error`, and an `xrun` window is `error` only at
 * or above XRUN_ERROR_RATE late callbacks (xrun-math.ts); an isolated late callback
 * is `warn`, the rate the live invariants already accept on a playing app.
 */
export function isAudibleGap<E extends { kind: string; severity?: string }>(
	event: E
): event is E & { severity: 'error' } {
	return event.severity === 'error' && GAP_PERF_KINDS.includes(event.kind);
}

/** A gap may be unstamped (the scorer counts it against every window). */
export function gapSample(
	stamp: ContinuityStamp,
	perfKind: string,
	severity: string,
	message: string
): ContinuitySample {
	return { kind: 'gap', ..._stamp(stamp), perf_kind: perfKind, severity, message };
}
