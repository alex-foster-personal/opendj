/**
 * The start menu (Mon 16 Nov 2026): four app modes in the owner's order,
 * keyboard first. Pure: no DOM, no $state.
 *
 * Ids and routes are the APP_MODES ones (stored in ui-prefs), in APP_MODES'
 * order: Practice, Gig, Library, Player (MODES-SAT5, the same order everywhere).
 *
 * PERFMODE-16456: Practice and Gig sit side by side under one Performance
 * heading (they are one surface in two configs); Library and Player under Library.
 */
import { APP_MODES, type AppMode, type AppModeGroup, type AppModeId } from '$lib/rb/app-mode';

export const START_MENU_ORDER: readonly AppModeId[] = APP_MODES.map((mode) => mode.id);

export function startMenuModes(): AppMode[] {
	return [...APP_MODES];
}

export const START_MENU_GROUP_LABELS: Readonly<Record<AppModeGroup, string>> = {
	performance: 'Performance',
	library: 'Library'
};

export interface StartMenuGroup {
	group: AppModeGroup;
	label: string;
	/** Each mode with its 1-based menu key. */
	modes: { mode: AppMode; key: number }[];
}

/** The menu's modes as consecutive runs of one group; throws if a group is split. */
export function startMenuGroups(): StartMenuGroup[] {
	const groups: StartMenuGroup[] = [];
	startMenuModes().forEach((mode, index) => {
		const last = groups.at(-1);
		if (last !== undefined && last.group === mode.group) {
			last.modes.push({ mode, key: index + 1 });
			return;
		}
		if (groups.some((g) => g.group === mode.group)) {
			throw new Error(`start menu splits the ${mode.group} group: keep its modes adjacent`);
		}
		groups.push({
			group: mode.group,
			label: START_MENU_GROUP_LABELS[mode.group],
			modes: [{ mode, key: index + 1 }]
		});
	});
	return groups;
}

export function isAppModeId(value: unknown): value is AppModeId {
	return typeof value === 'string' && (START_MENU_ORDER as readonly string[]).includes(value);
}

export type StartMenuKeyResult =
	{ kind: 'highlight'; mode: AppModeId } | { kind: 'open'; mode: AppModeId } | { kind: 'none' };

/** What one key does on the menu. Arrows wrap; 1 to 4 open directly; Enter, Space and Esc open the highlighted mode. */
export function startMenuKey(highlighted: AppModeId, key: string): StartMenuKeyResult {
	const index = START_MENU_ORDER.indexOf(highlighted);
	if (index < 0) throw new Error(`start menu highlight is not a mode: ${highlighted}`);
	const count = START_MENU_ORDER.length;
	if (key === 'ArrowRight' || key === 'ArrowDown') {
		return { kind: 'highlight', mode: START_MENU_ORDER[(index + 1) % count] };
	}
	if (key === 'ArrowLeft' || key === 'ArrowUp') {
		return { kind: 'highlight', mode: START_MENU_ORDER[(index - 1 + count) % count] };
	}
	if (key === 'Enter' || key === ' ' || key === 'Escape')
		return { kind: 'open', mode: highlighted };
	const digit = Number.parseInt(key, 10);
	if (String(digit) === key && digit >= 1 && digit <= count) {
		return { kind: 'open', mode: START_MENU_ORDER[digit - 1] };
	}
	return { kind: 'none' };
}
