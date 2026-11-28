/**
 * OJ-SKILLS: the one place every door (the OJ panel's Skills button, OJ's "Open in editor" reply
 * button, a `view_open` jump) opens the skills editor from, wired to the real window, playing
 * state and toasts. The sheet's open state lives here so its host can sit anywhere.
 */
import { anyDeckPlaying } from '$lib/rb/playing-gate';
import { controlShellWindow, electronBridge } from '$lib/shell/native-shell';
import { pushToast } from '$lib/stores.svelte';
import { defaultWindowRect, loadRect, windowFeatures } from './editor-rect';
import {
	SKILLS_CHANNEL,
	SKILLS_WINDOW_LABEL,
	rememberPendingSkill,
	takePendingSkill,
	SKILLS_WINDOW_TARGET,
	openSkillsEditor,
	type SkillsSurface
} from './open-editor';

export const skillsSheet = $state<{ open: boolean; name: string | null }>({
	open: false,
	name: null
});

export function closeSkillsSheet(): void {
	skillsSheet.open = false;
}

/** Message an open editor window: `{ show: name }`. */
export function announceSkill(name: string | null): void {
	if (typeof BroadcastChannel === 'undefined') return;
	const channel = new BroadcastChannel(SKILLS_CHANNEL);
	channel.postMessage({ show: name });
	channel.close();
}

/**
 * The desktop shell's own `oj-skills` window. False when this is no desktop shell or the shell
 * predates the label (it refuses with "unknown window label"); any other failure is thrown.
 */
async function openShellSkillsWindow(name: string | null): Promise<boolean> {
	const windows = electronBridge(globalThis)?.windows;
	if (windows === undefined) return false;
	const alreadyOpen = (await windows.list?.())?.includes(SKILLS_WINDOW_LABEL) ?? false;
	if (name !== null && !alreadyOpen) rememberPendingSkill(name);
	try {
		await controlShellWindow('open', SKILLS_WINDOW_LABEL);
		return true;
	} catch (error) {
		takePendingSkill();
		if (String(error).includes('unknown window label')) return false;
		throw error;
	}
}

/** The pop-out's remembered size and place, else 80 percent of the screen tall. */
function popupFeatures(): string {
	const screenSize = { width: window.screen.availWidth, height: window.screen.availHeight };
	return windowFeatures(loadRect('window') ?? defaultWindowRect(screenSize));
}

export function openSkills(
	name: string | null = null,
	prefer: 'window' | 'sheet' = 'window'
): Promise<SkillsSurface> {
	return openSkillsEditor(name, {
		pathname: () => window.location.pathname,
		anyDeckPlaying,
		openShellWindow: prefer === 'window' ? () => openShellSkillsWindow(name) : null,
		openPopup: (href) =>
			prefer === 'window' ? window.open(href, SKILLS_WINDOW_TARGET, popupFeatures()) : null,
		announce: announceSkill,
		showSheet: (n) => {
			skillsSheet.name = n;
			skillsSheet.open = true;
		},
		refuse: (message) => pushToast(message, 'warn')
	});
}
