import type { SettingDef } from './catalog-types';

// LAUNCH-MON16. Split out of catalog.ts, which sits at the frontend file-size gate.
export const START_MENU_SKIP_SETTING: SettingDef = {
	id: 'start_menu_skip',
	label: 'Skip the start menu',
	group: 'performance',
	keywords: ['start', 'menu', 'launch', 'mode', 'practice', 'gig', 'library', 'player', 'open'],
	title: 'Open the last mode directly after the launch screen, without the start menu',
	detail:
		'Off by default. When on, the app opens the mode you used last (Practice, Gig, Library or Player) straight after the launch screen instead of showing the start menu.',
	implemented: true,
	control: { kind: 'boolean' }
};
