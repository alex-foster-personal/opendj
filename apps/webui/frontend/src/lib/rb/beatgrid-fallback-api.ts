/**
 * Fetch client for GET /tracks/{sid}/beatgrid-fallback - the anlz-fallback-
 * beatgrid lane contract (apps/webui/server/routes/analysis.py, owned by
 * the analysis-router lane). ANLZ is always preferred: callers only reach
 * for this endpoint after GET /anlz has reported ANALYSIS_NOT_FOUND.
 *
 * CONVERTED onto the generated OpenAPI client (`src/lib/api/client.ts`).
 * Deliberately NOT routed through api-rb.ts: that file is a single-owner-
 * per-wave hotspot (CLAUDE.md), so this lane's frontend keeps its own
 * thin wrapper rather than editing it.
 */
import { ApiError, api, unwrap } from '../api/rb-http';
import type { components } from '../api-types';
import { RbApiError } from './api-rb-error';
import { refuseStickRead, refuseStickWrite } from './track-source';
import type { AnlzBeatgrid } from './anlz-types';

/** GET /tracks/{sid}/beatgrid-fallback response (analysis.py::BeatgridFallbackOut).
 * Kept hand-written: generated BeatgridFallbackOut.beatgrid is FallbackBeatgridOut,
 * while callers consume AnlzBeatgrid from './anlz-types'. */
export interface BeatgridFallbackOut {
	stable_id: string;
	source: string;
	backend: string;
	backend_version: string;
	bpm: number;
	bpm_confidence: number;
	/** Whether the authoritative rekordbox ANLZ grid also exists. Normally
	 * false, since callers only reach this endpoint after /anlz reports
	 * ANALYSIS_NOT_FOUND - true means a vendor mapping landed WHILE this
	 * deferred request was in flight, so beatgrid-upgrade.ts's caller must
	 * not install this synthetic grid over the now-available real one. */
	anlz_available: boolean;
	/** Exactly the /anlz beatgrid shape - see AnlzBeatgrid. */
	beatgrid: AnlzBeatgrid;
}

export async function fetchBeatgridFallback(stable_id: string): Promise<BeatgridFallbackOut> {
	// Spec 4b: a stick grid is the stick's own PQTZ; no library fallback exists.
	refuseStickRead(stable_id, 'beatgrid fallback');
	try {
		return (await unwrap(
			api.GET('/api/v1/tracks/{stable_id}/beatgrid-fallback', {
				params: { path: { stable_id } }
			})
		)) as BeatgridFallbackOut;
	} catch (error) {
		if (error instanceof ApiError) {
			// error.body carries the 404's own anlz_available, distinct from
			// the 200 response's field of the same name: a vendor mapping can
			// land while apps.analysis still has nothing usable, so the
			// backend answers BEATGRID_FALLBACK_NOT_FOUND on this path too -
			// see beatgrid-upgrade.ts's catch block.
			throw new RbApiError(error.status, error.code, error.message, error.body);
		}
		throw error;
	}
}

// GRIDEDIT-6235c/-6235d: the deck grid buttons' writes (rb/grid-edit-api.ts wires
// them into the edit queue), the same routes as `opendj track grid-edit`.
type GridEditSource = components['schemas']['GridEditOut']['source'];
const _GRID_EDIT = '/api/v1/tracks/{stable_id}/grid-edit';

// A stick track has no stored grid edit (the deck disables the buttons for
// one); these refuse it loudly before any request rather than 404 mid-hold.

export async function nudgeGridEdit(
	stableId: string,
	source: GridEditSource,
	step: { offset_ms: number; beats: number }
) {
	refuseStickWrite(stableId, 'grid edit');
	return unwrap(
		api.POST('/api/v1/tracks/{stable_id}/grid-edit/nudge', {
			params: { path: { stable_id: stableId } },
			body: { source, offset_ms: step.offset_ms, beats: step.beats }
		})
	);
}

/** Reset one half of the edit; the server keeps the other in the same
 * transaction, so a concurrent agent edit of that half survives. */
/** Step back one stored grid edit (GRIDEDIT-10215); 409 GRID_EDIT_NOTHING_TO_UNDO when none. */
export async function undoGridEdit(stableId: string, source: GridEditSource) {
	refuseStickWrite(stableId, 'grid edit');
	return unwrap(
		api.POST('/api/v1/tracks/{stable_id}/grid-edit/undo', {
			params: { path: { stable_id: stableId }, query: { source } }
		})
	);
}

// KEY-10229: the library key cell's stored edit, the same route as `opendj track key-edit`.
const _KEY_EDIT = '/api/v1/tracks/{stable_id}/key-edit';

export async function putKeyEdit(stableId: string, key: string) {
	refuseStickWrite(stableId, 'key edit');
	return unwrap(api.PUT(_KEY_EDIT, { params: { path: { stable_id: stableId } }, body: { key } }));
}

export async function deleteKeyEdit(stableId: string) {
	refuseStickWrite(stableId, 'key edit');
	return unwrap(api.DELETE(_KEY_EDIT, { params: { path: { stable_id: stableId } } }));
}

/** Issue #10118: store a constant-tempo BPM override (the tapped tempo), the
 * same PUT as `opendj track grid-edit <id> bpm <bpm> <anchor_t>`. PUT is
 * absolute, so the caller passes the edit in force's offset and shift. */
export async function putGridEditBpm(
	stableId: string,
	source: GridEditSource,
	edit: { offset_ms: number; beat_shift: number; bpm: number; anchor_t: number }
) {
	refuseStickWrite(stableId, 'grid edit');
	return unwrap(
		api.PUT(_GRID_EDIT, { params: { path: { stable_id: stableId } }, body: { source, ...edit } })
	);
}

export async function resetGridEditPart(
	stableId: string,
	source: GridEditSource,
	part: 'adjust' | 'shift'
) {
	refuseStickWrite(stableId, 'grid edit');
	return unwrap(
		api.DELETE(_GRID_EDIT, { params: { path: { stable_id: stableId }, query: { source, part } } })
	);
}
