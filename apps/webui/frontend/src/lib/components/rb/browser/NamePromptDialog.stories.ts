import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect, fn, userEvent, within } from 'storybook/test';

import NamePromptDialog from './NamePromptDialog.svelte';

const meta = {
	title: 'Components/Browser/NamePromptDialog',
	component: NamePromptDialog,
	tags: ['autodocs'],
	args: {
		title: 'Save Tag List as playlist',
		initial: 'Tag List',
		onsubmit: fn(),
		oncancel: fn()
	}
} satisfies Meta<typeof NamePromptDialog>;
export default meta;
type Story = StoryObj<typeof meta>;

/** Opens with the suggested name, focused and selected. */
export const Suggested: Story = {
	play: async ({ canvasElement }) => {
		const canvas = within(canvasElement);
		await expect(
			canvas.getByRole('dialog', { name: 'Save Tag List as playlist' })
		).toBeInTheDocument();
		await expect(canvas.getByLabelText('Playlist name')).toHaveValue('Tag List');
	}
};

/** An empty name stays open and says what to do. */
export const EmptyNameRefused: Story = {
	args: { title: 'Save blank list as playlist', initial: '' },
	play: async ({ canvasElement, args }) => {
		const canvas = within(canvasElement);
		await userEvent.click(canvas.getByRole('button', { name: 'Save' }));
		await expect(canvas.getByRole('status')).toHaveTextContent('Type a name for the playlist.');
		await expect(args.onsubmit).not.toHaveBeenCalled();
	}
};
