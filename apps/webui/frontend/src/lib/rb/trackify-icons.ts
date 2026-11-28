/**
 * PLAY-16457: Trackify transport glyphs on a 24-unit grid (Spotify's shapes,
 * drawn in the theme's currentColor). Filled shapes unless marked stroke.
 */
export const TRACKIFY_PLAY_PATH =
	'M8 5.5v13a.6.6 0 0 0 .9.5l10.2-6.5a.6.6 0 0 0 0-1L8.9 5a.6.6 0 0 0-.9.5z';
export const TRACKIFY_PAUSE_PATH = 'M7 5h3.2v14H7z M13.8 5H17v14h-3.2z';
export const TRACKIFY_NEXT_PATH =
	'M6 5.6v12.8a.5.5 0 0 0 .8.4l8.7-6.4a.5.5 0 0 0 0-.8L6.8 5.2a.5.5 0 0 0-.8.4z M16.5 5h2v14h-2z';
export const TRACKIFY_PREVIOUS_PATH =
	'M18 5.6v12.8a.5.5 0 0 1-.8.4l-8.7-6.4a.5.5 0 0 1 0-.8l8.7-6.4a.5.5 0 0 1 .8.4z M5.5 5h2v14h-2z';
/** Stroke. */
export const TRACKIFY_SHUFFLE_PATH =
	'M3 7h3c2.2 0 3.4 1.1 4.4 2.8l3.2 5.4c1 1.7 2.2 2.8 4.4 2.8h3 M3 17h3c1.3 0 2.2-.4 3-1.1 M14 8.1c.8-.7 1.7-1.1 3-1.1h4 M18.5 4.5 21 7l-2.5 2.5 M18.5 15.5 21 18l-2.5 2.5';
/** Filled sparkle drawn over the shuffle glyph for smart shuffle. */
export const TRACKIFY_SPARKLE_PATH = 'M6 1.5l.9 2.1 2.1.9-2.1.9L6 7.5l-.9-2.1L3 4.5l2.1-.9z';
