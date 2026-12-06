import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect } from 'storybook/test';

import ModeThumbnail from './ModeThumbnail.svelte';

/** App-mode floor-plan picture, one per mode (MODES-SAT5). Decorative: aria-hidden. */
const meta = {
	title: 'Components/Rb/ModeThumbnail',
	component: ModeThumbnail,
	tags: ['autodocs', 'capture-canvas-width'],
	args: { iconId: 'library' }
} satisfies Meta<typeof ModeThumbnail>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Library: Story = {
	args: { iconId: 'library' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('mode-thumbnail', 'library');
	}
};
export const Practice: Story = {
	args: { iconId: 'practice' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('practice');
	}
};
/** The start menu card size. */
export const PracticeWide: Story = {
	args: { iconId: 'practice', size: 'wide' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('wide');
		await expect(tile?.querySelector('svg')).not.toBeNull();
	}
};
/** The Player bar's 32 x 32 tile. */
export const TrackifySquare: Story = {
	args: { iconId: 'trackify', size: 'square' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('square');
	}
};
export const Gig: Story = {
	args: { iconId: 'gig' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('gig');
	}
};
export const Trackify: Story = {
	args: { iconId: 'trackify' },
	play: async ({ canvasElement }) => {
		const tile = canvasElement.querySelector<HTMLElement>('.mode-thumbnail');
		await expect(tile).toHaveClass('trackify');
	}
};
