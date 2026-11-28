import type { Meta, StoryObj } from '@storybook/sveltekit';
import { fn } from 'storybook/test';

import InspectorKeyWheel from './InspectorKeyWheel.svelte';

/**
 * The inspector's read-only Camelot wheel for one track: the track's key is
 * current, its compatible keys are lit and the rest dim. Picking a segment
 * hands its key to `onpick`.
 */
const meta = {
	title: 'Components/Library/InspectorKeyWheel',
	component: InspectorKeyWheel,
	tags: ['autodocs'],
	args: {
		trackKey: '8A',
		size: 120,
		onpick: fn()
	}
} satisfies Meta<typeof InspectorKeyWheel>;

export default meta;
type Story = StoryObj<typeof meta>;

/** A keyed track: 8A current, its neighbours lit. */
export const Keyed: Story = {};

/** No key yet: an inert wheel titled "No key". */
export const NoKey: Story = { args: { trackKey: null } };

/** The same wheel at a larger size. */
export const Large: Story = { args: { size: 240 } };
