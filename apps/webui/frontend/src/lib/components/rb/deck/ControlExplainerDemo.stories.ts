import type { Meta, StoryObj } from '@storybook/sveltekit';

import ControlExplainerDemo from './ControlExplainerDemo.svelte';

/**
 * The looping mini animation shown inside the ControlExplainer popover. Pure
 * props: one `demo` value picks the animation. One story per demo value.
 */
const meta = {
	title: 'Components/Deck/ControlExplainerDemo',
	component: ControlExplainerDemo,
	tags: ['autodocs'],
	argTypes: {
		demo: {
			control: 'select',
			options: [
				'cue',
				'slip',
				'split-view',
				'link',
				'fx',
				'2-deck-view',
				'headphone-mix',
				'headphone-mode',
				'headphone-practice',
				'headphone-split'
			]
		}
	},
	args: { demo: 'cue' }
} satisfies Meta<typeof ControlExplainerDemo>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Cue button jumps the playhead back to the cue mark. */
export const Cue: Story = { args: { demo: 'cue' } };

/** Slip mode keeps the underlying track running during a hold. */
export const Slip: Story = { args: { demo: 'slip' } };

/** Split view of the two deck waveforms. */
export const SplitView: Story = { args: { demo: 'split-view' } };

/** Linked decks moving together. */
export const Link: Story = { args: { demo: 'link' } };

/** Effect sweep. */
export const Fx: Story = { args: { demo: 'fx' } };

/** Two-deck view layout. */
export const TwoDeckView: Story = { args: { demo: '2-deck-view' } };

/** Headphone mix between cue and master. */
export const HeadphoneMix: Story = { args: { demo: 'headphone-mix' } };

/** Headphone mode toggle. */
export const HeadphoneMode: Story = { args: { demo: 'headphone-mode' } };

/** Headphone practice routing. */
export const HeadphonePractice: Story = { args: { demo: 'headphone-practice' } };

/** Headphone split routing. */
export const HeadphoneSplit: Story = { args: { demo: 'headphone-split' } };
