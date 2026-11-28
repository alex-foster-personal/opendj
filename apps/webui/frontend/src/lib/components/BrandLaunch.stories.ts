import type { Meta, StoryObj } from '@storybook/sveltekit';

import BrandLaunch from './BrandLaunch.svelte';
import { contracts } from './BrandLaunch.contract';

/**
 * The launch screen (OPS-10 / OPS-33 amended Mon 16 Nov 2026): spin, close,
 * wordmark, then OJ's glass fills from real boot milestones. In the app it
 * plays on every launch of the packaged app's main window and lifts on the
 * first library rows; the story pins the end frame of beat 3.
 */
const meta = {
	title: 'Contracts/Root/BrandLaunch',
	component: BrandLaunch,
	tags: ['autodocs'],
	parameters: { layout: 'fullscreen' }
} satisfies Meta<typeof BrandLaunch>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Pinned: Story = contracts.Pinned;
