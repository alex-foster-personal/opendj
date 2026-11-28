import type { Meta, StoryObj } from '@storybook/sveltekit';

import OjGlassGraphic from './OjGlassGraphic.svelte';
import { ojGlassClasses } from './oj-glass-gestures';
import { OJ_MOTION_FULL } from './oj-glass-motion';

/** The OJ glass SVG drawing on its own, with the classes its parent derives. */
const meta = {
	title: 'Components/OjGlassGraphic',
	component: OjGlassGraphic,
	tags: ['autodocs'],
	args: {
		classes: ojGlassClasses('idle', null, OJ_MOTION_FULL).join(' '),
		state: 'idle',
		bubbles: true,
		effective: OJ_MOTION_FULL,
		size: 96,
		clipId: 'oj-glass-story-graphic'
	}
} satisfies Meta<typeof OjGlassGraphic>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Idle: Story = {};
export const Slosh: Story = {
	args: { state: 'slosh', classes: ojGlassClasses('slosh', null, OJ_MOTION_FULL).join(' ') }
};
export const Smile: Story = {
	args: { state: 'smile', classes: ojGlassClasses('smile', null, OJ_MOTION_FULL).join(' ') }
};
/** A physical slosh: OJ travelled left (the panel slid in), so the right side of the juice rises. */
export const Sloshing: Story = { args: { sloshing: true, sloshDir: -1 } };
/** The launch gauge: the same glass half full. */
export const HalfFull: Story = { args: { level: 0.5, bubbles: false } };
/** Any of the five Wave 1 glasses by key; Pulp Pixel (Glass R) is the default. */
export const Tumbler: Story = { args: { variant: 'tumbler' } };
