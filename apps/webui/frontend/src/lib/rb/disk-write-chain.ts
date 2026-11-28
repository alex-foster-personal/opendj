/**
 * Serializes async disk-pref writes onto one promise chain, generic over the
 * patch shape so every caller (prefs.svelte.ts's own setters, and through the
 * hook it hands down, the level-calibration setters) shares exactly one
 * queue instead of each keeping a local chain (issue #1578).
 *
 * Two writes in quick succession can otherwise land out of order: an older
 * response can resolve after a newer one and overwrite it on disk, so the
 * live tab looks right and a just-made change reappears reverted after
 * reload. Chaining makes the last call the last write. The caller's `put`
 * is expected to swallow its own errors (localStorage stays authoritative if
 * the daemon is down), so one success handler is enough to keep the chain
 * itself from ever rejecting.
 */
export type DiskWriteChain<Patch> = ((
	patch: Patch,
	putOverride?: (patch: Patch) => Promise<void>
) => Promise<void>) & {
	/** Resolves once every write already queued on this chain has settled. */
	awaitIdle: () => Promise<void>;
};

export function makeDiskWriteChain<Patch>(
	put: (patch: Patch) => Promise<void>
): DiskWriteChain<Patch> {
	let chain: Promise<void> = Promise.resolve();
	// `putOverride` lets one caller that must know the write landed (LIBM-129
	// watcher folders, PR #4014) queue a put that rejects on failure. Its
	// rejection reaches only that caller: the chain itself swallows it so a
	// failed verified write never wedges the writes queued behind it.
	function syncDiskPrefs(
		patch: Patch,
		putOverride: (patch: Patch) => Promise<void> = put
	): Promise<void> {
		const next = chain.then(() => putOverride(patch));
		chain = next.catch(() => undefined);
		return next;
	}
	syncDiskPrefs.awaitIdle = () => chain;
	return syncDiskPrefs;
}
