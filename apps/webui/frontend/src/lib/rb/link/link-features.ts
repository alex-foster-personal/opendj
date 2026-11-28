/**
 * B2B Link and shared booth wiring for the /performance route (LINK-10/11, LINK-20..23,
 * B2BBOOTH-33). Registers the Link controller with performance-ipc
 * (`registerPerformanceLinkController`) instead of performance-ipc importing the Link chunk,
 * and arms the booth quality tap when the page was opened for a booth quality run.
 */
import {
	installLinkTempoDispatch,
	linkTempo,
	linkTempoView,
	setLinkTempo,
	uninstallLinkTempoDispatch
} from './link-tempo.svelte';
import type { LinkSessionEngine } from './link-session.svelte';
import {
	armLinkPlay,
	installLinkSession,
	linkSessionView,
	setLinkRole,
	startLinkSession,
	stopLinkSession
} from './link-session-lazy';
import { linkDropTakeOverBlockedReason } from './link-drop.svelte';
import {
	boothQualityRequested,
	loadBoothQualityTap,
	postBoothQualityToEngine,
	type BoothTapHandle
} from './booth-quality';
import { API_BASE } from '../../api/base';
import { countRegisteredAudioContexts } from '../audio-context-registry';
import type { PerformanceLinkController } from '../performance-ipc.svelte';

/** LINK-61: `link_role` with the connection-drop hold applied. */
export async function setLinkRoleHeld(role: Parameters<typeof setLinkRole>[0]): Promise<void> {
	const blocked = role === 'on_air' ? linkDropTakeOverBlockedReason() : null;
	if (blocked !== null) throw new Error(blocked);
	await setLinkRole(role);
}

/** LINK-20 (B2B Link) JOIN / LEAVE: JOIN joins LINK when it is not joined yet, then starts the
 * phase session; LEAVE stops it and leaves LINK. */
export async function setLinkSession(enabled: boolean): Promise<void> {
	if (enabled) {
		if (!linkTempo.enabled) await setLinkTempo(true);
		await startLinkSession();
	} else {
		stopLinkSession();
		if (linkTempo.enabled) await setLinkTempo(false);
	}
}

type TempoCommand = Parameters<Parameters<typeof installLinkTempoDispatch>[0]>[0];

export interface LinkFeatureWiring {
	/** The dispatcher's entry point: a Link follow is a `tempo` command through it. */
	dispatch: (command: TempoCommand) => Promise<unknown>;
	registerController: (controller: PerformanceLinkController) => () => void;
	/** LINK-15/16: the Web Audio engine half the session drives. */
	linkEngine: LinkSessionEngine;
}

function _armBoothQualityTap(): void {
	if (typeof document === 'undefined' || !boothQualityRequested(globalThis.location?.search ?? ''))
		return;
	// B2BBOOTH-108: a tap this page loaded itself is drained to this laptop's engine; a tap a
	// harness injected first (the rig's init script) is that harness's to drain.
	const scope = globalThis as { __odjBoothTap?: BoothTapHandle; __odjBoothQualityPost?: unknown };
	const injected = scope.__odjBoothTap !== undefined;
	loadBoothQualityTap(document, countRegisteredAudioContexts)
		.then(() => {
			if (injected) return;
			if (scope.__odjBoothTap === undefined)
				throw new Error('the tap loaded but defined no window.__odjBoothTap');
			scope.__odjBoothQualityPost = postBoothQualityToEngine(scope.__odjBoothTap, API_BASE);
		})
		.catch((error: unknown) => console.error(`[booth-quality] ${String(error)}`));
}

/** Wire Link in; the returned function unwires it. */
export function installLinkFeatures(wiring: LinkFeatureWiring): () => void {
	_armBoothQualityTap();
	installLinkTempoDispatch(wiring.dispatch);
	installLinkSession(wiring.linkEngine, wiring.dispatch);
	const unregister = wiring.registerController({
		setLinkTempo,
		linkTempoView,
		setLinkRole: setLinkRoleHeld,
		setLinkSession,
		armLinkPlay,
		linkSessionView
	});
	return () => {
		// LINK-100 (#16199): stop the session (timers, push subscriptions, booth wire and mirror)
		// before detaching its engine, so a remount re-attaches through resumeLinkSession and the
		// booth mirror re-runs catch-up. LINK membership is kept: this is not LEAVE.
		stopLinkSession();
		installLinkSession(null, null);
		uninstallLinkTempoDispatch();
		unregister();
	};
}
