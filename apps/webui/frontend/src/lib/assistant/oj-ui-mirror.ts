/** Publish the existing OJ read model on pages without a performance owner. */
import { releaseBody } from '$lib/api/release-body';
import { ojSidebarSnapshot } from './oj-sidebar.svelte';
import { createLeasedMirrorPublisher, MIRROR_PATH } from '$lib/rb/leased-mirror-publisher';
import { startMirrorPublishTicker } from '$lib/rb/mirror-publish-ticker';
import { createTabLeadership, type TabLeadership } from '$lib/rb/tab-leadership';
import { MIRROR_CLIENT_ID, uiMirrorOwner } from '$lib/rb/ui-mirror-owner';

/** Deliberately unversioned: schema 2 promises a complete performance mirror. */
export function buildOjUiMirror(
	input: {
		clientId?: string;
		snapshot?: typeof ojSidebarSnapshot;
		visible?: boolean;
		now?: () => Date;
	} = {}
): Record<string, unknown> {
	return {
		client_open: true,
		client_id: input.clientId ?? MIRROR_CLIENT_ID,
		tab: { visible: input.visible ?? document.visibilityState === 'visible' },
		published_at: (input.now ?? (() => new Date()))().toISOString(),
		oj: (input.snapshot ?? ojSidebarSnapshot)()
	};
}

/** Only the active common owner creates leadership; performance keeps its own banner binding. */
export function installOjUiMirror(
	deps: {
		owner?: typeof uiMirrorOwner;
		leadership?: () => TabLeadership;
		ticker?: typeof startMirrorPublishTicker;
		build?: () => Record<string, unknown>;
		window?: Window;
		visible?: () => boolean;
	} = {}
): () => Promise<void> {
	return (deps.owner ?? uiMirrorOwner).install('common', () => {
		const host = deps.window ?? window;
		const leadership =
			deps.leadership?.() ??
			createTabLeadership({
				locks: navigator.locks ?? null
			});
		const mirror = createLeasedMirrorPublisher({
			leadership,
			clientId: MIRROR_CLIENT_ID,
			build: deps.build ?? buildOjUiMirror,
			isPlaying: () => false,
			isVisible: deps.visible ?? (() => document.visibilityState === 'visible')
		});
		let lastRole = leadership.snapshot().role;
		const unsubscribe = leadership.subscribe((snapshot) => {
			if (snapshot.role === 'leader' && lastRole !== 'leader') mirror.publish();
			lastRole = snapshot.role;
		});
		const gesture = (): void => mirror.noteGesture();
		const close = (): Promise<void> => {
			if (!leadership.isLeader()) return Promise.resolve();
			return fetch(MIRROR_PATH, {
				method: 'DELETE',
				keepalive: true,
				headers: { 'x-opendj-client-id': MIRROR_CLIENT_ID }
			})
				.then(releaseBody)
				.catch(() => {});
		};
		const pagehide = (): void => {
			void stop();
		};
		host.addEventListener('pointerdown', gesture, { capture: true, passive: true });
		host.addEventListener('keydown', gesture, { capture: true, passive: true });
		host.addEventListener('pagehide', pagehide);
		mirror.publish();
		const stopTicker = (deps.ticker ?? startMirrorPublishTicker)(mirror.publish);
		let stopped: Promise<void> | null = null;
		const stop = (): Promise<void> => {
			if (stopped !== null) return stopped;
			stopTicker();
			unsubscribe();
			host.removeEventListener('pointerdown', gesture, { capture: true });
			host.removeEventListener('keydown', gesture, { capture: true });
			host.removeEventListener('pagehide', pagehide);
			stopped = mirror
				.stop()
				.then(close)
				.finally(() => leadership.dispose());
			return stopped;
		};
		return stop;
	});
}
