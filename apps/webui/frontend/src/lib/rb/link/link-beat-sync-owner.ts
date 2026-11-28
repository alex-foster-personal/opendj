/**
 * Whether the B2B Link session holds BEAT SYNC decks right now (Sat 10 Oct 2026).
 *
 * A leaf module with no imports on purpose: `audio-engine.svelte.ts` reads it,
 * and importing `link-session.svelte.ts` (or `rust-mode.svelte.ts`) there would
 * pull `$lib/api` and the Rust engine into the Web Audio engine's module graph.
 * `link-session.svelte.ts` is the only writer: it installs its predicate when its
 * poll starts and removes it when the poll stops.
 */
let _owner: (() => boolean) | null = null;

export function setLinkBeatSyncOwner(owner: (() => boolean) | null): void {
	_owner = owner;
}

/** True while BEAT SYNC decks are held on the Link session instead of on the local
 * master, so the Web Audio engine's master chain stands down. */
export function linkLocksBeatSync(): boolean {
	return _owner !== null && _owner();
}
