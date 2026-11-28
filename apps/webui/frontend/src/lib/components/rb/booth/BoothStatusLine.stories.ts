import type { Meta, StoryObj } from '@storybook/sveltekit';
import BoothStatusLine from './BoothStatusLine.svelte';
import type { BoothScreen } from './booth-view';

// B2BBOOTH-50, 51: the booth's state, this laptop's role and which laptop is the AUDIO laptop,
// with the switch; inert with the engine's reason.
const live: BoothScreen = {
	door: null,
	shown: true,
	inert: null,
	state: {
		text: 'BOOTH LIVE',
		title: 'The shared booth is live on both laptops: four decks, either DJ grabs any unit',
		tone: 'live'
	},
	role: { text: 'CONTROL', title: 'This laptop sends control; the partner plays the room' },
	audio: { text: 'AUDIO: Steve', title: "Steve's laptop plays the room" },
	audioSwitch: {
		to: 'inviter',
		label: 'MAKE THIS THE AUDIO LAPTOP',
		title: 'Move the room audio to this laptop',
		disabled: null
	},
	lock: null,
	master: null,
	units: []
};

const meta = {
	title: 'Components/BoothStatusLine',
	component: BoothStatusLine,
	tags: ['autodocs'],
	args: { screen: live, settingsNote: null, onswitch: () => {} }
} satisfies Meta<typeof BoothStatusLine>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Live, this laptop is control. */
export const Live: Story = {};
/** Opening: waiting for the partner's engine. */
export const Opening: Story = {
	args: {
		screen: {
			...live,
			inert: "Waiting for the partner's engine",
			state: {
				text: 'BOOTH OPENING',
				title: "This laptop's engine is opening the booth: waiting for the partner's engine",
				tone: 'opening'
			},
			role: null,
			audio: null,
			audioSwitch: null
		}
	}
};
/** Degraded, with a settings note. */
export const Degraded: Story = {
	args: {
		screen: {
			...live,
			state: {
				text: 'BOOTH DEGRADED',
				title:
					"The booth is live but the partner's engine is not answering well: what shows may lag",
				tone: 'degraded'
			},
			audioSwitch: { ...live.audioSwitch!, disabled: "The partner's engine is not answering" }
		},
		settingsNote: 'Settings change refused: partner_unreachable'
	}
};
