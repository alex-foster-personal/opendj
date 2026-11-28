import type { Meta, StoryObj } from '@storybook/sveltekit';

import OjFloatingIcon from './OjFloatingIcon.svelte';

/** OJ minimised (OJ-MON16): his glass floating over the page; click opens the popover. */
const meta = {
	title: 'Components/OjFloatingIcon',
	component: OjFloatingIcon,
	tags: ['autodocs'],
	args: {
		rect: { x: 24, y: 24, w: 64, h: 64 },
		busy: false,
		held: 0,
		unread: 0,
		motion: { idleGestures: true, bubbles: true, fillMode: 'animated' },
		onopen: () => {},
		onmove: () => {},
		ondrop: () => {}
	}
} satisfies Meta<typeof OjFloatingIcon>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Idle: Story = {};
export const Working: Story = { args: { busy: true } };
export const Unread: Story = { args: { unread: 3 } };
export const ActionWaiting: Story = { args: { held: 1 } };
export const Still: Story = {
	args: { motion: { idleGestures: false, bubbles: false, fillMode: 'static' } }
};
