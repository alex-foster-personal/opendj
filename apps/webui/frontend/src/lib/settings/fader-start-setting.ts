import type { SettingDef } from './catalog-types';

// MIXUX-15649. Split out of catalog.ts, which sits at the frontend file-size gate.
export const FADER_START_SETTING: SettingDef = {
	id: 'fader_start',
	label: 'Fader Start',
	group: 'mixer',
	keywords: ['fader', 'start', 'channel', 'cue', 'play', 'rekordbox'],
	title: 'Channel fader up from zero plays a cued deck; down to zero returns it to cue',
	detail:
		'Per channel, off by default. With it on, opening the channel fader from zero plays the paused deck when it sits at its cue point, and closing it to zero on a playing deck returns to the cue point, paused. Moves that do not cross zero do nothing. Agents use the fader_start performance command.',
	implemented: true,
	control: {
		kind: 'multi_bool',
		keys: [
			{ id: '1', label: 'CH1', title: 'Fader Start on channel 1' },
			{ id: '2', label: 'CH2', title: 'Fader Start on channel 2' },
			{ id: '3', label: 'CH3', title: 'Fader Start on channel 3' },
			{ id: '4', label: 'CH4', title: 'Fader Start on channel 4' }
		]
	}
};
