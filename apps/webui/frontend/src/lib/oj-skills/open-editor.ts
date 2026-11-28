/**
 * OJ-SKILLS: open the skills editor. Pop-out window first (its own window, so the main window's
 * layout never changes), then the wide sheet over the right of the main window. The sheet
 * refuses to cover Gig or Practice while a deck plays.
 *
 * Order: the desktop shell's labelled window `oj-skills` when the shell knows that label, else a
 * named browser window, else the sheet. A second open reuses the window that is already open and
 * tells it which skill to show over a BroadcastChannel.
 */

export const SKILLS_ROUTE = '/oj/skills';
export const SKILLS_WINDOW_LABEL = 'oj-skills';
export const SKILLS_WINDOW_TARGET = 'opendj-oj-skills';
export const SKILLS_CHANNEL = 'opendj-oj-skills';
/** OJ's view_open place `skills` (and its reply buttons) arrive as this window event, detail `{skill}`. */
export const SKILLS_OPEN_EVENT = 'opendj:skills-open';

/** The skill a skills-open event names; null opens the editor on the list. */
export function skillFromOpenEvent(event: Event): string | null {
	const detail = (event as CustomEvent<{ skill?: unknown }>).detail;
	return typeof detail?.skill === 'string' && detail.skill !== '' ? detail.skill : null;
}
export const SHEET_REFUSED_MESSAGE =
	'A deck is playing, so the skills editor will not cover the decks. Open it from Library, or when the decks stop.';

/** The skill a freshly opened shell window should show: it cannot hear an announce yet. */
export const PENDING_SKILL_KEY = 'opendj.oj-skills.pending';

type KeyStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

export function rememberPendingSkill(name: string, store: KeyStore = localStorage): void {
	store.setItem(PENDING_SKILL_KEY, name);
}

/** Read once and clear, so a later open of the window does not jump to a stale skill. */
export function takePendingSkill(store: KeyStore = localStorage): string | null {
	const name = store.getItem(PENDING_SKILL_KEY);
	store.removeItem(PENDING_SKILL_KEY);
	return name;
}

export type SkillsSurface = 'shell-window' | 'popup' | 'sheet' | 'refused';

export function skillsHref(name: string | null): string {
	return name ? `${SKILLS_ROUTE}?name=${encodeURIComponent(name)}` : SKILLS_ROUTE;
}

/** Gig and Practice are both the /performance surface (PERFMODE-16456). */
export const coversDecks = (pathname: string): boolean =>
	pathname === '/performance' || pathname.startsWith('/performance/');

export function sheetAllowed(pathname: string, playing: boolean): boolean {
	return !(playing && coversDecks(pathname));
}

export interface OpenSkillsDeps {
	pathname: () => string;
	anyDeckPlaying: () => boolean;
	/** Resolves true when the shell opened or focused its `oj-skills` window. */
	openShellWindow: (() => Promise<boolean>) | null;
	/** window.open; null when blocked or refused (the desktop shell refuses pop-ups). */
	openPopup: (href: string) => { closed: boolean; focus: () => void } | null;
	/** Tell an already open editor window which skill to show. */
	announce: (name: string | null) => void;
	showSheet: (name: string | null) => void;
	refuse: (message: string) => void;
}

let popup: { closed: boolean; focus: () => void } | null = null;

export async function openSkillsEditor(
	name: string | null,
	deps: OpenSkillsDeps
): Promise<SkillsSurface> {
	if (deps.openShellWindow && (await deps.openShellWindow())) {
		deps.announce(name);
		return 'shell-window';
	}
	if (popup && !popup.closed) {
		deps.announce(name);
		popup.focus();
		return 'popup';
	}
	popup = deps.openPopup(skillsHref(name));
	if (popup) return 'popup';
	if (!sheetAllowed(deps.pathname(), deps.anyDeckPlaying())) {
		deps.refuse(SHEET_REFUSED_MESSAGE);
		return 'refused';
	}
	deps.showSheet(name);
	return 'sheet';
}

/** Test seam: forget the remembered pop-out. */
export function forgetSkillsPopup(): void {
	popup = null;
}
