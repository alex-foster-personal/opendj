import type { Meta, StoryObj } from '@storybook/sveltekit';
import SkipLink from './SkipLink.svelte';

// A11Y-16129: the first Tab stop on /performance; hidden until it takes focus.
const meta = {
	title: 'Components/SkipLink',
	component: SkipLink,
	tags: ['autodocs']
} satisfies Meta<typeof SkipLink>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
