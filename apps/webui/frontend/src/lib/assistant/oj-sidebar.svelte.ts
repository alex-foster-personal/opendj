/**
 * Shared state of OJ (the agent) on screen (#9477, OJ-MON16). OJ has four views: closed
 * (never opened this session), icon (his animated glass, draggable), popover (a small
 * floating chat, the default way to chat) and panel (the full side panel). The chat in the
 * popover and the panel is one conversation: the same AgentSidebar, hosted two ways.
 *
 * `ojSidebar.open` stays the "a chat view shows" flag every older caller reads: the
 * right-edge tab, Cmd+I, the top bar OJ button and `oj_toggle` open the last chat view
 * (popover unless the DJ expanded to the panel) and close to the icon.
 */
import type { OjConversationSnapshot } from './oj-conversation';
import { parsePoint, type OjPoint, type OjRect } from './oj-place';
import { settleFocusOnClose } from './sidebar-toggle';
import type { OjChatView, OjPlaced, OjView } from './oj-view';

export { OJ_VIEWS, isOjView, type OjChatView, type OjPlaced, type OjView } from './oj-view';

export const ojSidebar = $state<{
	open: boolean;
	view: OjView;
	/** The chat view the openers return to. */
	chatView: OjChatView;
	/** Where the DJ or an agent put each; null until then, so the default place is used. */
	icon: OjPoint | null;
	popover: OjPoint | null;
	/** Where each is drawn right now (default or kept place, clamped into the window). */
	drawn: { icon: OjRect | null; popover: OjRect | null };
	/** What OJ is doing, for the icon: thinking, holding actions, answers the DJ has not seen. */
	activity: { busy: boolean; held: number; unread: number };
	/** OJ3: the side panel width the DJ dragged to (null is its own width), and whether it is docked:
	 * docked, every mode lays out beside OJ instead of under him. */
	panel: { width: number | null; docked: boolean };
}>({
	open: false,
	view: 'closed',
	chatView: 'popover',
	icon: null,
	popover: null,
	drawn: { icon: null, popover: null },
	activity: { busy: false, held: 0, unread: 0 },
	panel: { width: null, docked: false }
});

//----- panel width and dock (OJ3)

export const OJ_PANEL_MIN_PX = 300;
export const OJ_PANEL_MAX_PX = 760;
/** The panel never takes more than this share of the window, so the app keeps room beside it. */
export const OJ_PANEL_MAX_SHARE = 0.6;

/** A dragged width kept inside the panel's bounds for this window. */
export function clampOjPanelWidth(width: number, viewportWidth: number): number {
	const most = Math.max(
		OJ_PANEL_MIN_PX,
		Math.min(OJ_PANEL_MAX_PX, Math.floor(viewportWidth * OJ_PANEL_MAX_SHARE))
	);
	return Math.round(Math.min(most, Math.max(OJ_PANEL_MIN_PX, width)));
}

/** Set the panel width (null for its own) and or the dock, as the DJ does; a width out of bounds throws. */
export function setOjPanel(change: {
	width?: number | null | undefined;
	docked?: boolean | undefined;
}): void {
	const width = change.width;
	if (width !== undefined && width !== null) {
		if (!Number.isFinite(width) || width < OJ_PANEL_MIN_PX || width > OJ_PANEL_MAX_PX)
			throw new RangeError(
				`OJ panel width must be ${OJ_PANEL_MIN_PX} to ${OJ_PANEL_MAX_PX} px, got ${width}`
			);
	}
	ojSidebar.panel = {
		width: width === undefined ? ojSidebar.panel.width : width === null ? null : Math.round(width),
		docked: change.docked ?? ojSidebar.panel.docked
	};
	saveOjPlaces();
}

//----- remembered places

/** This computer's OJ places; kept apart from the shared prefs so the hot prefs file is untouched. */
export const OJ_PLACES_STORAGE_KEY = 'opendj.oj.places';

function storage(): Storage | null {
	return typeof localStorage === 'undefined' ? null : localStorage;
}

/** Read once at start; a damaged value is reported and dropped, so OJ falls back to his default place. */
export function loadOjPlaces(): void {
	const raw = storage()?.getItem(OJ_PLACES_STORAGE_KEY) ?? null;
	if (raw === null) return;
	try {
		const parsed = JSON.parse(raw) as {
			icon?: unknown;
			popover?: unknown;
			chatView?: unknown;
			panelWidth?: unknown;
			docked?: unknown;
		};
		ojSidebar.icon = parsed.icon == null ? null : parsePoint(parsed.icon, 'stored icon place');
		ojSidebar.popover =
			parsed.popover == null ? null : parsePoint(parsed.popover, 'stored popover place');
		if (parsed.chatView === 'panel' || parsed.chatView === 'popover')
			ojSidebar.chatView = parsed.chatView;
		const width = parsed.panelWidth;
		ojSidebar.panel = {
			width:
				typeof width === 'number' && width >= OJ_PANEL_MIN_PX && width <= OJ_PANEL_MAX_PX
					? width
					: null,
			docked: parsed.docked === true
		};
	} catch (error) {
		console.error(`OJ places in ${OJ_PLACES_STORAGE_KEY} are unreadable; using defaults`, error);
		storage()?.removeItem(OJ_PLACES_STORAGE_KEY);
	}
}

function saveOjPlaces(): void {
	storage()?.setItem(
		OJ_PLACES_STORAGE_KEY,
		JSON.stringify({
			icon: ojSidebar.icon,
			popover: ojSidebar.popover,
			chatView: ojSidebar.chatView,
			panelWidth: ojSidebar.panel.width,
			docked: ojSidebar.panel.docked
		})
	);
}

/** Keep a place the DJ dragged to or an agent set; the mount clamps it into the window. */
export function setOjPlace(which: OjPlaced, at: OjPoint): void {
	ojSidebar[which] = { x: Math.round(at.x), y: Math.round(at.y) };
	saveOjPlaces();
}

//----- views

/** What had focus when a chat view opened; closing hands focus back to it. */
let opener: HTMLElement | null = null;

function activeElement(): HTMLElement | null {
	if (typeof document === 'undefined') return null;
	return document.activeElement instanceof HTMLElement ? document.activeElement : null;
}

export function setOjView(next: OjView): void {
	const wasChat = ojSidebar.open;
	const isChat = next === 'popover' || next === 'panel';
	if (isChat && !wasChat) opener = activeElement();
	if (isChat && ojSidebar.chatView !== next) {
		ojSidebar.chatView = next;
		saveOjPlaces();
	}
	if (isChat) ojSidebar.activity = { ...ojSidebar.activity, unread: 0 };
	ojSidebar.view = next;
	ojSidebar.open = isChat;
	if (wasChat && !isChat) {
		settleFocusOnClose(opener, activeElement);
		opener = null;
	}
}

/** Open the last chat view, or close a chat view to the icon (OJ stays on screen once opened). */
export function setOjSidebarOpen(next: boolean): void {
	if (next === ojSidebar.open) return;
	setOjView(next ? ojSidebar.chatView : 'icon');
}

export function toggleOjSidebar(): void {
	setOjSidebarOpen(!ojSidebar.open);
}

/** The live panel reports what OJ is doing; a new answer while no chat view shows counts as unread. */
let lastAnswers = 0;

export function reportOjActivity(busy: boolean, held: number, answers: number): void {
	const seen = lastAnswers;
	lastAnswers = answers;
	const fresh = ojSidebar.open || answers < seen ? 0 : answers - seen;
	const unread = ojSidebar.open ? 0 : ojSidebar.activity.unread + fresh;
	const now = ojSidebar.activity;
	if (now.busy === busy && now.held === held && now.unread === unread) return;
	ojSidebar.activity = { busy, held, unread };
}

//----- agent control of the mounted panel (#15164)

/** What an agent can do in the panel, exactly as a person does: type and send, answer a held action, start over. */
export interface OjPanelControl {
	/** Rejects with a plain sentence when the panel cannot take a message; waits for a just-opened panel's status. */
	send(text: string, options?: { holdAll?: boolean }): Promise<void> | void;
	/** Throws when `callId` is not a held action. */
	answer(callId: string, decision: 'approve' | 'decline'): void;
	newChat(): void;
	/** OJ3: start pressing a reply button by its snapshot id; throws when no such button or it is spent. Its outcome is the button's status in the snapshot. */
	press(id: string): Promise<void> | void;
	snapshot(): OjConversationSnapshot;
}

let panel: OjPanelControl | null = null;

/** The live panel registers on mount; the returned function unregisters it. */
export function registerOjPanel(control: OjPanelControl): () => void {
	panel = control;
	return () => {
		if (panel === control) panel = null;
	};
}

/** Longest an agent command waits for the panel's lazily loaded code after opening it. */
export const OJ_PANEL_WAIT_MS = 10_000;

/** Open the sidebar if needed and wait for the panel to mount; an agent command then drives it. */
export async function openOjPanel(waitMs: number = OJ_PANEL_WAIT_MS): Promise<OjPanelControl> {
	setOjSidebarOpen(true);
	const deadline = Date.now() + waitMs;
	while (panel === null) {
		if (Date.now() > deadline) {
			throw new Error(
				`the OJ panel did not load within ${waitMs / 1000} s; is the assistant.sidebar flag on?`
			);
		}
		await new Promise((resolve) => setTimeout(resolve, 50));
	}
	return panel;
}

/** Plain, cloneable copy for `queryPerformanceState().oj` (#12029) and the UI mirror (#15164). */
export function ojSidebarSnapshot(): {
	open: boolean;
	view: OjView;
	icon: OjRect | null;
	popover: OjRect | null;
	activity: { busy: boolean; held: number; unread: number };
	panel: { width: number | null; docked: boolean };
	conversation: OjConversationSnapshot | null;
} {
	return {
		open: ojSidebar.open,
		view: ojSidebar.view,
		icon: ojSidebar.drawn.icon ? { ...ojSidebar.drawn.icon } : null,
		popover: ojSidebar.drawn.popover ? { ...ojSidebar.drawn.popover } : null,
		activity: { ...ojSidebar.activity },
		panel: { ...ojSidebar.panel },
		conversation: panel?.snapshot() ?? null
	};
}
