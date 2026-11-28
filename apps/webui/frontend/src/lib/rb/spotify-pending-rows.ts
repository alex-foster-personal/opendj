/**
 * Row model for the Spotify-only library view (#15567, parent #11150): the
 * pending (not yet owned) tracks of a Spotify playlist in Spotify playlist
 * order, each with the buy sources the backend already returned.
 *
 * Pure, and type-only against spotify-api.ts so it pulls in no HTTP client.
 * Source links are used verbatim: nothing here builds a URL from a title or
 * an artist (spotify-api.ts's contract).
 */
import type {
	SpotifyPendingTrack,
	SpotifyPurchaseLinks,
	SpotifyPurchaseSource
} from './spotify-api';

/** The canonical buy-source order, as SPOTIFY_PURCHASE_SOURCES in spotify-api.ts
 * (a unit test pins the two equal). */
const BUY_SOURCE_ORDER: readonly SpotifyPurchaseSource[] = [
	'beatport',
	'bandcamp',
	'qobuz',
	'apple_music',
	'discogs'
];

export interface BuySourceIcon {
	source: SpotifyPurchaseSource;
	url: string;
}

/** Pending tracks in Spotify playlist order (`position`, then `pending_id` for
 * ties), as a new array; the input is not mutated. */
export function pendingRowsInPlaylistOrder(
	tracks: readonly SpotifyPendingTrack[]
): SpotifyPendingTrack[] {
	return [...tracks].sort((a, b) => a.position - b.position || a.pending_id - b.pending_id);
}

/** One icon per non-empty buy link, in the canonical source order. */
export function buySourceIcons(links: SpotifyPurchaseLinks): BuySourceIcon[] {
	return BUY_SOURCE_ORDER.flatMap((source) => {
		const url = links[source];
		return typeof url === 'string' && url !== '' ? [{ source, url }] : [];
	});
}
