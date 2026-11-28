/**
 * ARTUNLOAD-16492: the deck artwork's one-click unload. A paused or stopped
 * deck unloads on the first click, as before. A PLAYING deck needs a second
 * click within ARM_WINDOW_MS: the first click only arms it and says so, so a
 * stray click on the cover never kills the music (the command bar's eject
 * already asks the same way before ejecting a playing deck).
 */
export const UNLOAD_ARM_WINDOW_MS = 3_000;

export type ArtClickAction = { kind: 'unload' } | { kind: 'arm'; armedUntilMs: number };

export function artClickAction(
	playing: boolean,
	armedUntilMs: number,
	nowMs: number
): ArtClickAction {
	if (!playing) return { kind: 'unload' };
	if (nowMs < armedUntilMs) return { kind: 'unload' };
	return { kind: 'arm', armedUntilMs: nowMs + UNLOAD_ARM_WINDOW_MS };
}
