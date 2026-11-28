import type { Meta, StoryObj } from '@storybook/sveltekit';
import BoothMasterLine from './BoothMasterLine.svelte';

// B2BROOM-01, B2BBOOTH-58: this laptop's master (the Speakers switch) as a readout, with the
// control laptop's reminder that its headphone cue is independent.
const meta = {
	title: 'Components/BoothMasterLine',
	component: BoothMasterLine,
	tags: ['autodocs'],
	args: {
		master: {
			text: 'Master: speakers on',
			title: 'This laptop plays the room (the Speakers switch at the top of the panel)',
			hint: null
		}
	}
} satisfies Meta<typeof BoothMasterLine>;

export default meta;
type Story = StoryObj<typeof meta>;

/** The audio laptop, playing the room. */
export const AudioLaptop: Story = {};
/** The control laptop: speakers off, cue reminder shown. */
export const ControlLaptop: Story = {
	args: {
		master: {
			text: 'Master: speakers off',
			title: 'This laptop is not playing the room',
			hint: 'Your headphone cue is independent of the room'
		}
	}
};
/** Speakers state not reported yet. */
export const Unknown: Story = {
	args: {
		master: { text: 'Master: unknown', title: 'The Speakers state is not known yet', hint: null }
	}
};
