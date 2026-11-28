/**
 * B2BSLO-05 continuity recorder, live half (pure half: `link-continuity.ts`;
 * contract and scorer: apps/b2b_sync/link_continuity.py).
 *
 * Runs only while a B2B Link session runs: link-session.svelte.ts starts it
 * when its poll starts (`startLinkSession` / `resumeLinkSession`) and stops it
 * in `stopLinkSession`. Meanwhile the session store and the drop watch call the
 * `note*` hooks, and audible-gap perf rows arrive through `subscribePerfEvents`.
 * About once a second the queue is POSTed to this page's own engine
 * (`POST /api/v1/link/continuity/samples`); a failed POST keeps its batch for
 * the next flush. Stopping flushes once more (after the in-flight POST when one
 * is running) and KEEPS anything unsent for the next session, so a LEAVE (or
 * Play solo) does not lose the last second.
 *
 * Instrumentation never breaks what it measures: a sample that cannot be built
 * is counted as dropped (reported to the engine) and logged, never thrown into
 * the phase lock or the drop watch. A follower tab (MULTITAB-02) records and
 * posts nothing, like every timer-driven shared writer.
 *
 * Agent reads: `GET /api/v1/link/continuity`, MCP `b2b_continuity`, CLI `opendj link_continuity`.
 */
import { api, unwrap } from '$lib/api/rb-http';
import { ApiError } from '$lib/api/errors';
import { tabWritesHeld } from './link-tab-writes';
import {
	CONTINUITY_FLUSH_MS,
	createContinuityQueue,
	dropSample,
	enqueueSample,
	gapSample,
	isAudibleGap,
	outcomeForStatus,
	phaseSample,
	settleBatch,
	takeBatch,
	tempoSample,
	unloadBatches,
	type ContinuityDropPhase,
	type ContinuityRole,
	type ContinuitySample,
	type ContinuityStamp,
	type ContinuityTempoKind
} from './link-continuity';
import { subscribePerfEvents, type PerfEvent } from '../perf-event-log';

/** Where the page's Link time comes from (link-session.svelte.ts installs it with the session). */
export interface ContinuityClock {
	linkNowUs(): number | null;
	sessionBeatAt(linkUs: number): number | null;
}

/** One id per page load: the engine tells a reload's old and new page apart by it. */
const PAGE_ID = `page-${crypto.randomUUID()}`;

export const linkContinuity = $state({
	running: false,
	pageId: PAGE_ID,
	/** Samples waiting to be sent, including a pending batch. */
	queued: 0,
	/** Samples the engine accepted from this page. */
	accepted: 0,
	/** Drops reported to the engine in accepted batches. */
	droppedReported: 0,
	/** The engine's seq of the last accepted sample, or null before the first. */
	seqHead: null as number | null,
	lastError: null as string | null
});

const _queue = createContinuityQueue();
let _clock: ContinuityClock | null = null;
let _timer: ReturnType<typeof setInterval> | null = null;
let _unsubscribe: (() => void) | null = null;
let _flushing = false;
/** A flush was asked for while one was in flight (e.g. the stop's last flush): run it after. */
let _flushAgain = false;

function _message(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function _publishQueue(): void {
	linkContinuity.queued = _queue.samples.length + (_queue.pending?.samples.length ?? 0);
}

/** The page's Link host time now and the session beat there (nulls without a clock ping or timeline). */
export function continuityStamp(): ContinuityStamp {
	const us = _clock?.linkNowUs() ?? null;
	return {
		t_link_us: us,
		session_beat: us === null || _clock === null ? null : _clock.sessionBeatAt(us)
	};
}

function _record(build: () => ContinuitySample | null): void {
	if (!linkContinuity.running || tabWritesHeld()) return;
	try {
		const sample = build();
		if (sample !== null) enqueueSample(_queue, sample);
	} catch (error) {
		_queue.dropped += 1;
		linkContinuity.lastError = `continuity sample dropped: ${_message(error)}`;
		console.error(`[link-continuity] ${linkContinuity.lastError}`);
	}
	_publishQueue();
}

//------------------------------------------------------------------ hooks

/** One phase-lock measurement of the MASTER deck; `stamp` is the Link time it was measured at. */
export function noteLinkPhase(
	stamp: ContinuityStamp,
	fields: { role: ContinuityRole; lockState: string; deck: number; bpm: number; errorMs: number }
): void {
	_record(() => phaseSample(stamp, fields));
}

export function noteLinkTempo(
	kind: ContinuityTempoKind,
	bpm: number,
	deck: number | null,
	stamp: ContinuityStamp = continuityStamp()
): void {
	_record(() => tempoSample(stamp, kind, bpm, deck));
}

export function noteLinkDrop(fields: {
	from: ContinuityDropPhase;
	to: ContinuityDropPhase;
	dropKind: string | null;
	bpm: number | null;
}): void {
	_record(() => dropSample(continuityStamp(), fields));
}

function _onPerfEvent(event: PerfEvent): void {
	if (!isAudibleGap(event)) return;
	_record(() => gapSample(continuityStamp(), event.kind, event.severity, event.message));
}

//------------------------------------------------------------------ flush

async function _flush(): Promise<void> {
	if (tabWritesHeld()) return;
	if (_flushing) {
		_flushAgain = true;
		return;
	}
	const batch = takeBatch(_queue, PAGE_ID);
	if (batch === null) return;
	_flushing = true;
	try {
		const answer = await unwrap(api.POST('/api/v1/link/continuity/samples', { body: batch }));
		// A pagehide while this POST was in flight handed the batch to its keepalive (and cleared
		// it); a page restored from the back/forward cache must not settle it a second time.
		if (_queue.pending === batch) settleBatch(_queue, 'accepted');
		linkContinuity.accepted += answer.accepted;
		linkContinuity.droppedReported += batch.dropped;
		linkContinuity.seqHead = answer.seq_head;
		linkContinuity.lastError = null;
	} catch (error) {
		const outcome = outcomeForStatus(error instanceof ApiError ? error.status : null);
		if (_queue.pending === batch) settleBatch(_queue, outcome);
		linkContinuity.lastError = `continuity flush ${outcome === 'retry' ? 'failed, retrying' : 'refused, counted as dropped'}: ${_message(error)}`;
		if (outcome === 'refused') console.error(`[link-continuity] ${linkContinuity.lastError}`);
	} finally {
		_flushing = false;
		_publishQueue();
	}
	// Samples queued behind the in-flight POST (the held -> solo sample just before Play solo
	// leaves Link) would otherwise wait for a timer that a stop has already cleared.
	if (_flushAgain) {
		_flushAgain = false;
		await _flush();
	}
}

/**
 * The page is going away (reload, close, navigation): hand everything it holds to the browser as
 * keepalive POSTs, which outlive the page (`unloadBatches`: the pending batch unchanged, so an
 * in-flight copy is stored once, then the queue behind it, within the browser's 64 KiB keepalive
 * budget; whatever does not fit is reported as `dropped`, never lost silently).
 */
function _flushOnPageHide(): void {
	if (!linkContinuity.running || tabWritesHeld()) return;
	for (const batch of unloadBatches(_queue, PAGE_ID)) {
		void api
			.POST('/api/v1/link/continuity/samples', { body: batch, keepalive: true })
			.catch((error: unknown) => {
				// Only reachable if the page lives on (restored from the back/forward cache): its next
				// batch reports these as dropped, so the hole is counted, never silent. Conservative:
				// a body that did land with only its answer lost is counted as a hole too.
				_queue.dropped += batch.samples.length + batch.dropped;
				_publishQueue();
				console.error(
					`[link-continuity] pagehide flush failed, ${batch.samples.length} samples counted as dropped: ${_message(error)}`
				);
			});
	}
	_publishQueue();
}

//-------------------------------------------------------------- lifecycle

/** Start recording and flushing (link-session.svelte.ts, when its session poll starts). */
export function startLinkContinuity(clock: ContinuityClock): void {
	if (linkContinuity.running) stopLinkContinuity();
	_clock = clock;
	_unsubscribe = subscribePerfEvents(_onPerfEvent);
	_timer = setInterval(() => void _flush(), CONTINUITY_FLUSH_MS);
	if (typeof window !== 'undefined') window.addEventListener('pagehide', _flushOnPageHide);
	linkContinuity.running = true;
}

/** Stop recording; one last flush, and anything still unsent waits for the next session. */
export function stopLinkContinuity(): void {
	if (!linkContinuity.running) return;
	if (_timer !== null) clearInterval(_timer);
	_timer = null;
	_unsubscribe?.();
	_unsubscribe = null;
	if (typeof window !== 'undefined') window.removeEventListener('pagehide', _flushOnPageHide);
	linkContinuity.running = false;
	void _flush();
	_clock = null;
}

/** Test seam: one flush, as the timer runs it. */
export async function _flushLinkContinuityForTests(): Promise<void> {
	await _flush();
}

/** Test seam: the pagehide handler, as the browser fires it. */
export function _pageHideLinkContinuityForTests(): void {
	_flushOnPageHide();
}
