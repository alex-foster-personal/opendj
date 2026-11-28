import type { Meta, StoryObj } from '@storybook/sveltekit';
import BoothDoor from './BoothDoor.svelte';

// B2BBOOTH-121: the shared booth's front door, START SHARED BOOTH with the room audio choice
// while the booth is off, LEAVE BOOTH while it is open, and the engine's refusal of either.
const audio = {
	value: 'this' as const,
	title: 'Which laptop plays the room: this one or the partner',
	options: [
		{ value: 'this' as const, label: 'This laptop' },
		{ value: 'partner' as const, label: 'Partner laptop' }
	],
	disabled: null
};

const meta = {
	title: 'Components/BoothDoor',
	component: BoothDoor,
	tags: ['autodocs'],
	args: {
		door: {
			start: {
				label: 'START SHARED BOOTH',
				title: 'Open a shared four-deck booth with your paired partner',
				disabled: null
			},
			audio,
			leave: null,
			note: null
		},
		onstart: () => {},
		onleave: () => {},
		onaudio: () => {}
	}
} satisfies Meta<typeof BoothDoor>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Booth off, paired: START with the room audio choice. */
export const Closed: Story = {};
/** Booth open: only LEAVE BOOTH. */
export const Open: Story = {
	args: {
		door: {
			start: null,
			audio: null,
			leave: {
				label: 'LEAVE BOOTH',
				title: 'Close the shared booth on both laptops',
				disabled: null
			},
			note: null
		}
	}
};
/** Not paired yet: START is disabled with the reason. */
export const NotPaired: Story = {
	args: {
		door: {
			start: {
				label: 'START SHARED BOOTH',
				title: 'Open a shared four-deck booth with your paired partner',
				disabled: 'Pair with a partner on the B2B PARTNER tab first'
			},
			audio: { ...audio, disabled: 'Pair with a partner first' },
			leave: null,
			note: null
		}
	}
};
/** The engine refused the last start. */
export const Refused: Story = {
	args: {
		door: {
			start: {
				label: 'START SHARED BOOTH',
				title: 'Open a shared four-deck booth with your paired partner',
				disabled: null
			},
			audio,
			leave: null,
			note: {
				text: 'refused: partner_busy',
				title: "The partner's engine refused the booth: it is already in another booth"
			}
		}
	}
};
