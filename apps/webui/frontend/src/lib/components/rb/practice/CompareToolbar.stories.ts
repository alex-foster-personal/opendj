import type { Meta, StoryObj } from '@storybook/sveltekit';

import CompareToolbar from './CompareToolbar.svelte';

const noop = () => {};

const meta = {
	title: 'Components/Rb/Practice/CompareToolbar',
	component: CompareToolbar,
	tags: ['autodocs'],
	args: {
		uiMode: 'split',
		opacityPct: 50,
		pxPerMmText: '12.3',
		dispatch: noop,
		onPickFile: noop
	}
} satisfies Meta<typeof CompareToolbar>;

export default meta;
type Story = StoryObj<typeof meta>;

export const SideBySide: Story = {};

export const Overlay: Story = {
	args: { uiMode: 'overlay', opacityPct: 40 }
};
