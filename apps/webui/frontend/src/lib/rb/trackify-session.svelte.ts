/**
 * Trackify (Player view) route session installer: feed + autoplay + IPC.
 *
 * PERFMODE-16543: Player plays through the shared light player (the one
 * Library's preview uses), never the Gig engine. It builds no deck graph,
 * mixer or FX, and starts no performance command session, so Gig's own
 * teardown disposes the engine when Player opens. A track Gig was playing
 * reaches Player through the same handover as Library (gig-light-handover.ts):
 * the light player is already playing it when this session mounts, and the
 * session adopts it instead of loading it again.
 */
import { takeGigCarry, type GigCarry } from '$lib/rb/gig-engine-park';
import { holdLightPlayerErrorToasts, lightPlayer } from '$lib/player/light-player.svelte';
import {
	adoptPlayingTrack,
	playPlayerTrack,
	stopPlayerDeck,
	trackifyLightDeckPort
} from '$lib/player/player-deck.svelte';
import { setAppMode, setAutoPlayEnabled, uiPrefs } from '$lib/rb/prefs.svelte';
import { blockStemDecode } from '$lib/rb/stem-decode-policy';
import { installTrackifyAutoplay } from '$lib/rb/trackify-autoplay.svelte';
import { installTrackifyFeed } from '$lib/rb/trackify-feed.svelte';
import { installTrackifyBrowserIpc } from '$lib/rb/trackify-ipc.svelte';
import { pushToast } from '$lib/stores.svelte';

/** The handover already has the light player on the carried track: adopt it.
 * Otherwise (a fallback: external output, stems-only deck) play it from its
 * file at the carried position. */
async function _continueGigCarry(carry: GigCarry): Promise<void> {
	const held = lightPlayer.snapshot();
	try {
		if (
			held.stable_id === carry.stable_id &&
			(held.status === 'playing' || held.status === 'loading')
		) {
			await adoptPlayingTrack(carry.stable_id);
			return;
		}
		await playPlayerTrack(carry.stable_id, Math.min(1, carry.position_ms / carry.duration_ms));
	} catch (error) {
		const reason = error instanceof Error ? error.message : String(error);
		pushToast(`Player: could not continue the track from Gig (${reason})`, 'error');
	}
}

export function installTrackifySession(): () => Promise<void> {
	const priorAutoPlayEnabled = uiPrefs.auto_play_enabled;
	// PERFMODE-15: no stems in Player. Gig's engine is still up while it hands
	// its track over, so a lazy stem upgrade there must not start meanwhile.
	const releaseStemDecode = blockStemDecode('Trackify mode has no stems (PERFMODE-15)');
	// AutoPlay toasts a track it skips; the light player must not toast it too.
	const releaseErrorToasts = holdLightPlayerErrorToasts();
	setAppMode('music-player');
	setAutoPlayEnabled(true);
	const uninstallFeed = installTrackifyFeed();
	const uninstallAutoplay = installTrackifyAutoplay(trackifyLightDeckPort);
	// PERFMODE-16122 / 16543: the track Gig's master deck was playing continues
	// here, from where the room heard it.
	const carry = takeGigCarry();
	if (carry !== null) void _continueGigCarry(carry);
	const uninstallTrackifyIpc = installTrackifyBrowserIpc();
	return async () => {
		// First and synchronous: the next route (Gig) may mount before this settles.
		releaseStemDecode();
		uninstallTrackifyIpc();
		uninstallAutoplay();
		uninstallFeed();
		setAutoPlayEnabled(priorAutoPlayEnabled);
		stopPlayerDeck();
		releaseErrorToasts();
	};
}
