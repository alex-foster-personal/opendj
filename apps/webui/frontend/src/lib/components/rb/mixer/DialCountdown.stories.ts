import type { Meta, StoryObj } from '@storybook/sveltekit';

import DialCountdown from './DialCountdown.svelte';

/**
 * Pure props: the countdown beside a queued dial or fader move's ghost. The
 * number is the beats (or seconds, with no beatgrid) left; the ring fills once
 * per beat, or once per second.
 */
const meta = {
	title: 'Mixer/DialCountdown',
	component: DialCountdown,
	tags: ['autodocs'],
	args: {
		countdown: { label: '3', left: 3, unit: 'beats', period_ms: 500 },
		testId: 'dialq-countdown-story'
	}
} satisfies Meta<typeof DialCountdown>;
export default meta;
type Story = StoryObj<typeof meta>;

/** Three beats left at 120 BPM: the ring fills every 500 ms. */
export const Beats: Story = {};

/** No beatgrid: counts seconds and says so in its title. */
export const Seconds: Story = {
	args: { countdown: { label: '4s', left: 4, unit: 'seconds', period_ms: 1000 } }
};
