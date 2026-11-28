/**
 * Hosted replay vs live app builds. `vite.config.ts` sets `VITE_ODJ_MODE` in one
 * place: unset or empty for every live and packaged app build, `replay` for the
 * static hosted watch bundle (SETREC-13, issue #11694).
 */

export type OdjBuildMode = 'live' | 'replay';

export function odjModeFlag(configured: unknown): OdjBuildMode {
	if (configured === undefined || configured === '') return 'live';
	if (configured === 'replay') return 'replay';
	throw new TypeError(`VITE_ODJ_MODE must be replay or unset, got ${String(configured)}`);
}

/** This checkout's build mode. The member is spelled whole so Vite's `define` can replace it. */
export function odjBuildMode(): OdjBuildMode {
	let configured: unknown;
	try {
		configured = import.meta.env.VITE_ODJ_MODE;
	} catch {
		// A unit-test bundle with no `import.meta.env` and no define for this member reads live.
		configured = undefined;
	}
	return odjModeFlag(configured);
}

export function isReplayBuild(): boolean {
	return odjBuildMode() === 'replay';
}
