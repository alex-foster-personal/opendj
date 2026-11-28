/** One client identity and a serialized owner for this tab's leased mirror. */
export const MIRROR_CLIENT_ID = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

type MirrorOwnerKind = 'common' | 'performance';
type StopMirror = () => Promise<void>;
interface OwnerRequest {
	kind: MirrorOwnerKind;
	start: () => StopMirror;
}

/** Performance owns the full read model while installed, including off-route use.
 * Stops run synchronously to revoke timers; activation awaits their lease DELETE.
 * A removed queued request can never activate, and a stale disposer owns no successor.
 */
export function createUiMirrorOwner(): {
	install(kind: MirrorOwnerKind, start: () => StopMirror): StopMirror;
} {
	const requests = new Set<OwnerRequest>();
	let selected: OwnerRequest | null = null;
	let active: { stop: StopMirror } | null = null;
	let generation = 0;
	let settled: Promise<void> = Promise.resolve();
	const reconcile = (): Promise<void> => {
		const all = [...requests];
		const next = all.reverse().find((request) => request.kind === 'performance') ?? all[0] ?? null;
		if (next === selected) return settled;
		selected = next;
		const claim = ++generation;
		// Revoke before queueing, so a publish tick cannot race this handoff.
		const stopping = active?.stop();
		active = null;
		settled = Promise.all([settled, stopping]).then(() => {
			if (claim !== generation || next === null || !requests.has(next)) return;
			active = { stop: next.start() };
		});
		return settled;
	};
	return {
		install(kind, start) {
			const request = { kind, start };
			requests.add(request);
			void reconcile();
			let removed = false;
			return () => {
				if (!removed) {
					removed = true;
					requests.delete(request);
				}
				return reconcile();
			};
		}
	};
}

export const uiMirrorOwner = createUiMirrorOwner();
