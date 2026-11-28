/** LIBUX-16794: the track table's Source cell, its hover text and its sort value.
 *
 * The server sends `sources` on every row: stored sources first-found first
 * (a Spotify import or the Spotify backfill), else one derived source (the
 * rekordbox library, or the folder the file sits in), else none. The cell
 * shows the first source as the service icon then the source playlist's
 * name, linked to its page; more sources show as "+N" with every source in
 * the hover text. Mimicked: rekordbox and Engine DJ put the streaming
 * service's logo in the track list; neither names the playlist. */

export type SourceService =
	'spotify' | 'soundcloud' | 'beatport' | 'bandcamp' | 'youtube' | 'itunes' | 'rekordbox' | 'local';

export type SourceMatchedBy = 'isrc' | 'artist_title' | 'placeholder' | 'library' | 'folder';

export interface TrackSourceWire {
	service: SourceService;
	source_id: string;
	name: string;
	url: string | null;
	matched_by: SourceMatchedBy;
}

type SourceRow = { sources?: readonly TrackSourceWire[] | null | undefined };

export const SOURCE_SERVICE_LABELS: Readonly<Record<SourceService, string>> = {
	spotify: 'Spotify',
	soundcloud: 'SoundCloud',
	beatport: 'Beatport',
	bandcamp: 'Bandcamp',
	youtube: 'YouTube',
	itunes: 'iTunes',
	rekordbox: 'rekordbox',
	local: 'Folder'
};

const MATCHED_BY_NOTES: Readonly<Record<SourceMatchedBy, string>> = {
	isrc: 'matched by ISRC',
	artist_title: 'matched by artist and title',
	placeholder: 'not owned yet',
	library: 'from the rekordbox library',
	folder: 'the folder the file is in'
};

/** What one Source cell draws: the first source, how many more, and the hover text. */
export interface SourceCellView {
	first: TrackSourceWire | null;
	/** The first source's link, or null when it has none or it is not https. */
	href: string | null;
	extraCount: number;
	title: string;
}

/** Only an https page opens from a cell; anything else renders as plain text. */
export function safeSourceHref(url: string | null): string | null {
	if (url === null) return null;
	try {
		return new URL(url).protocol === 'https:' ? url : null;
	} catch {
		return null;
	}
}

function sourceLine(source: TrackSourceWire): string {
	return `${SOURCE_SERVICE_LABELS[source.service]}: ${source.name} (${MATCHED_BY_NOTES[source.matched_by]})`;
}

/** The Source cell for a row; an empty view when the row has no source. */
export function sourceCellView(row: SourceRow): SourceCellView {
	const sources = row.sources ?? [];
	const first = sources[0] ?? null;
	if (first === null) return { first: null, href: null, extraCount: 0, title: '' };
	return {
		first,
		href: safeSourceHref(first.url),
		extraCount: sources.length - 1,
		title: sources.map(sourceLine).join('\n')
	};
}

/** The Source sort value: the first source's name (case-folded), null for a row with none. */
export function sourceSortValue(row: SourceRow): string | null {
	const first = row.sources?.[0];
	return first ? first.name.toLocaleLowerCase() : null;
}
