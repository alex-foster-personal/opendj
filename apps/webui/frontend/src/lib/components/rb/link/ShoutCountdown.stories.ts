import type { Meta, StoryObj } from '@storybook/sveltekit';
import ShoutCountdown from './ShoutCountdown.svelte';

// LINK-104 / LINK-105: the 3, 2, 1 beside a self-dismissing bubble's x; calls ondone at 3 s.
const meta = {
	title: 'Components/ShoutCountdown',
	component: ShoutCountdown,
	tags: ['autodocs'],
	args: { what: 'shout', ondone: () => {} }
} satisfies Meta<typeof ShoutCountdown>;

export default meta;
type Story = StoryObj<typeof meta>;

/** A partner shout bubble. */
export const Shout: Story = {};
/** A track request bubble. */
export const Request: Story = { args: { what: 'track request' } };
