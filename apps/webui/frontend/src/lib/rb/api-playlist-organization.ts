/**
 * Typed client for the library organization routes a folder drop uses (issue
 * #15613): `PUT /api/v1/playlists/{id}/organization` moves a list under a
 * folder (or to the root with `parent_id: null`), and
 * `GET /api/v1/playlist-tree/organization` reads every live list's parent,
 * kind and sort index. The same routes an agent's `playlist_move` calls. The
 * write needs X-Undo-Session (the stack it is journaled on); the caller owns
 * that id, as with the other organization writes in playlist-write.ts.
 */
import { api, unwrap } from '../api/rb-http';
import type { components } from '../api-types';

export type PlaylistOrganizationChange = components['schemas']['PlaylistOrganizationIn'];

export async function putPlaylistOrganization(
	undoSession: string,
	playlistId: string,
	change: PlaylistOrganizationChange
): Promise<components['schemas']['WriteOut']> {
	return await unwrap(
		api.PUT('/api/v1/playlists/{playlist_id}/organization', {
			params: { path: { playlist_id: playlistId }, header: { 'X-Undo-Session': undoSession } },
			body: change
		})
	);
}

export async function getPlaylistOrganization(): Promise<components['schemas']['RowsOut']['rows']> {
	return (await unwrap(api.GET('/api/v1/playlist-tree/organization', {}))).rows;
}

export type RekordboxFolderPlan = components['schemas']['FolderPlanOut'];
export type RekordboxFolderApply = components['schemas']['FolderApplyOut'];

/** LIBORG-16489: the rekordbox folders and nested lists this library still holds flat. */
export async function getRekordboxFolderPlan(): Promise<RekordboxFolderPlan> {
	return await unwrap(api.GET('/api/v1/rekordbox/folders/plan', {}));
}

/** LIBORG-16489: bring them in, journaled on the caller's undo stack. */
export async function applyRekordboxFolders(undoSession: string): Promise<RekordboxFolderApply> {
	return await unwrap(
		api.POST('/api/v1/rekordbox/folders/apply', {
			params: { header: { 'X-Undo-Session': undoSession } }
		})
	);
}
