/**
 * IOPIN-12: what the live graph actually wired for a djio request.
 *
 * The engine publishes a resolution on every successful graph build and clears
 * it on every teardown, so the I/O panel's inline notice and the agent
 * ui-mirror always describe the graph that exists, never a discarded one.
 *
 * Rune module: the I/O panel reads `audioOutputStatus` reactively.
 */

import type {
	DjOutputFallback,
	DjOutputProfile,
	DjOutputResolution,
	PerformanceRoutingMode,
	ResolvedPerformanceRouting
} from '$lib/rb/audio-output-topology';
import type { PerformanceAudioOutputMode } from '$lib/rb/mixer-types';

export { djioFallbackTitle } from '$lib/rb/audio-output-topology';

/** Raises the warn toast; injected by the engine so this module stays off the global store. */
export type WarnToast = (message: string, dismissMs: number, groupKey: string) => void;

export interface AudioOutputStatus {
	requested_profile: DjOutputProfile | null;
	active_profile: DjOutputProfile | null;
	fallback: DjOutputFallback | null;
	audio_output_mode: PerformanceAudioOutputMode;
	routing_mode: PerformanceRoutingMode;
	external_mixer_wired: boolean;
	deck_pairs: Record<string, [number, number]> | null;
}

/** Long enough to read the fix; the inline notice in I/O stays for the session. */
const DJIO_FALLBACK_TOAST_MS = 15000;
/** Groups repeats: while the toast is on screen, a rebuild counts on it rather than
 * stacking another. Once it expires the next fallback build raises it again; the
 * inline I/O notice is the surface that persists. */
const DJIO_FALLBACK_TOAST_GROUP = 'djio-stereo-fallback';

export const audioOutputStatus: AudioOutputStatus = $state({
	requested_profile: null,
	active_profile: null,
	fallback: null,
	audio_output_mode: 'internal',
	routing_mode: 'internal',
	external_mixer_wired: false,
	deck_pairs: null
});

export function publishDjOutputResolution(
	resolution: DjOutputResolution,
	warnToast: WarnToast
): void {
	audioOutputStatus.requested_profile = resolution.requested;
	audioOutputStatus.active_profile = resolution.profile;
	audioOutputStatus.fallback = resolution.fallback;
	if (resolution.fallback !== null) {
		warnToast(resolution.fallback.message, DJIO_FALLBACK_TOAST_MS, DJIO_FALLBACK_TOAST_GROUP);
	}
}

export function publishPerformanceAudioRouting(
	resolution: ResolvedPerformanceRouting & {
		audio_output_mode: PerformanceAudioOutputMode;
		deck_pairs: Record<string, [number, number]> | null;
	}
): void {
	audioOutputStatus.audio_output_mode = resolution.audio_output_mode;
	audioOutputStatus.routing_mode = resolution.routing_mode;
	audioOutputStatus.external_mixer_wired = resolution.external_mixer_wired;
	audioOutputStatus.deck_pairs = resolution.deck_pairs;
}

export function clearDjOutputResolution(): void {
	audioOutputStatus.requested_profile = null;
	audioOutputStatus.active_profile = null;
	audioOutputStatus.fallback = null;
	audioOutputStatus.audio_output_mode = 'internal';
	audioOutputStatus.routing_mode = 'internal';
	audioOutputStatus.external_mixer_wired = false;
	audioOutputStatus.deck_pairs = null;
}

/** Plain snapshot for the agent ui-mirror (AGENT-NATIVE parity with the I/O notice). */
export function outputTopologyMirror(): AudioOutputStatus {
	const fallback = audioOutputStatus.fallback;
	return {
		requested_profile: audioOutputStatus.requested_profile,
		active_profile: audioOutputStatus.active_profile,
		fallback: fallback === null ? null : { ...fallback },
		audio_output_mode: audioOutputStatus.audio_output_mode,
		routing_mode: audioOutputStatus.routing_mode,
		external_mixer_wired: audioOutputStatus.external_mixer_wired,
		deck_pairs: audioOutputStatus.deck_pairs === null ? null : { ...audioOutputStatus.deck_pairs }
	};
}
