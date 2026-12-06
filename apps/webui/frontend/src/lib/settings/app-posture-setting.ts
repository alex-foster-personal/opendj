import type { SettingDef } from './catalog-types';

export const APP_POSTURE_SETTING: SettingDef = {
	id: 'app_posture',
	label: 'Resource posture',
	group: 'performance',
	keywords: ['gig', 'prep', 'posture', 'practice', 'live set', 'poll', 'prefetch', 'workers'],
	title:
		'Resource posture follows the mode you choose: Practice and Gig run Gig caps, Library and Player run Prep. Set it here to override until you next choose a mode.',
	detail:
		'Gig lengthens the library fallback poll to 5 minutes, halves background vocals workers, floors audio prefetch at 2 tracks / 24 MiB and keeps the crash rescue snapshots. Prep keeps background work at full speed. Choosing a mode sets it again (MODES-SAT5).',
	implemented: true,
	control: {
		kind: 'enum',
		options: [
			{ value: 'prep', label: 'Prep' },
			{ value: 'gig', label: 'Gig' }
		]
	}
};
