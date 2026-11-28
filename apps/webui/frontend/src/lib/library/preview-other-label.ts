/**
 * What the Library preview bar says about a preview that is not the row in
 * focus. A track Gig handed over (PERFMODE-16526) is named as playing from
 * Gig, since the DJ never picked it in Library.
 */

/** The track Gig handed to the light player, as Library recorded it. */
export interface CarriedPreview {
	stable_id: string | null;
	title: string | null;
}

export interface OtherPreviewLabels {
	/** The bar's line for the carried track, or null when the preview is not the carry. */
	playingFrom: string | null;
	/** Title and aria-label of the stop control for that preview. */
	stop: string;
}

export function otherPreviewLabels(
	carried: CarriedPreview | null,
	playingStableId: string | null
): OtherPreviewLabels {
	const fromGig =
		carried !== null && carried.stable_id !== null && carried.stable_id === playingStableId;
	if (!fromGig) {
		return { playingFrom: null, stop: 'Stop the preview of the track you selected before' };
	}
	const title = carried.title?.trim() || null;
	return title === null
		? {
				playingFrom: 'Playing from Gig: the track the decks were playing',
				stop: 'Stop the track playing from Gig'
			}
		: { playingFrom: `Playing from Gig: ${title}`, stop: `Stop ${title}, playing from Gig` };
}
