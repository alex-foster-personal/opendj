/**
 * LIBM-16515: download a playlist as M3U8, CSV or rekordbox XML, or the whole
 * collection as rekordbox XML (rekordbox File > Export Collection in xml format).
 * Each file is built by the same GET route `opendj playlist export` and
 * `opendj library export` read, so the menu item and an agent get the same bytes.
 */
import { API_BASE } from '$lib/api/base';

export type PlaylistExportFormat = 'm3u8' | 'csv' | 'xml';

export function playlistExportUrl(
	playlistId: string,
	format: PlaylistExportFormat,
	base: string = API_BASE
): string {
	return `${base}/api/v1/playlists/${encodeURIComponent(playlistId)}/export.${format}`;
}

export function collectionXmlExportUrl(base: string = API_BASE): string {
	return `${base}/api/v1/library/export.xml`;
}

/** Start the download; the route's Content-Disposition names the file. */
export function downloadFrom(href: string, doc: Document = document): void {
	const link = doc.createElement('a');
	link.href = href;
	link.download = '';
	link.rel = 'noopener';
	doc.body.appendChild(link);
	link.click();
	link.remove();
}
