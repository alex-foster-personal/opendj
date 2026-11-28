import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect, fn, userEvent, within } from 'storybook/test';

import VFader from './VFader.svelte';

/**
 * #14332 (epic #9365): mixer channel fader at idle positions and under playing
 * and looped flags. Fills its parent height; 1 puts the thumb at the top.
 */
const meta = {
	title: 'Contracts/Mixer/VFader',
	component: VFader,
	tags: ['autodocs'],
	args: {
		value: 0.5,
		onchange: fn(),
		label: 'channel 1 fader',
		deckId: 1,
		playing: false,
		looped: false
	}
} satisfies Meta<typeof VFader>;
export default meta;
type Story = StoryObj<typeof meta>;

function thumbTop(canvasElement: HTMLElement): number {
	const thumb = canvasElement.querySelector<HTMLElement>('.rb-fader-thumb');
	return Number.parseFloat(thumb?.style.top ?? 'NaN');
}

function thumbTravel(canvasElement: HTMLElement): number {
	const fader = canvasElement.querySelector<HTMLElement>('.rb-fader');
	const thumb = canvasElement.querySelector<HTMLElement>('.rb-fader-thumb');
	return Math.max(1, (fader?.clientHeight ?? 0) - (thumb?.offsetHeight ?? 0));
}

/** Idle at 0: thumb at the bottom of its travel. */
export const IdleBottom: Story = {
	args: { value: 0 },
	play: async ({ canvasElement }) => {
		await expect(thumbTop(canvasElement)).toBeGreaterThan(0);
	}
};

/** Idle at 0.5: thumb in the middle. */
export const IdleMiddle: Story = {
	args: { value: 0.5 },
	play: async ({ canvasElement }) => {
		const top = thumbTop(canvasElement);
		await expect(top).toBeGreaterThan(0);
		await expect(Math.abs(top / thumbTravel(canvasElement) - 0.5)).toBeLessThan(0.1);
	}
};

/** Idle at 1: thumb at the top. */
export const IdleTop: Story = {
	args: { value: 1 },
	play: async ({ canvasElement }) => {
		await expect(thumbTop(canvasElement)).toBe(0);
	}
};

/** Deck playing: the fader carries the playing class. */
export const Playing: Story = {
	args: { value: 0.75, playing: true },
	play: async ({ canvasElement }) => {
		await expect(canvasElement.querySelector('.rb-fader')).toHaveClass('playing');
	}
};

/** Loop engaged: the thumb line carries the looped tint class. */
export const Looped: Story = {
	args: { value: 0.75, playing: true, looped: true },
	play: async ({ canvasElement }) => {
		await expect(canvasElement.querySelector('.rb-fader.looped .rb-fader-thumb')).not.toBeNull();
	}
};

/** Keyboard: ArrowUp on the focused fader raises the value; the name is the label. */
export const KeyboardNudge: Story = {
	args: { value: 0.5, label: 'channel 2 fader', deckId: 2 },
	play: async ({ args, canvasElement }) => {
		const fader = within(canvasElement).getByRole('slider', { name: 'channel 2 fader' });
		await expect(fader).toHaveAccessibleName(args.label);
		fader.focus();
		await userEvent.keyboard('{ArrowUp}');
		await expect(args.onchange).toHaveBeenCalled();
		const calls = (args.onchange as ReturnType<typeof fn>).mock.calls;
		await expect(calls[calls.length - 1][0]).toBeGreaterThan(0.5);
	}
};
