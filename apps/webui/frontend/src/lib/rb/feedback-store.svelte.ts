/**
 * Reactive state + API calls for the in-app review/feedback widget.
 *
 * Rune module - .svelte.ts is required for $state; only $state is used (no
 * $derived/$effect) so the node:test harness can bundle it, the same
 * constraint jobs-store.svelte.ts documents.
 *
 * AVAILABILITY IS PROBED, NEVER ASSUMED. The feedback routes shipped after
 * the engine payloads the maintainer already has installed, so this same SPA build can
 * face a daemon with no /api/v1/feedback at all. One hydrate probe decides:
 * 404 marks the surface 'missing' and the chevron renders inert (FB-01);
 * any other failure leaves 'unknown' so the next toggle retries - a daemon
 * that is still booting must not get branded feature-less forever.
 *
 * NO OPTIMISTIC WRITES. Every mutation talks to the daemon and re-renders
 * from the response body. A checkbox that flips before the store confirms it
 * is a mocked success, which is exactly what the house rules ban. The one
 * exception is not a success at all: a comment the backend never received
 * (it was restarting) waits in the outbox, shown as "queued", and is only
 * drawn as a pin once the daemon returns it.
 *
 * Requirements (mini-PRD):
 *   ✔︎ 🎯 hydrateFeedback: one probe; 404 -> missing, success -> ok + all
 *     three surfaces loaded, other failures -> unknown and retriable.
 *     [if] a booting daemon permanently disables the chevron [then ⛔️] broken
 *   ✔︎ 🎯 setTodoDone/chooseTodoOption: PATCH immediately, state re-rendered
 *     from the response. [if] a failed PATCH leaves the box flipped [then ⛔️] broken
 *   ✔︎ 🎯 queueTodoFeedback/queueGeneralFeedback: debounced auto-save
 *     (AUTOSAVE_DEBOUNCE_MS trailing edge); flushFeedbackSaves() forces
 *     pending writes out on pagehide. [if] typed feedback still pending at
 *     pagehide is dropped [then ⛔️] broken
 *   ✔︎ 🎯 addPin: POST the pin, then re-render pins from the response.
 *     [if] a pin renders that the daemon never stored [then ⛔️] broken
 *   ✔︎ 🎯 archivePin: POST, and only then drop it from the canvas.
 *     [if] a pin leaves the canvas that the archive never received [then ⛔️] broken
 *   ✔︎ 🎯 submitFollowOn: POST the dedicated /follow-on endpoint so the
 *     parent reference is server-generated, never client-typed text.
 *     [if] a follow-on pin can lose its parent link [then ⛔️] broken
 *   ✔︎ 🎯 addReply: POST /comments/{id}/replies so a follow-up stays on the
 *     same pin, never a second marker.
 *     [if] a follow-up creates a second pin at a different position [then ⛔️] broken
 *   ✔︎ 🎯 comment outbox (ENGINE-RECONNECT-WEBUI): addPin / addReply /
 *     submitFollowOn that get no answer (fetch TypeError, or HTTP 502/503/504)
 *     are kept in localStorage (OUTBOX_KEY), counted in `queued`, announced in
 *     `notice`, and sent in order when the backend is back (onEngineBack, and
 *     after hydrate). A 4xx on send drops that entry and shows the error.
 *     [if] a comment typed while the backend restarts is lost or fails silently [then ⛔️] broken
 *     [if] a queued comment is drawn as a saved pin before the daemon returns it [then ⛔️] broken
 *   ✔︎ 🎯 refreshPins: discards a snapshot that started before a local
 *     mutation landed, and retires the poll on a 404.
 *     [if] a poll in flight during an archive/add overwrites it with stale
 *     data, or a 404 polls forever [then ⛔️] broken
 */

import type { components } from '../api-types';
import { CommentPinsApi } from '$lib/components/comment-pins/comment-pins-api';
import { API_BASE, ApiError, api, unwrap } from '../api/rb-http';
import {
	describeFleetCorrelation,
	describePinOperatorSummary,
	type CommentSummary
} from './feedback-pin-operator-summary';
import { describePinStatusSummary, makeDebounce, type Debounced, type PinDraft } from './feedback';
import { audioHealthHz } from './audio-health.svelte';
import { readJsHeapMB } from './js-heap-reading';
import { perfSnapshot } from './perf-event-log';
import {
	isNetworkFailure,
	noteEngineUnreachable,
	onEngineBack,
	resetEngineConnectionForTests
} from './engine-connection.svelte';

// Includes the seeder's options_display mode; old server payloads remain modal.
export type FeedbackTodo = components['schemas']['TodoOut'];
export type FeedbackPin = components['schemas']['CommentOut'];
export type FeedbackGeneralNote = components['schemas']['GeneralNoteOut'];

export type FeedbackAvailability = 'unknown' | 'ok' | 'missing';

export const AUTOSAVE_DEBOUNCE_MS = 600;
// Same-tab pin-status polling (issue #914 review, Wed 2 Sep 2026): hydrate
// runs once and never again, so an agent's PATCH while the reviewer keeps
// the app open never appeared until a full page reload. Matches
// usb-tracker.svelte.ts's POLL_MS for a live-but-not-noisy interval.
const PIN_POLL_MS = 5000;

function _commentPinsApi(): CommentPinsApi {
	return new CommentPinsApi({ apiBase: API_BASE });
}

interface FeedbackState {
	availability: FeedbackAvailability;
	todos: FeedbackTodo[];
	pins: FeedbackPin[];
	/** Last GET /comments/summary body (FB-20). Null until one succeeds, and
	 * again once the daemon answers 404 for the route, so the widget keeps the
	 * legacy lifecycle line and its honest "not tracked" stub. */
	pinSummary: CommentSummary | null;
	/** Why the last summary failed for a reason a retry will not fix (see
	 * classifySummaryFailure). While set, `pinSummary` is null and the comment-pin
	 * controls say the summary failed instead of showing unvouched counts. */
	pinSummaryError: string | null;
	general: FeedbackGeneralNote | null;
	panelOpen: boolean;
	placementArmed: boolean;
	/** True while a comment control's hover explainer is open. Pins draw for
	 * that peek without writing the saved visibility preference. */
	pinsPeek: boolean;
	/** One-shot pin-draft handoff for QuickDraw; the widget consumes it. */
	pendingDraft: PinDraft | null;
	/** Last daemon refusal, verbatim; null while everything saves clean. */
	error: string | null;
	/** Comments waiting in the outbox for the backend to come back. */
	queued: number;
	/** Plain-words status of the outbox; null when it is empty. */
	notice: string | null;
}

export const feedbackState: FeedbackState = $state({
	availability: 'unknown',
	todos: [],
	pins: [],
	pinSummary: null,
	pinSummaryError: null,
	general: null,
	panelOpen: false,
	placementArmed: false,
	pinsPeek: false,
	pendingDraft: null,
	error: null,
	queued: 0,
	notice: null
});

const pinPeekSources = new Set<string>();

/** Hover/focus on a comment control (top bar or the bottom-right overlay).
 * Several controls can peek at once; pins stay up until the last one leaves. */
export function setCommentPinPeek(source: string, active: boolean): void {
	if (active) pinPeekSources.add(source);
	else pinPeekSources.delete(source);
	feedbackState.pinsPeek = pinPeekSources.size > 0;
}

/** Focus left a comment control. Ignore moves that stay inside that control,
 * so tabbing from the button onto its visibility checkbox does not hide pins. */
export function endCommentPinPeek(
	source: string,
	event: { relatedTarget: EventTarget | null; currentTarget: EventTarget | null }
): void {
	const next = event.relatedTarget;
	const current = event.currentTarget;
	if (next instanceof Node && current instanceof Node && current.contains(next)) return;
	setCommentPinPeek(source, false);
}

/** Total + breakdown for the comment-pin controls (FB-20): the daemon's operator
 * buckets when it serves /comments/summary, else lifecycle counts from `pins`. */
export function commentPinSummaryTitle(pins: readonly FeedbackPin[]): string {
	if (feedbackState.pinSummaryError !== null) {
		return `Comment pin summary failed: ${feedbackState.pinSummaryError}`;
	}
	const summary = feedbackState.pinSummary;
	return summary ? describePinOperatorSummary(summary.operator) : describePinStatusSummary(pins);
}

/** Hover/focus explainer bullets for the comment-pin controls. */
export function commentPinSummaryBullets(pins: readonly FeedbackPin[]): string[] {
	const bullets = [
		commentPinSummaryTitle(pins),
		'Press M to arm comment placement (or Cmd+Shift+M from a text field).'
	];
	if (feedbackState.pinSummaryError !== null) return bullets;
	const summary = feedbackState.pinSummary;
	if (!summary) {
		bullets.push('Delegated / in-progress / queued are not tracked by the comment API yet.');
	} else {
		const fleet = describeFleetCorrelation(summary.fleet_correlation);
		if (fleet) bullets.push(fleet);
	}
	return bullets;
}

// ----- hydrate ------------------------------------------------------------
let hydrating: Promise<void> | null = null;

export async function hydrateFeedback(): Promise<void> {
	if (feedbackState.availability !== 'unknown') return;
	hydrating ??= _hydrate().finally(() => {
		hydrating = null;
	});
	return hydrating;
}

async function _hydrate(): Promise<void> {
	try {
		const [todos, pins, general] = await Promise.all([
			api.GET('/api/v1/feedback/todos'),
			api.GET('/api/v1/feedback/comments'),
			api.GET('/api/v1/feedback/general')
		]);
		feedbackState.todos = todos.data?.todos ?? [];
		feedbackState.pins = pins.data?.comments ?? [];
		feedbackState.general = general.data ?? null;
		feedbackState.availability = 'ok';
		feedbackState.error = null;
		await _refreshPinSummary();
		void flushFeedbackOutbox();
	} catch (err) {
		if (err instanceof ApiError && err.status === 404) {
			// The daemon answered and does not serve feedback: settled fact.
			feedbackState.availability = 'missing';
			return;
		}
		// Unreachable or 5xx: stay 'unknown' so a later toggle retries.
		_noteUnreachable(err);
		feedbackState.error = err instanceof Error ? err.message : String(err);
	}
}

// ----- panel --------------------------------------------------------------
export function toggleFeedbackPanel(): void {
	if (feedbackState.availability !== 'ok') {
		void hydrateFeedback();
		return;
	}
	feedbackState.panelOpen = !feedbackState.panelOpen;
}

export function armPinPlacement(): void {
	if (feedbackState.availability !== 'ok') return;
	// Markers draw while placement is armed (FeedbackPinLayer), then hide
	// again once the draft opens. Arming must not flip the saved "show
	// comment pins" preference: that stays the checkbox in the comment hover.
	feedbackState.placementArmed = true;
}

export function disarmPinPlacement(): void {
	feedbackState.placementArmed = false;
}

/** Queue a pin draft for FeedbackWidget without arming the placement overlay. */
export function queuePinDraft(draft: PinDraft): boolean {
	if (feedbackState.availability !== 'ok') return false;
	feedbackState.pendingDraft = draft;
	feedbackState.placementArmed = false;
	return true;
}

/** Widget-only: return and clear the queued draft. */
export function takePendingPinDraft(): PinDraft | null {
	const draft = feedbackState.pendingDraft;
	feedbackState.pendingDraft = null;
	return draft;
}

// ----- todos --------------------------------------------------------------
function _upsertTodo(updated: FeedbackTodo): void {
	feedbackState.todos = feedbackState.todos.map((t) => (t.id === updated.id ? updated : t));
}

async function _patchTodo(
	todoId: string,
	body: components['schemas']['TodoPatchIn']
): Promise<void> {
	try {
		const { data } = await api.PATCH('/api/v1/feedback/todos/{todo_id}', {
			params: { path: { todo_id: todoId } },
			body
		});
		if (data) _upsertTodo(data);
		feedbackState.error = null;
	} catch (err) {
		feedbackState.error = err instanceof Error ? err.message : String(err);
	}
}

export function setTodoDone(todoId: string, done: boolean): Promise<void> {
	return _patchTodo(todoId, { done });
}

export function chooseTodoOption(todoId: string, option: string): Promise<void> {
	return _patchTodo(todoId, { chosen_option: option });
}

const todoFeedbackSavers = new Map<string, Debounced<string>>();

export function queueTodoFeedback(todoId: string, text: string): void {
	let saver = todoFeedbackSavers.get(todoId);
	if (saver === undefined) {
		saver = makeDebounce<string>(AUTOSAVE_DEBOUNCE_MS, (value) => {
			void _patchTodo(todoId, { feedback: value });
		});
		todoFeedbackSavers.set(todoId, saver);
	}
	saver.set(text);
}

// ----- general note -------------------------------------------------------
const generalSaver: Debounced<string> = makeDebounce<string>(AUTOSAVE_DEBOUNCE_MS, (text) => {
	void _putGeneral(text);
});

async function _putGeneral(text: string): Promise<void> {
	try {
		const { data } = await api.PUT('/api/v1/feedback/general', {
			body: { text }
		});
		if (data) feedbackState.general = data;
		feedbackState.error = null;
	} catch (err) {
		feedbackState.error = err instanceof Error ? err.message : String(err);
	}
}

export function queueGeneralFeedback(text: string): void {
	generalSaver.set(text);
}

/** Force every pending debounced save out NOW (pagehide, panel close). */
export function flushFeedbackSaves(): void {
	for (const saver of todoFeedbackSavers.values()) saver.flush();
	generalSaver.flush();
}

// ----- pins ---------------------------------------------------------------
// Bumped on every local pin mutation (add/archive/follow-on). refreshPins()
// captures this before its GET and discards the response if it moved, so a
// poll that started before a mutation can never overwrite it with a stale
// snapshot once the mutation's own response has already landed.
let _pinGeneration = 0;

/** Insert `pin`, replacing any existing entry with the same id instead of
 * appending a second copy. A follow-on's own POST response can lose the race
 * with a `refreshPins()` GET that already picked up the same server-created
 * child (issue #914 review, Wed 3 Sep 2026): without this, the keyed pin loop
 * would render the same id twice until the next poll happened to repair it. */
function _upsertPin(pin: FeedbackPin): void {
	const idx = feedbackState.pins.findIndex((p) => p.id === pin.id);
	feedbackState.pins =
		idx === -1
			? [...feedbackState.pins, pin]
			: feedbackState.pins.map((p, i) => (i === idx ? pin : p));
}

/** 'queued': the backend did not answer, the comment waits in the outbox (not a saved pin). */
export async function addPin(
	pin: components['schemas']['CommentCreateIn']
): Promise<FeedbackPin | 'queued' | null> {
	return _createPin(pin, true);
}

/** Attach the bounded perf snapshot (#11207) unless the caller supplied one. */
function _withPerfSnapshot(
	pin: components['schemas']['CommentCreateIn']
): components['schemas']['CommentCreateIn'] {
	if (pin.perf_snapshot) return pin;
	return {
		...pin,
		perf_snapshot: perfSnapshot({
			hz: audioHealthHz(),
			memoryMb: readJsHeapMB(globalThis.performance),
			surface: pin.page
		})
	};
}

async function _createPin(
	pin: components['schemas']['CommentCreateIn'],
	queueWhenUnreachable: boolean
): Promise<FeedbackPin | 'queued' | null> {
	const payload = _withPerfSnapshot(pin);
	try {
		const data = await _commentPinsApi().createComment(payload);
		_notePinMutation();
		_upsertPin(data);
		feedbackState.error = null;
		return data;
	} catch (err) {
		if (queueWhenUnreachable && _queueIfUnreachable(err, { kind: 'create', payload }))
			return 'queued';
		_noteUnreachable(err);
		feedbackState.error = err instanceof Error ? err.message : String(err);
		return null;
	}
}

/**
 * Attach one screenshot to a pin that was just created (issue #1333, part 2
 * of #928). Not folded into `addPin` itself: the common case (no pasted
 * image) must keep going through the plain JSON POST unchanged, and a
 * multipart upload needs the pin's id, which only exists once the create
 * call above has returned.
 */
async function _uploadPinAttachment(
	pinId: string,
	file: File
): Promise<{ ok: true } | { ok: false; message: string }> {
	try {
		const updated = await _commentPinsApi().uploadAttachment(pinId, file);
		_notePinMutation();
		_upsertPin(updated);
		feedbackState.error = null;
		return { ok: true };
	} catch (err) {
		const message = err instanceof Error ? err.message : String(err);
		feedbackState.error = message;
		return { ok: false, message };
	}
}

/**
 * The three distinguishable outcomes of `addPinWithAttachment` (review
 * fixup, PR #1425 P1: the two failure shapes were previously collapsed into
 * one `{ok: false, attachmentError: ""}`, so a caller could not tell "the
 * pin was created but the screenshot failed" from "nothing was created at
 * all" - the bubble hard-coded `saved = true` for both, losing the draft
 * and typed text on a create failure while showing a false success toast).
 */
export type AddPinWithAttachmentResult =
	| { kind: 'created' }
	| { kind: 'created-attachment-failed'; reason: string }
	| { kind: 'create-failed'; reason: string };

/**
 * Create a pin, then attach a pasted screenshot to it in the same save
 * (issue #1333). The pin itself is kept even if the attachment upload fails
 * (a refused screenshot is not a reason to lose the typed text) - but a
 * failure to create the pin at all is reported distinctly, so the caller
 * keeps the draft instead of clearing it.
 */
export async function addPinWithAttachment(
	pin: components['schemas']['CommentCreateIn'],
	file: File
): Promise<AddPinWithAttachmentResult> {
	// Never queued: the screenshot cannot wait in localStorage, so the draft (and
	// its image) stays put for the operator to save again once the backend is back.
	const created = await _createPin(pin, false);
	if (created === null || created === 'queued') {
		return { kind: 'create-failed', reason: feedbackState.error ?? 'unknown error' };
	}
	const uploaded = await _uploadPinAttachment(created.id, file);
	if (!uploaded.ok) return { kind: 'created-attachment-failed', reason: uploaded.message };
	return { kind: 'created' };
}

/**
 * Archive ONE pin (issue #858). The daemon moves it into the archive file
 * with its full history; only once that returns does it leave the canvas -
 * dropping it locally first would hide a pin the archive never received.
 */
export async function archivePin(pinId: string): Promise<boolean> {
	try {
		await _commentPinsApi().archiveComment(pinId);
		_notePinMutation();
		feedbackState.pins = feedbackState.pins.filter((p) => p.id !== pinId);
		feedbackState.error = null;
		return true;
	} catch (err) {
		feedbackState.error = err instanceof Error ? err.message : String(err);
		return false;
	}
}

/**
 * Open a follow-on pin through the dedicated daemon endpoint (issue #914
 * review): the parent reference is generated server-side from the parent's
 * own issue_url/id, so it is never lost to whatever the reviewer typed or
 * deleted in the draft textarea. `text` is the reviewer's own addition,
 * appended after that generated reference; it may be empty.
 */
async function _submitFollowOnPin(
	parentId: string,
	text: string,
	queueWhenUnreachable = false
): Promise<FeedbackPin | 'queued' | null> {
	try {
		const { data } = await api.POST('/api/v1/feedback/comments/{comment_id}/follow-on', {
			params: { path: { comment_id: parentId } },
			body: { text: text === '' ? null : text }
		});
		if (data) {
			_notePinMutation();
			_upsertPin(data);
		}
		feedbackState.error = null;
		return data ?? null;
	} catch (err) {
		if (queueWhenUnreachable && _queueIfUnreachable(err, { kind: 'follow-on', parentId, text }))
			return 'queued';
		_noteUnreachable(err);
		feedbackState.error = err instanceof Error ? err.message : String(err);
		return null;
	}
}

/** True when saved or queued for the backend's return (the draft can be cleared either way). */
export async function submitFollowOn(parentId: string, text: string): Promise<boolean> {
	return (await _submitFollowOnPin(parentId, text, true)) !== null;
}

/**
 * Append a follow-up on the same pin (issue #905). The daemon stores it in
 * `replies` and returns the full pin; only then does the canvas re-render.
 */
export async function addReply(
	pinId: string,
	text: string
): Promise<FeedbackPin | 'queued' | null> {
	try {
		const data = await _commentPinsApi().addReply(pinId, text);
		_notePinMutation();
		_upsertPin(data);
		feedbackState.error = null;
		return data;
	} catch (err) {
		if (_queueIfUnreachable(err, { kind: 'reply', pinId, text })) return 'queued';
		_noteUnreachable(err);
		feedbackState.error = err instanceof Error ? err.message : String(err);
		return null;
	}
}

/**
 * Follow-on twin of `addPinWithAttachment` (PR #1425 P1 review round 3: a
 * screenshot pasted into a follow-on draft was staged in the UI but the
 * follow-on save path returned through `submitFollowOn` alone, so the
 * attachment upload below never ran and the staged File was silently
 * discarded). Same three outcomes, using the new child pin's id - which
 * only exists once the follow-on create call above has returned.
 */
export async function submitFollowOnWithAttachment(
	parentId: string,
	text: string,
	file: File
): Promise<AddPinWithAttachmentResult> {
	const created = await _submitFollowOnPin(parentId, text, false);
	if (created === null || created === 'queued') {
		return { kind: 'create-failed', reason: feedbackState.error ?? 'unknown error' };
	}
	const uploaded = await _uploadPinAttachment(created.id, file);
	if (!uploaded.ok) return { kind: 'created-attachment-failed', reason: uploaded.message };
	return { kind: 'created' };
}

// ----- pin polling (same-tab live refresh, issue #914 review) -------------
let _pinPollTimer: ReturnType<typeof setInterval> | null = null;

let _summarySeq = 0;

/* The summary check loads on the first refresh, off the "/" and /performance
 * bundles (PR #4094). A failed chunk load drops the counts and names a reload
 * as the fix, since a browser keeps a failed module fetch; the next poll still
 * retries. `classifySummaryFailure` decides a request failure: 404 clears, a
 * transient miss keeps the last counts, a persistent error drops them and sets
 * `pinSummaryError`. Only the newest request may write (FB-20). */
type SummaryCheckModule = typeof import('./feedback-pin-summary-check');
let _summaryCheck: Promise<SummaryCheckModule> | null = null;

async function _refreshPinSummary(): Promise<void> {
	const seq = ++_summarySeq;
	let mod: SummaryCheckModule;
	try {
		mod = await (_summaryCheck ??= import('./feedback-pin-summary-check'));
	} catch (err) {
		_summaryCheck = null;
		if (seq !== _summarySeq) return;
		feedbackState.pinSummary = null;
		const why = err instanceof Error ? err.message : String(err);
		feedbackState.pinSummaryError = `summary code failed to load (${why}); reload the page to retry`;
		return;
	}
	try {
		// A stream body: a rejected request is transport; decode fails in the module.
		const stream = await unwrap(
			api.GET('/api/v1/feedback/comments/summary', { parseAs: 'stream' })
		);
		const summary = mod.parseCommentSummary(await mod.decodeSummaryBody(stream));
		if (seq !== _summarySeq) return;
		feedbackState.pinSummary = summary;
		feedbackState.pinSummaryError = null;
	} catch (err) {
		if (seq !== _summarySeq) return;
		const outcome = mod.classifySummaryFailure(err);
		if (outcome.kind === 'transient') return;
		feedbackState.pinSummary = null;
		feedbackState.pinSummaryError = outcome.kind === 'error' ? outcome.message : null;
	}
}

/** After a successful local pin mutation: outrank in-flight polls and refresh the summary now. */
function _notePinMutation(): void {
	_pinGeneration++;
	if (feedbackState.availability === 'ok') void _refreshPinSummary();
}

/** Re-GET pins and re-render. A transient miss leaves the board as it was;
 * the next tick retries, so one bad poll is silent rather than an error. A
 * 404 means the daemon no longer serves feedback at all (an older backend
 * attached mid-session) and retires the watch the same way hydrateFeedback
 * does, rather than polling a missing route forever. */
export async function refreshPins(): Promise<void> {
	if (feedbackState.availability !== 'ok') return;
	const generation = _pinGeneration;
	try {
		const body = await unwrap(api.GET('/api/v1/feedback/comments'));
		// A mutation landed while this GET was in flight: its response is newer
		// than what this GET started from, so applying this snapshot now would
		// roll the board back.
		if (generation === _pinGeneration) feedbackState.pins = body.comments;
	} catch (err) {
		if (err instanceof ApiError && err.status === 404) {
			feedbackState.availability = 'missing';
			return;
		}
		// stays on the last-known board; polling itself never surfaces an error
		return;
	}
	if (generation === _pinGeneration) await _refreshPinSummary();
}

export function startPinWatch(): void {
	if (_pinPollTimer !== null) return;
	_pinPollTimer = setInterval(() => {
		if (feedbackState.availability === 'missing') {
			stopPinWatch();
			return;
		}
		void refreshPins();
	}, PIN_POLL_MS);
}

export function stopPinWatch(): void {
	if (_pinPollTimer !== null) {
		clearInterval(_pinPollTimer);
		_pinPollTimer = null;
	}
}

// ----- comment outbox (ENGINE-RECONNECT-WEBUI) -----------------------------
export const OUTBOX_KEY = 'opendj.feedback.outbox.v1';

export type OutboxWrite =
	| { kind: 'create'; payload: components['schemas']['CommentCreateIn'] }
	| { kind: 'reply'; pinId: string; text: string }
	| { kind: 'follow-on'; parentId: string; text: string };

export type OutboxEntry = OutboxWrite & { id: string; queuedAt: string };

function _failureStatus(err: unknown): number | undefined {
	const status = (err as { status?: unknown } | null)?.status;
	return typeof status === 'number' ? status : undefined;
}

function _isUnreachable(err: unknown): boolean {
	return isNetworkFailure(err, _failureStatus(err));
}

function _noteUnreachable(err: unknown): void {
	if (_isUnreachable(err)) noteEngineUnreachable();
}

/** Throws when storage is unusable: a write that cannot be kept must not look kept. */
export function readOutbox(): OutboxEntry[] {
	const raw = globalThis.localStorage.getItem(OUTBOX_KEY);
	if (raw === null) return [];
	const parsed: unknown = JSON.parse(raw);
	if (!Array.isArray(parsed)) throw new Error(`${OUTBOX_KEY} is not a list`);
	return parsed as OutboxEntry[];
}

function _writeOutbox(entries: OutboxEntry[]): void {
	if (entries.length === 0) globalThis.localStorage.removeItem(OUTBOX_KEY);
	else globalThis.localStorage.setItem(OUTBOX_KEY, JSON.stringify(entries));
	_publishOutbox(entries.length);
}

function _publishOutbox(count: number): void {
	feedbackState.queued = count;
	feedbackState.notice =
		count === 0
			? null
			: `Backend not answering. ${count} comment${count === 1 ? '' : 's'} kept on this computer, sent when it is back.`;
}

function _queueIfUnreachable(err: unknown, write: OutboxWrite): boolean {
	if (!_isUnreachable(err)) return false;
	try {
		const entry: OutboxEntry = {
			...write,
			id: globalThis.crypto.randomUUID(),
			queuedAt: new Date().toISOString()
		};
		_writeOutbox([...readOutbox(), entry]);
	} catch (storageErr) {
		// Could not keep it: report the original failure, never a false "queued".
		console.error('[feedback-outbox] could not queue the comment', storageErr);
		return false;
	}
	feedbackState.error = null;
	noteEngineUnreachable();
	return true;
}

async function _sendOutboxEntry(entry: OutboxEntry): Promise<FeedbackPin | null> {
	switch (entry.kind) {
		case 'create':
			return _commentPinsApi().createComment(entry.payload);
		case 'reply':
			return _commentPinsApi().addReply(entry.pinId, entry.text);
		case 'follow-on': {
			const { data } = await api.POST('/api/v1/feedback/comments/{comment_id}/follow-on', {
				params: { path: { comment_id: entry.parentId } },
				body: { text: entry.text === '' ? null : entry.text }
			});
			return data ?? null;
		}
		default: {
			const _exhaustive: never = entry;
			throw new Error(`Unhandled outbox entry: ${JSON.stringify(_exhaustive)}`);
		}
	}
}

let flushing: Promise<void> | null = null;

/** Send queued comments in order. Stops at the first one the backend does not answer. */
export function flushFeedbackOutbox(): Promise<void> {
	flushing ??= _flush().finally(() => {
		flushing = null;
	});
	return flushing;
}

async function _flush(): Promise<void> {
	let entries: OutboxEntry[];
	try {
		entries = readOutbox();
	} catch (err) {
		feedbackState.error = `comment outbox unreadable: ${err instanceof Error ? err.message : String(err)}`;
		return;
	}
	_publishOutbox(entries.length);
	while (entries.length > 0) {
		const [entry] = entries;
		if (entry === undefined) break;
		try {
			const pin = await _sendOutboxEntry(entry);
			if (pin !== null) {
				_notePinMutation();
				_upsertPin(pin);
			}
		} catch (err) {
			if (_isUnreachable(err)) {
				noteEngineUnreachable();
				return;
			}
			feedbackState.error = `queued comment was refused and dropped: ${err instanceof Error ? err.message : String(err)}`;
		}
		entries = entries.slice(1);
		_writeOutbox(entries);
	}
}

function _flushWhenBack(): void {
	void flushFeedbackOutbox();
}

/** Tests only: drop the outbox state and this bundle's reconnect probe. */
export function resetFeedbackOutboxForTests(): void {
	flushing = null;
	_publishOutbox(0);
	resetEngineConnectionForTests();
	onEngineBack(_flushWhenBack);
}

onEngineBack(_flushWhenBack);
