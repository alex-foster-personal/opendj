/**
 * The Set notes store: the pad (SETNOTE-6340), the note on it (SETNOTE-6340c) and
 * every HTTP call the feature makes, in one module so the feature adds one
 * importer of the API client (the quality ratchet's fan-in gate).
 *
 * The pad's own state - open, scope, geometry, dark paper - lives in localStorage so a
 * reload restores it before any request and an unsaved draft keeps its place.
 * The note lives in state.db behind GET/PUT /api/v1/set-notes/{scope}. A
 * scope with no saved note loads as an empty draft at rev 0 and is only
 * created by the first real edit, so opening the pad writes nothing.
 */
import { api, ApiError, getTrack, unwrap, type Track } from '$lib/api';
import type { components } from '$lib/api-types';
import { nextScope, type OpenedScope } from './scope-follow';

export type { Track };

export type SetNoteWire = components['schemas']['SetNoteOut'];
export type SetNotePut = components['schemas']['SetNotePutIn'];
export type SetNotesPadWire = components['schemas']['SetNotesPadOut'];
export type TrackHit = { stable_id: string; title: string | null; artist: string | null };
export type PlaylistScope = { playlist_id: string; name: string };

export const SCRATCH_SCOPE = 'scratch';
export const MIN_PAD_W = 220;
export const MIN_PAD_H = 160;
const SAVE_DEBOUNCE_MS = 600;
const UI_STORAGE_KEY = 'opendj.set-notes.ui';
const DRAFT_STORAGE_KEY = 'opendj.set-notes.draft';
const PAD_REPORT_DEBOUNCE_MS = 250;
/** The id a `set_notes` change carries when an agent changed the pad itself (SETNOTE-16252). */
export const PAD_EVENT_ID = '@pad';

export type SetNotesPersistenceError = {
	operation: string;
	message: string;
};

export type SetNoteRecovery = {
	scope: string;
	/** The text rejected by the stale-revision PUT, or the edits made while it was pending. */
	body: string;
	/** The exact body sent by the rejected PUT, retained separately from `body`. */
	rejectedBody: string;
	baseRev: number;
	/** The authoritative server copy, available once the conflict reload succeeds. */
	serverBody?: string;
};

export type SetNotesPadCommand =
	{ type: 'set-notes-pad-open'; open: boolean } | { type: 'set-notes-dark-paper'; dark: boolean };

export interface PadUi {
	open: boolean;
	scope: string;
	x: number;
	y: number;
	w: number;
	h: number;
	dark: boolean;
	/** The pad stays on Scratch whatever playlist opens (SETNOTE-6340h). */
	pinnedScratch: boolean;
	/** The playlist scope the pad last followed, so a hand-picked scope survives a reload. */
	followed: string | null;
}
type Geometry = Partial<Pick<PadUi, 'x' | 'y' | 'w' | 'h'>>;

const DEFAULT_UI: PadUi = {
	open: false,
	scope: SCRATCH_SCOPE,
	x: 96,
	y: 96,
	w: 340,
	h: 380,
	dark: false,
	pinnedScratch: false,
	followed: null
};

// ----- pad state (localStorage) ---------------------------------------------

function _storage(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch (error) {
		_recordPersistenceError('storage', error);
		return null;
	}
}

let _persistenceError: SetNotesPersistenceError | null = null;
let _publishPersistenceError: ((error: SetNotesPersistenceError | null) => void) | null = null;

function _recordPersistenceError(operation: string, error: unknown): void {
	const message = _message(error);
	const entry = { operation, message };
	_persistenceError = entry;
	_publishPersistenceError?.(entry);
}

function _clearPersistenceError(operation: string): void {
	if (_persistenceError?.operation !== operation) return;
	_persistenceError = null;
	_publishPersistenceError?.(null);
}

function _num(v: unknown, d: number): number {
	return typeof v === 'number' && Number.isFinite(v) ? v : d;
}

function _readUi(): PadUi {
	const storage = _storage();
	if (storage === null) return { ...DEFAULT_UI };
	try {
		const raw = storage.getItem(UI_STORAGE_KEY);
		if (raw === null) return { ...DEFAULT_UI };
		const parsed: unknown = JSON.parse(raw);
		if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
			throw new Error('saved pad state must be a JSON object');
		}
		const value = parsed as Record<string, unknown>;
		for (const key of ['open', 'dark', 'pinnedScratch'] as const) {
			if (key in value && typeof value[key] !== 'boolean')
				throw new Error(`${key} must be a boolean`);
		}
		if ('scope' in value && (typeof value.scope !== 'string' || value.scope.length === 0)) {
			throw new Error('scope must be a non-empty string');
		}
		if (
			'followed' in value &&
			value.followed !== null &&
			(typeof value.followed !== 'string' || value.followed.length === 0)
		) {
			throw new Error('followed must be null or a non-empty string');
		}
		for (const key of ['x', 'y', 'w', 'h'] as const) {
			if (key in value && (typeof value[key] !== 'number' || !Number.isFinite(value[key]))) {
				throw new Error(`${key} must be finite`);
			}
		}
		_clearPersistenceError('read-ui');
		return {
			open: value.open === true,
			scope: typeof value.scope === 'string' && value.scope ? value.scope : SCRATCH_SCOPE,
			x: _num(value.x, DEFAULT_UI.x),
			y: _num(value.y, DEFAULT_UI.y),
			w: _num(value.w, DEFAULT_UI.w),
			h: _num(value.h, DEFAULT_UI.h),
			dark: value.dark === true,
			pinnedScratch: value.pinnedScratch === true,
			followed: typeof value.followed === 'string' ? value.followed : null
		};
	} catch (error) {
		_recordPersistenceError('read-ui', error);
		return { ...DEFAULT_UI };
	}
}

export const padUi: PadUi = $state(_readUi());

function _persistUi(): boolean {
	const storage = _storage();
	if (storage === null) {
		_reportPadSoon();
		return false;
	}
	{
		try {
			storage.setItem(UI_STORAGE_KEY, JSON.stringify(padUi));
			_clearPersistenceError('write-ui');
			_reportPadSoon();
			return true;
		} catch (error) {
			_recordPersistenceError('write-ui', error);
		}
	}
	_reportPadSoon();
	return false;
}

// ----- pad on screen, over HTTP (SETNOTE-16252) ---------------------------------
// The window reports what the pad shows to PUT /api/v1/set-notes-pad (source ui) so an
// agent can read it, and applies what an agent PUT there (source agent) when the engine
// announces a `set_notes` change for PAD_EVENT_ID. Every pad action has that one call.

let _padReportTimer: ReturnType<typeof setTimeout> | null = null;

function _reportPadSoon(): void {
	if (_padReportTimer !== null) clearTimeout(_padReportTimer);
	_padReportTimer = setTimeout(() => {
		_padReportTimer = null;
		void reportSetNotesPad();
	}, PAD_REPORT_DEBOUNCE_MS);
}

/** Tell the engine what the pad shows now; a failure is logged, never shown over the decks. */
export async function reportSetNotesPad(): Promise<void> {
	const { open, scope, dark } = padUi;
	const [x, y, w, h] = [padUi.x, padUi.y, padUi.w, padUi.h].map(Math.round);
	try {
		await unwrap(
			api.PUT('/api/v1/set-notes-pad', { body: { open, scope, x, y, w, h, dark, source: 'ui' } })
		);
	} catch (error) {
		console.error('Set notes: could not report the pad to the engine', error);
	}
}

/**
 * An agent changed the pad: read what it asked for and apply it - scope first (its note
 * brings its own saved size), then the asked size and place, then open or closed.
 * Opening never moves focus, so a playing deck keeps the keyboard.
 */
export async function applySetNotesPadRequest(): Promise<void> {
	const want: SetNotesPadWire = await unwrap(api.GET('/api/v1/set-notes-pad'));
	if (want.scope !== padUi.scope && !(await loadSetNote(want.scope))) return;
	const geometry: Geometry = {};
	for (const k of ['x', 'y', 'w', 'h'] as const) {
		const v = want[k];
		if (v !== null && v !== Math.round(padUi[k])) geometry[k] = v;
	}
	if (Object.keys(geometry).length > 0) moveSetNotesPad(geometry);
	await applySetNotesPadCommand({ type: 'set-notes-dark-paper', dark: want.dark });
	await applySetNotesPadCommand({ type: 'set-notes-pad-open', open: want.open });
}

function _setSetNotesOpen(open: boolean): boolean {
	padUi.open = open;
	return _persistUi();
}

export function toggleSetNotes(): void {
	void applySetNotesPadCommand({ type: 'set-notes-pad-open', open: !padUi.open }).catch((error) => {
		setNote.error = _message(error);
	});
}

export function toggleSetNotesDark(): void {
	void applySetNotesPadCommand({ type: 'set-notes-dark-paper', dark: !padUi.dark }).catch(
		(error) => {
			setNote.error = _message(error);
		}
	);
}

function _setSetNotesDark(dark: boolean): boolean {
	padUi.dark = dark;
	return _persistUi();
}

/** Compatibility wrapper for the lazy-import failure path and existing tests. */
export function setSetNotesOpen(open: boolean): boolean {
	return _setSetNotesOpen(open);
}

/** Compatibility wrapper for callers that need the synchronous persistence result. */
export function setSetNotesDark(dark: boolean): boolean {
	return _setSetNotesDark(dark);
}

/** The typed command path used by the desktop shell and agent-facing shell controls. */
export async function applySetNotesPadCommand(
	command: SetNotesPadCommand
): Promise<Pick<PadUi, 'open' | 'dark'>> {
	const persisted =
		command.type === 'set-notes-pad-open'
			? _setSetNotesOpen(command.open)
			: _setSetNotesDark(command.dark);
	if (!persisted) throw new Error('Set notes pad state could not be persisted.');
	return { open: padUi.open, dark: padUi.dark };
}

// ----- HTTP -------------------------------------------------------------------

function _isStatus(error: unknown, status: number): error is ApiError {
	return error instanceof ApiError && error.status === status;
}

/** The saved note, or null when the scope has none yet (404). */
async function _getNote(scope: string): Promise<SetNoteWire | null> {
	try {
		return await unwrap(api.GET('/api/v1/set-notes/{scope}', { params: { path: { scope } } }));
	} catch (error) {
		if (_isStatus(error, 404)) return null;
		throw error;
	}
}

function _putNote(scope: string, body: SetNotePut): Promise<SetNoteWire> {
	return unwrap(api.PUT('/api/v1/set-notes/{scope}', { params: { path: { scope } }, body }));
}

/** On a 409 stale_rev, the rev the server holds now; otherwise undefined. */
function _staleRevOf(error: unknown): number | null | undefined {
	if (!_isStatus(error, 409)) return undefined;
	const detail = (error.body as { detail?: { current_rev?: unknown } } | null)?.detail;
	return typeof detail?.current_rev === 'number' ? detail.current_rev : null;
}

export async function searchTracks(q: string, limit: number): Promise<TrackHit[]> {
	const data = await unwrap(api.GET('/api/v1/search', { params: { query: { q, limit } } }));
	return data.items;
}

export function listPlaylistScopes(): Promise<PlaylistScope[]> {
	return unwrap(api.GET('/api/v1/playlists'));
}

const _tracks = new Map<string, Promise<Track | null>>();

/** The library's track, or null on a real 404; any other failure throws and
 * is not remembered. Once per id per session, through getTrack, which routes
 * a USB stick id to the stick's own endpoint. */
export function lookupTrack(stableId: string): Promise<Track | null> {
	let found = _tracks.get(stableId);
	if (found === undefined) {
		found = getTrack(stableId).then(
			({ track }) => track,
			(error: unknown) => {
				if (_isStatus(error, 404)) return null;
				_tracks.delete(stableId);
				throw error;
			}
		);
		_tracks.set(stableId, found);
	}
	return found;
}

export async function trackExists(stableId: string): Promise<boolean> {
	return (await lookupTrack(stableId)) !== null;
}

// ----- note sync (debounced, serialized saves) ---------------------------------

export const setNote = $state({
	body: '',
	rev: 0,
	updatedAt: null as string | null,
	/** Scope that owns the body, even while a retryable load is unresolved. */
	bodyScope: null as string | null,
	loadedScope: null as string | null,
	loading: false,
	/** Scope currently being fetched; it remains set when that fetch fails for retry. */
	requestedScope: null as string | null,
	saving: false,
	/** Edited since the last successful save (the debounce or a failed save). */
	dirty: false,
	error: null as string | null,
	persistenceError: _persistenceError as SetNotesPersistenceError | null,
	recovery: null as SetNoteRecovery | null
});

_publishPersistenceError = (error) => {
	setNote.persistenceError = error;
};

let _saveTimer: ReturnType<typeof setTimeout> | null = null;
let _inFlight: Promise<void> | null = null;
let _editVersion = 0;

function _message(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function _applyNote(data: SetNoteWire | null): void {
	setNote.body = data?.body_md ?? '';
	setNote.rev = data?.rev ?? 0;
	setNote.updatedAt = data?.updated_at ?? null;
	setNote.bodyScope = data?.scope ?? padUi.scope;
	if (!data) return;
	for (const k of ['x', 'y', 'w', 'h'] as const) if (data[k] !== null) padUi[k] = data[k];
}

// ----- unsaved draft (localStorage, written on pagehide) ----------------------

interface StoredDraft {
	version?: 2;
	kind?: 'draft' | 'recovery';
	scope: string;
	body: string;
	rejectedBody?: string;
	baseRev?: number;
	serverBody?: string;
	savedAtMs: number;
}

function _readDraft(): StoredDraft | null {
	const storage = _storage();
	if (storage === null) return null;
	try {
		const raw = storage.getItem(DRAFT_STORAGE_KEY);
		if (raw === null) return null;
		const parsed: unknown = JSON.parse(raw);
		if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
			throw new Error('saved draft must be a JSON object');
		}
		const value = parsed as Partial<StoredDraft>;
		if (
			typeof value.scope !== 'string' ||
			typeof value.body !== 'string' ||
			typeof value.savedAtMs !== 'number' ||
			!Number.isFinite(value.savedAtMs) ||
			(value.kind !== undefined && value.kind !== 'draft' && value.kind !== 'recovery') ||
			(value.version !== undefined && value.version !== 2)
		) {
			throw new Error('saved draft has an invalid shape');
		}
		if (
			value.kind === 'recovery' &&
			(typeof value.rejectedBody !== 'string' ||
				typeof value.baseRev !== 'number' ||
				!Number.isFinite(value.baseRev) ||
				(value.serverBody !== undefined && typeof value.serverBody !== 'string'))
		) {
			throw new Error('saved recovery has an invalid shape');
		}
		_clearPersistenceError('read-draft');
		return {
			scope: value.scope,
			body: value.body,
			savedAtMs: value.savedAtMs,
			...(value.version !== undefined ? { version: value.version } : {}),
			...(value.kind !== undefined ? { kind: value.kind } : {}),
			...(value.rejectedBody !== undefined ? { rejectedBody: value.rejectedBody } : {}),
			...(value.baseRev !== undefined ? { baseRev: value.baseRev } : {}),
			...(value.serverBody !== undefined ? { serverBody: value.serverBody } : {})
		};
	} catch (error) {
		_recordPersistenceError('read-draft', error);
		return null;
	}
}

function _clearDraft(scope: string): void {
	if (_readDraft()?.scope !== scope) return;
	const storage = _storage();
	if (storage === null) return;
	try {
		storage.removeItem(DRAFT_STORAGE_KEY);
		_clearPersistenceError('remove-draft');
	} catch (error) {
		_recordPersistenceError('remove-draft', error);
	}
}

/** SETNOTE-9951: keep a dirty draft in localStorage (the pad's pagehide handler), so a reload does not drop it. */
export function persistSetNoteDraft(): void {
	if (!setNote.dirty && setNote.recovery === null) return;
	const scope = setNote.bodyScope ?? padUi.scope;
	if (!scope) return;
	const draft: StoredDraft = setNote.recovery
		? {
				version: 2,
				kind: 'recovery',
				scope: setNote.recovery.scope,
				body: setNote.recovery.body,
				rejectedBody: setNote.recovery.rejectedBody,
				baseRev: setNote.recovery.baseRev,
				...(setNote.recovery.serverBody !== undefined
					? { serverBody: setNote.recovery.serverBody }
					: {}),
				savedAtMs: Date.now()
			}
		: { scope, body: setNote.body, savedAtMs: Date.now() };
	const storage = _storage();
	if (storage === null) return;
	try {
		storage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(draft));
		_clearPersistenceError('write-draft');
	} catch (error) {
		_recordPersistenceError('write-draft', error);
	}
}

/** The kept draft for this scope when the server copy is older than it, else null. */
function _draftNewerThan(scope: string, data: SetNoteWire | null): StoredDraft | null {
	const draft = _readDraft();
	if (draft === null || draft.scope !== scope) return null;
	if (draft.kind === 'recovery') return draft;
	const serverMs = data?.updated_at ? Date.parse(data.updated_at) : Number.NEGATIVE_INFINITY;
	if (!(serverMs < draft.savedAtMs) || draft.body === (data?.body_md ?? '')) {
		_clearDraft(scope);
		return null;
	}
	return draft;
}

let _loadGeneration = 0;

async function _fetchNote(scope: string, preserveLocalBody: boolean): Promise<boolean> {
	const generation = ++_loadGeneration;
	const localBody = setNote.body;
	const existingRecovery = setNote.recovery?.scope === scope ? { ...setNote.recovery } : null;
	setNote.requestedScope = scope;
	setNote.loadedScope = null;
	setNote.loading = true;
	setNote.error = null;
	try {
		const data = await _getNote(scope);
		if (generation !== _loadGeneration || padUi.scope !== scope) return false;
		_applyNote(data);
		setNote.loadedScope = scope;
		setNote.requestedScope = null;
		setNote.recovery = existingRecovery;
		setNote.dirty = false;
		const draft = _draftNewerThan(scope, data);
		if (preserveLocalBody) {
			setNote.recovery = {
				scope,
				body: localBody,
				rejectedBody: localBody,
				baseRev: data?.rev ?? 0,
				serverBody: data?.body_md ?? ''
			};
			setNote.error =
				'This local draft was not based on a loaded note. Choose whether to use or discard it.';
		} else if (existingRecovery !== null) {
			existingRecovery.serverBody = data?.body_md ?? '';
			setNote.recovery = existingRecovery;
			setNote.error = 'This note was changed elsewhere. Your draft is kept for explicit recovery.';
		} else if (draft?.kind === 'recovery') {
			setNote.recovery = {
				scope,
				body: draft.body,
				rejectedBody: draft.rejectedBody ?? draft.body,
				baseRev: draft.baseRev ?? data?.rev ?? 0,
				serverBody: draft.serverBody ?? data?.body_md ?? ''
			};
			setNote.error =
				'This note has an unsaved conflict draft. Choose whether to use or discard it.';
		} else if (draft !== null) {
			setNote.body = draft.body;
			setNote.bodyScope = scope;
			_markDirty();
		}
		return true;
	} catch (error) {
		if (generation !== _loadGeneration || padUi.scope !== scope) return false;
		// Never an empty draft: the scope stays unloaded, so nothing can save over the real note.
		setNote.loadedScope = null;
		setNote.error = `Could not load note: ${_message(error)}`;
		return false;
	} finally {
		if (generation === _loadGeneration && padUi.scope === scope) {
			setNote.loading = false;
		}
	}
}

async function _save(): Promise<void> {
	const scope = setNote.bodyScope;
	if (
		!setNote.dirty ||
		scope === null ||
		setNote.loadedScope !== scope ||
		padUi.scope !== scope ||
		setNote.recovery !== null
	)
		return;
	const body = setNote.body;
	const baseRev = setNote.rev;
	setNote.dirty = false;
	// An untouched empty draft is not a note: moving the pad must not create one.
	if (baseRev === 0 && body === '') return;
	setNote.saving = true;
	try {
		const data = await _putNote(scope, {
			body_md: body,
			x: Math.round(padUi.x),
			y: Math.round(padUi.y),
			w: Math.round(padUi.w),
			h: Math.round(padUi.h),
			visible: padUi.open,
			base_rev: baseRev
		});
		if (padUi.scope === scope && setNote.bodyScope === scope) {
			setNote.rev = data.rev;
			setNote.updatedAt = data.updated_at;
			if (!setNote.dirty && setNote.recovery === null) {
				setNote.error = null;
				_clearDraft(scope);
			}
		}
	} catch (error) {
		const current = _staleRevOf(error);
		if (current !== undefined) {
			// Keep the rejected text as explicit recovery. Never concatenate it into the
			// authoritative note or schedule an automatic retry.
			const currentBody = setNote.bodyScope === scope ? setNote.body : body;
			setNote.dirty = false;
			if (setNote.bodyScope !== scope) return;
			setNote.recovery = {
				scope,
				body: currentBody,
				rejectedBody: body,
				baseRev: baseRev
			};
			setNote.loadedScope = null;
			setNote.requestedScope = scope;
			if (_saveTimer !== null) {
				clearTimeout(_saveTimer);
				_saveTimer = null;
			}
			try {
				const server = await _getNote(scope);
				if (padUi.scope !== scope) return;
				_applyNote(server);
				setNote.loadedScope = scope;
				setNote.requestedScope = null;
				if (setNote.recovery !== null) setNote.recovery.serverBody = server?.body_md ?? '';
				setNote.error = `This note was changed elsewhere (now rev ${server?.rev ?? current ?? '?'}). Your draft is kept for explicit recovery.`;
			} catch (fetchError) {
				setNote.loadedScope = null;
				setNote.requestedScope = null;
				setNote.error = `This note was changed elsewhere, and reading it failed: ${_message(fetchError)}. Your text is kept here, unsaved.`;
			}
			return;
		}
		// Left dirty, not retried on a timer: the next edit or flush tries again.
		setNote.dirty = true;
		setNote.error = `Could not save note: ${_message(error)}`;
	} finally {
		setNote.saving = false;
	}
}

function _runSave(): Promise<void> {
	if (_inFlight === null) {
		_inFlight = _save().finally(() => {
			_inFlight = null;
		});
		return _inFlight;
	}
	// A save already in flight carries the old rev. The flush loop decides whether
	// edits made during it need a second PUT; failed saves are never retried here.
	return _inFlight;
}

function _markDirty(): void {
	setNote.dirty = true;
	if (setNote.recovery !== null) return;
	if (_saveTimer !== null) clearTimeout(_saveTimer);
	_saveTimer = setTimeout(() => {
		_saveTimer = null;
		void _runSave();
	}, SAVE_DEBOUNCE_MS);
}

/** Save now instead of waiting out the debounce (scope switch, unmount). */
export async function flushSetNote(): Promise<void> {
	if (_saveTimer !== null) {
		clearTimeout(_saveTimer);
		_saveTimer = null;
	}
	let attemptedVersion = -1;
	while (setNote.dirty || _inFlight !== null) {
		const version = _editVersion;
		await _runSave();
		if (setNote.recovery !== null || !setNote.dirty || _editVersion === version) return;
		if (attemptedVersion === version) return;
		attemptedVersion = version;
	}
}

/**
 * SETNOTE-9951: send a pending debounced save now and resolve when its PUT
 * settles (a no-op when nothing is pending). Rejects when the draft is still
 * unsaved afterwards, so the quit gate reports it instead of quitting silently.
 */
export async function flushPendingNote(): Promise<void> {
	await flushSetNote();
	if (setNote.recovery !== null) {
		throw new Error(setNote.error ?? 'Resolve the set note conflict before quitting.');
	}
	if (setNote.dirty) {
		throw new Error(setNote.error ?? 'Could not save the set note.');
	}
}

/** Switch to a scope; refuses (false) while the current draft could not be saved, so it is never replaced. */
export async function loadSetNote(scope: string): Promise<boolean> {
	const retryRecovery =
		setNote.recovery?.scope === scope && setNote.loadedScope === null && padUi.scope === scope;
	const preserveUnloadedDraft =
		setNote.dirty &&
		setNote.loadedScope === null &&
		setNote.bodyScope === scope &&
		padUi.scope === scope;
	if (!retryRecovery) await flushSetNote();
	if ((!retryRecovery && setNote.recovery !== null) || (!preserveUnloadedDraft && setNote.dirty)) {
		setNote.error ??= 'Could not save this note, so it stays open here.';
		return false;
	}
	padUi.scope = scope;
	_persistUi();
	return _fetchNote(scope, preserveUnloadedDraft);
}

/**
 * Another writer (OJ, an agent, another window) saved one of `ids`: show it in the pad when it
 * is the shown scope and the owner has nothing unsaved; unsaved typing is never replaced.
 */
export async function reloadSetNoteIfClean(ids: readonly string[]): Promise<void> {
	const scope = padUi.scope;
	const busy = setNote.dirty || setNote.saving || _inFlight !== null;
	if (!ids.includes(scope) || busy || setNote.loadedScope !== scope) return;
	const data = await _getNote(scope);
	if (padUi.scope !== scope || setNote.dirty || data === null || data.rev === setNote.rev) return;
	_applyNote(data);
}

/** The pad's mount: load the remembered scope unless it is already loaded. */
export function ensureSetNoteLoaded(): void {
	if (setNote.loadedScope !== padUi.scope) void loadSetNote(padUi.scope);
}

// ----- following the open playlist (SETNOTE-6340h, #15746) ---------------------

/** What the browser has open, as the scope rule reads it; All Tracks or nothing is no playlist. */
export function openedFromLastPlaylist(
	last: { playlist_id: string; kind: 'all_tracks' | 'playlist' } | null
): OpenedScope {
	if (last === null || last.kind === 'all_tracks') return null;
	return { kind: 'playlist', id: last.playlist_id };
}

/**
 * A playlist opened: move the pad to its note (an empty draft when it has none) unless pinned to
 * Scratch. Acts once per opened playlist, so a scope picked by hand stays until another one opens.
 * Refused (false) while the current draft cannot be saved; the next call retries.
 */
export async function followOpenedPlaylist(opened: OpenedScope): Promise<boolean> {
	if (opened === null) return true;
	const openedScope = nextScope(padUi.scope, opened, false);
	if (openedScope === padUi.followed) return true;
	const target = nextScope(padUi.scope, opened, padUi.pinnedScratch);
	if (target !== padUi.scope && !(await loadSetNote(target))) return false;
	padUi.followed = openedScope;
	_persistUi();
	return true;
}

/** The header's Pin to Scratch toggle: pinning moves the pad to Scratch; unpinning stays put. */
export async function setPinnedScratch(pinned: boolean): Promise<boolean> {
	if (pinned && padUi.scope !== SCRATCH_SCOPE && !(await loadSetNote(SCRATCH_SCOPE))) return false;
	padUi.pinnedScratch = pinned;
	return _persistUi();
}

export function editSetNote(body: string): void {
	setNote.body = body;
	if (setNote.recovery !== null) {
		setNote.recovery.body = body;
		setNote.error = 'Choose Use my draft or Discard draft before saving this note.';
		return;
	}
	setNote.bodyScope ??= padUi.scope;
	_editVersion += 1;
	_markDirty();
}

export function moveSetNotesPad(geometry: Geometry): void {
	Object.assign(padUi, geometry);
	_persistUi();
	_markDirty();
}

export function useSetNoteRecovery(): void {
	const recovery = setNote.recovery;
	if (recovery === null || setNote.loadedScope !== recovery.scope) return;
	setNote.body = recovery.body;
	setNote.bodyScope = recovery.scope;
	setNote.recovery = null;
	setNote.error = null;
	_markDirty();
}

export function discardSetNoteRecovery(): void {
	const recovery = setNote.recovery;
	if (
		recovery === null ||
		recovery.serverBody === undefined ||
		setNote.loadedScope !== recovery.scope
	) {
		setNote.error = 'Load the authoritative note before discarding this draft.';
		return;
	}
	setNote.body = recovery.serverBody;
	setNote.bodyScope = recovery.scope;
	setNote.recovery = null;
	setNote.dirty = false;
	setNote.error = null;
	_clearDraft(recovery.scope);
}
