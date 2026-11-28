// Extra labelled windows: the library at /second-screen (issue #10300) and
// OJ's skills editor at /oj/skills (OJ-SKILLS). Pure helpers live here so
// node:test can cover monitor pick, the window registry and saved geometry
// without launching Electron.

export const SECOND_SCREEN_WINDOW_LABEL = 'second-screen';
export const SECOND_SCREEN_MENU_LABEL = 'Library on second screen';
export const SECOND_SCREEN_ACCELERATOR = 'CmdOrCtrl+Shift+L';
export const SECOND_SCREEN_ROUTE = '/second-screen';
export const OJ_SKILLS_WINDOW_LABEL = 'oj-skills';
export const OJ_SKILLS_ROUTE = '/oj/skills';
export const OJ_SKILLS_TITLE = 'Open DJ - OJ skills';
export const EXTRA_WINDOW_LABELS = [SECOND_SCREEN_WINDOW_LABEL, OJ_SKILLS_WINDOW_LABEL] as const;
export type ExtraWindowLabel = (typeof EXTRA_WINDOW_LABELS)[number];
export const WINDOW_LABELS_STATE_FILE = 'window-labels.json';
/** The skills editor's first size: this wide (or the screen), 80 percent of the screen tall. */
export const OJ_SKILLS_WIDTH = 1120;
export const OJ_SKILLS_HEIGHT_SHARE = 0.8;

export type WindowAction = 'open' | 'close' | 'focus';

export interface Rect {
	x: number;
	y: number;
	width: number;
	height: number;
}

export interface DisplayLike {
	id: number;
	bounds: Rect;
	workArea: Rect;
}

export type SavedGeometry = Rect;

export interface SecondScreenWindow {
	focus(): void;
	close(): void;
	isDestroyed(): boolean;
}

export interface SecondScreenDeps {
	origin(): string | null;
	mainBounds(): Rect;
	displays(): { items: readonly DisplayLike[]; primaryId: number };
	createWindow(opts: { label: ExtraWindowLabel; bounds: Rect; url: string; onClosed: () => void }): SecondScreenWindow;
	loadGeometry(label: string): SavedGeometry | null;
	saveGeometry(label: string, geometry: SavedGeometry): void;
}

export function extraWindowUrl(origin: string, route: string): string {
	return `${origin.replace(/\/$/, '')}${route}`;
}

export function secondScreenUrl(origin: string): string {
	return extraWindowUrl(origin, SECOND_SCREEN_ROUTE);
}

export function unknownWindowLabelMessage(label: string): string {
	return `unknown window label ${JSON.stringify(label)}; known: ${EXTRA_WINDOW_LABELS.join(', ')}`;
}

const isExtraWindowLabel = (label: unknown): label is ExtraWindowLabel =>
	(EXTRA_WINDOW_LABELS as readonly unknown[]).includes(label);

export function parseWindowIpcArgs(action: unknown, label: unknown): { action: WindowAction; label: ExtraWindowLabel } {
	if (action !== 'open' && action !== 'close' && action !== 'focus') {
		throw new Error(`window action must be open, close or focus, got ${String(action)}`);
	}
	if (!isExtraWindowLabel(label)) {
		throw new Error(unknownWindowLabelMessage(String(label)));
	}
	return { action, label };
}

/** The display that does not contain the main window's centre, or the primary. */
export function pickSecondScreenDisplay(
	displays: readonly DisplayLike[],
	mainBounds: Rect,
	primaryId: number
): DisplayLike {
	if (displays.length === 0) {
		throw new Error('no displays are available for the second screen');
	}
	const centerX = mainBounds.x + mainBounds.width / 2;
	const centerY = mainBounds.y + mainBounds.height / 2;
	const containsCenter = (display: DisplayLike): boolean => {
		const box = display.bounds;
		return centerX >= box.x && centerX < box.x + box.width && centerY >= box.y && centerY < box.y + box.height;
	};
	const other = displays.find((display) => !containsCenter(display));
	if (other !== undefined) return other;
	const primary = displays.find((display) => display.id === primaryId);
	if (primary !== undefined) return primary;
	const first = displays[0];
	if (first === undefined) throw new Error('no displays are available for the second screen');
	return first;
}

/** The display holding the main window's centre (the one the DJ is looking at), or the primary. */
export function displayUnderMain(displays: readonly DisplayLike[], mainBounds: Rect, primaryId: number): DisplayLike {
	const centerX = mainBounds.x + mainBounds.width / 2;
	const centerY = mainBounds.y + mainBounds.height / 2;
	const under = displays.find(({ bounds: b }) => centerX >= b.x && centerX < b.x + b.width && centerY >= b.y && centerY < b.y + b.height);
	const chosen = under ?? displays.find((display) => display.id === primaryId) ?? displays[0];
	if (chosen === undefined) throw new Error('no displays are available for the skills editor');
	return chosen;
}

/** Saved geometry, else 1120 wide (or the work area) and 80 percent tall, centred on the work area. */
export function placeOjSkills(saved: SavedGeometry | null, workArea: Rect): Rect {
	if (saved !== null) return { x: saved.x, y: saved.y, width: saved.width, height: saved.height };
	const width = Math.min(OJ_SKILLS_WIDTH, workArea.width);
	const height = Math.round(workArea.height * OJ_SKILLS_HEIGHT_SHARE);
	return {
		x: workArea.x + Math.round((workArea.width - width) / 2),
		y: workArea.y + Math.round((workArea.height - height) / 2),
		width,
		height
	};
}

export function placeSecondScreen(saved: SavedGeometry | null, workArea: Rect): Rect {
	if (saved === null) return { x: workArea.x, y: workArea.y, width: workArea.width, height: workArea.height };
	return { x: saved.x, y: saved.y, width: saved.width, height: saved.height };
}

export function parseWindowLabelsState(raw: string): Record<string, SavedGeometry> {
	if (raw.trim() === '') return {};
	const document = JSON.parse(raw) as unknown;
	if (document === null || typeof document !== 'object' || Array.isArray(document)) return {};
	const labels = (document as { labels?: unknown }).labels;
	if (labels === null || typeof labels !== 'object' || Array.isArray(labels)) return {};
	const out: Record<string, SavedGeometry> = {};
	for (const [label, value] of Object.entries(labels)) {
		if (value === null || typeof value !== 'object') continue;
		const row = value as Partial<SavedGeometry>;
		if (
			typeof row.x !== 'number' ||
			typeof row.y !== 'number' ||
			typeof row.width !== 'number' ||
			typeof row.height !== 'number'
		) {
			continue;
		}
		out[label] = {
			x: row.x,
			y: row.y,
			width: row.width,
			height: row.height
		};
	}
	return out;
}

export function serializeWindowLabelsState(labels: Record<string, SavedGeometry>): string {
	return `${JSON.stringify({ version: 1, labels }, null, 2)}\n`;
}

/**
 * One labelled extra window: opening twice focuses the open one, close leaves saving geometry to the
 * window's own close listener (one writer). Subclasses say where the window goes.
 */
export abstract class LabelledWindowController {
	private current: SecondScreenWindow | null = null;

	constructor(
		readonly label: ExtraWindowLabel,
		private readonly route: string,
		protected readonly deps: SecondScreenDeps
	) {}

	/** Where the window opens, from saved geometry and the displays. */
	protected abstract bounds(): Rect;

	control(action: WindowAction, label: string): void {
		const parsed = parseWindowIpcArgs(action, label);
		if (parsed.label !== this.label) throw new Error(`window ${parsed.label} sent to the ${this.label} controller`);
		if (parsed.action === 'close') {
			this.close();
			return;
		}
		this.open();
		if (parsed.action === 'focus') this.current?.focus();
	}

	open(): void {
		if (this.current !== null && !this.current.isDestroyed()) {
			this.current.focus();
			return;
		}
		const origin = this.deps.origin();
		if (origin === null || origin === '') {
			throw new Error(`the engine origin is not ready; the ${this.label} window cannot open yet`);
		}
		this.current = this.deps.createWindow({
			label: this.label,
			bounds: this.bounds(),
			url: extraWindowUrl(origin, this.route),
			onClosed: () => {
				this.current = null;
			}
		});
	}

	close(): void {
		const win = this.current;
		if (win === null || win.isDestroyed()) {
			this.current = null;
			return;
		}
		// The window's own 'close' listener saves geometry (one writer), so closing here does not.
		win.close();
	}

	isOpen(): boolean {
		return this.current !== null && !this.current.isDestroyed();
	}
}

/** The library on the display the main window is not on. */
export class SecondScreenController extends LabelledWindowController {
	constructor(deps: SecondScreenDeps) {
		super(SECOND_SCREEN_WINDOW_LABEL, SECOND_SCREEN_ROUTE, deps);
	}

	protected bounds(): Rect {
		const { items, primaryId } = this.deps.displays();
		const picked = pickSecondScreenDisplay(items, this.deps.mainBounds(), primaryId);
		return placeSecondScreen(this.deps.loadGeometry(SECOND_SCREEN_WINDOW_LABEL), picked.workArea);
	}
}

/** OJ's skills editor, on the display the main window is on, its size and place remembered. */
export class OjSkillsWindowController extends LabelledWindowController {
	constructor(deps: SecondScreenDeps) {
		super(OJ_SKILLS_WINDOW_LABEL, OJ_SKILLS_ROUTE, deps);
	}

	protected bounds(): Rect {
		const { items, primaryId } = this.deps.displays();
		const display = displayUnderMain(items, this.deps.mainBounds(), primaryId);
		return placeOjSkills(this.deps.loadGeometry(OJ_SKILLS_WINDOW_LABEL), display.workArea);
	}
}
