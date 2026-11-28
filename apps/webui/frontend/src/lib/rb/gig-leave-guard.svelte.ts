/**
 * GIGLEAVE-16473: leaving Gig while a deck plays asks first.
 *
 * A navigation from Gig to a route where the decks stop (Library, Player,
 * Practice, the second screen) is cancelled while any deck plays and the
 * leave modal opens instead. Its three choices:
 *
 * - `return`: stay on Gig; nothing was interrupted (the default, Enter/Space).
 * - `go`: leave as before. Library HOLDS the paused engine for the grace
 *   (gig-engine-park.ts), so a return inside it finds every deck, position
 *   and mixer value as left; after it only the kept configuration restores.
 * - `keep`: leave with the decks still playing. The engine is parked until
 *   Gig is returned to; every top bar shows a green RETURN TO GIG, and Esc on
 *   a page with nothing of its own to cancel returns too. Offered only for
 *   Library: Player and Practice take the engine, and the second screen has
 *   no top bar to carry the way back.
 *
 * Backstage pages (Settings, Pairings...) already keep the room playing
 * (PERFMODE-16116), so they are never guarded. The same choice is the typed
 * `gig_leave_choose` performance command, and the window handle
 * `musicDjToolsGigLeave` reads and returns from any route.
 */
import { gigExitKeepsEngine, gigSetKeptPlaying, routeOwnsGigEngine } from '$lib/rb/gig-engine-park';
import {
	isLibraryWorkspaceRoutePath,
	isPerformanceRoutePath,
	isSecondScreenRoutePath,
	isTrackifyRoutePath
} from '$lib/rb/performance-preset';

export type GigLeaveChoice = 'return' | 'go' | 'keep';

/** Where Gig is returned to: the bare route, so a stale deck hand-off in the old URL is not replayed. */
export const GIG_RETURN_HREF = '/performance';

export interface GigLeavePending {
	/** The cancelled destination: path, search and hash. */
	href: string;
	pathname: string;
	/** The destination's name in the modal ("Go to Library"). */
	label: string;
	/** Go to X holds the decks so a return inside `recover_ms` finds them as left. */
	recoverable: boolean;
	recover_ms: number | null;
	/** Keep the set playing is offered: Library only (see the module note). */
	keep_allowed: boolean;
}

export interface GigLeaveView {
	pending: GigLeavePending | null;
	/** Gig was left with "keep the set playing" and has not been returned to. */
	kept_playing: boolean;
}

// ----- policy ----------------------------------------------------------------

/** True when leaving Gig for `pathname` must ask first. `null` is a document unload. */
export function gigLeaveNeedsConfirm(pathname: string | null, anyDeckPlaying: boolean): boolean {
	if (pathname === null || !anyDeckPlaying) return false;
	if (isPerformanceRoutePath(pathname)) return false;
	return !gigExitKeepsEngine(pathname);
}

function _destinationLabel(pathname: string): string {
	if (isLibraryWorkspaceRoutePath(pathname)) return 'Library';
	if (isTrackifyRoutePath(pathname)) return 'Player';
	if (pathname === '/practice' || pathname.startsWith('/practice/')) return 'Practice';
	if (isSecondScreenRoutePath(pathname)) return 'Second screen';
	return pathname;
}

/** The modal's facts for a cancelled navigation to `url`; `graceMs` is this Gig's Library hold. */
export function planGigLeave(url: URL, graceMs: number): GigLeavePending {
	const recoverable = isLibraryWorkspaceRoutePath(url.pathname) && graceMs > 0;
	return {
		href: `${url.pathname}${url.search}${url.hash}`,
		pathname: url.pathname,
		label: _destinationLabel(url.pathname),
		recoverable,
		recover_ms: recoverable ? graceMs : null,
		keep_allowed: isLibraryWorkspaceRoutePath(url.pathname)
	};
}

/** The modal's warning for Go to X: that the decks stop, and whether they come back. */
export function gigLeaveStopNote(pending: GigLeavePending): string {
	if (pending.recoverable && pending.recover_ms !== null) {
		const seconds = Math.round(pending.recover_ms / 1000);
		return `Going to ${pending.label} stops every deck. Come back within ${seconds} s and the decks, positions and mixer are restored as you left them.`;
	}
	if (routeOwnsGigEngine(pending.pathname)) {
		return `Going to ${pending.label} stops every deck, and ${pending.label} takes over the audio engine.`;
	}
	return `Going to ${pending.label} stops every deck.`;
}

/** Esc returns to a kept set only when nothing on the page has its own use for it. */
export function gigReturnEscapeApplies(event: KeyboardEvent, doc: Document): boolean {
	if (event.key !== 'Escape' || event.defaultPrevented) return false;
	if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
	const target = event.target;
	if (
		typeof Element !== 'undefined' &&
		target instanceof Element &&
		target.closest('input, textarea, select, [contenteditable="true"]')
	)
		return false;
	// Only what is ON SCREEN can be cancelled: Library keeps hidden menus mounted.
	const open = doc.querySelectorAll(
		'dialog[open], [aria-modal="true"], [role="dialog"], [role="menu"], details[open]'
	);
	return !Array.from(open).some((element) => element.getClientRects().length > 0);
}

// ----- state -----------------------------------------------------------------

export const gigLeave = $state<GigLeaveView>({ pending: null, kept_playing: false });

let _decision: 'go' | 'keep' | null = null;
let _navigate: ((href: string) => void) | null = null;

/** Gig's beforeNavigate, after cancelling: show the modal for `pending`.
 * `navigate` starts the navigation and reports its own failure. */
export function openGigLeaveConfirm(
	pending: GigLeavePending,
	navigate: (href: string) => void
): void {
	gigLeave.pending = pending;
	_navigate = navigate;
}

/** Gig's beforeNavigate: the choice that lets this navigation through, consumed once. */
export function takeGigLeaveDecision(): 'go' | 'keep' | null {
	const decision = _decision;
	_decision = null;
	return decision;
}

/** Resolve the open leave modal. Throws when none is open or `keep` is not on offer.
 * Go and keep START the navigation and return: it unmounts the Gig that asked. */
export function chooseGigLeave(choice: GigLeaveChoice): void {
	const pending = gigLeave.pending;
	const navigate = _navigate;
	if (pending === null || navigate === null)
		throw new Error('no Gig leave is waiting for a choice');
	if (choice === 'keep' && !pending.keep_allowed) {
		throw new Error(`the set can keep playing only in Library, not in ${pending.label}`);
	}
	gigLeave.pending = null;
	_navigate = null;
	if (choice === 'return') return;
	_decision = choice;
	navigate(pending.href);
}

/** Gig's unmount without a choice (a remount, an unload): drop an open modal. */
export function dropGigLeaveConfirm(): void {
	gigLeave.pending = null;
	_navigate = null;
	_decision = null;
}

/** After every navigation: mirror whether a kept set is still parked. */
export function syncGigKeptPlaying(): void {
	gigLeave.kept_playing = gigSetKeptPlaying();
}

export function readGigLeave(): GigLeaveView {
	return {
		pending: gigLeave.pending === null ? null : { ...gigLeave.pending },
		kept_playing: gigLeave.kept_playing
	};
}

declare global {
	interface Window {
		/** GIGLEAVE-16473: read the leave state and return to a kept set from any route. */
		musicDjToolsGigLeave?: {
			read(): GigLeaveView;
			return_to_gig(): Promise<void>;
		};
	}
}

/** The root layout: the agent handle and the Esc way back; `goto` is SvelteKit's. */
export function installGigLeaveHandle(goto: (href: string) => Promise<void>): () => void {
	if (typeof window === 'undefined') return () => {};
	// Bubble phase, so a page that handles Esc itself has already said so (defaultPrevented).
	const onKeydown = (event: KeyboardEvent): void => {
		if (!gigLeave.kept_playing || isPerformanceRoutePath(location.pathname)) return;
		if (!gigReturnEscapeApplies(event, document)) return;
		event.preventDefault();
		void goto(GIG_RETURN_HREF);
	};
	window.addEventListener('keydown', onKeydown);
	const handle = {
		read: readGigLeave,
		return_to_gig: async () => {
			if (!gigLeave.kept_playing)
				throw new Error('no set was kept playing; there is nothing to return to');
			await goto(GIG_RETURN_HREF);
		}
	};
	window.musicDjToolsGigLeave = handle;
	return () => {
		window.removeEventListener('keydown', onKeydown);
		if (window.musicDjToolsGigLeave === handle) delete window.musicDjToolsGigLeave;
	};
}
