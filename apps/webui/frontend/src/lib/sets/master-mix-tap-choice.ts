/** SET-12: which bus the set recording taps, as pure policy.
 *
 * A set recording records what the room hears, continuously, as rekordbox and
 * Serato record their master output (mimicked, no review round). Leaving Gig
 * for Library hands the playing track to the light player (PERFMODE-16526),
 * which plays through its own context, so while it plays the room hears it and
 * not the paused Gig master. Back in Gig the light player stops and the tap
 * returns to the Gig master bus. */

export type MasterMixTapSource = 'gig' | 'light';

/** The tap to record from: the light player's bus while it plays, else the
 * Gig master bus, else the light player's bus when the Gig graph is gone.
 * `readGig` is called only when needed, so a carried room never builds a Gig
 * graph just to be passed over. Null when neither exists. */
export function chooseMasterMixTap<T>(
	readGig: () => T | null,
	light: T | null,
	lightPlaying: boolean
): { source: MasterMixTapSource; point: T } | null {
	if (lightPlaying && light !== null) return { source: 'light', point: light };
	const gig = readGig();
	if (gig !== null) return { source: 'gig', point: gig };
	if (light !== null) return { source: 'light', point: light };
	return null;
}
