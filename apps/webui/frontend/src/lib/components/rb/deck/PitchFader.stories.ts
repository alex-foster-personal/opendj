import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect, fireEvent, fn, userEvent, waitFor, within } from 'storybook/test';

import type { PitchRange } from '$lib/player/constants';

import PitchFader from './PitchFader.svelte';
import { MIN_TEMPO_RATIO } from './pitch-fader-geometry';
import PitchFaderStoryDock from './PitchFaderStoryDock.svelte';
import { storyDeckState as deckState } from './deck-story-fixtures';

const THUMB_H = 12;

function pitchFor(range: PitchRange, position: 'centre' | 'top' | 'bottom'): number {
	if (position === 'centre') return 1;
	if (position === 'top') return 1 + range / 100;
	return range === 100 ? MIN_TEMPO_RATIO : 1 - range / 100;
}

const meta = {
	title: 'Contracts/Deck/PitchFader',
	component: PitchFader,
	tags: ['autodocs'],
	parameters: { layout: 'padded' },
	render: (args) => ({ Component: PitchFaderStoryDock, props: args }),
	args: {
		deck: deckState({ pitch: 1 }),
		pitchRange: 16 as PitchRange,
		pending: false,
		onTempoChange: fn(async () => {}),
		onRangeChange: fn(async () => {})
	}
} satisfies Meta<typeof PitchFader>;

export default meta;
type Story = StoryObj<typeof meta>;

async function assertRangePosition(
	canvasElement: HTMLElement,
	range: PitchRange,
	position: 'centre' | 'top' | 'bottom'
): Promise<void> {
	const slider = canvasElement.querySelector<HTMLElement>('[data-testid="pitch-fader-deck-1"]')!;
	const thumb = slider.querySelector<HTMLElement>('.rb-fader-thumb')!;
	const now = position === 'centre' ? '0' : position === 'top' ? String(range) : String(-range);
	await expect(slider).toHaveAttribute('aria-valuemin', String(-range));
	await expect(slider).toHaveAttribute('aria-valuemax', String(range));
	await expect(slider).toHaveAttribute('aria-valuenow', now);
	const btn = canvasElement.querySelector('[data-testid="pitch-range-deck-1"]');
	await expect(btn).toHaveAttribute('data-range', String(range));
	const trackH = slider.getBoundingClientRect().height;
	const topPx = Number.parseFloat(thumb.style.top);
	if (position === 'top') {
		await expect(topPx).toBeLessThan(1);
	} else if (position === 'bottom') {
		await expect(topPx).toBeGreaterThanOrEqual(trackH - THUMB_H - 1);
		await expect(topPx).toBeLessThanOrEqual(trackH - THUMB_H + 1);
	} else {
		const centre = (trackH - THUMB_H) / 2;
		await expect(topPx).toBeGreaterThanOrEqual(centre - 1);
		await expect(topPx).toBeLessThanOrEqual(centre + 1);
	}
}

export const Range6Centre: Story = {
	args: { pitchRange: 6, deck: deckState({ pitch: pitchFor(6, 'centre') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 6, 'centre');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).not.toBeNull();
	}
};

export const Range6Top: Story = {
	args: { pitchRange: 6, deck: deckState({ pitch: pitchFor(6, 'top') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 6, 'top');
		await expect(canvasElement.querySelector('.rb-fader-thumb')).not.toBeNull();
	}
};

export const Range6Bottom: Story = {
	args: { pitchRange: 6, deck: deckState({ pitch: pitchFor(6, 'bottom') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 6, 'bottom');
		await expect(
			canvasElement.querySelector('[data-testid="pitch-range-deck-1"]')
		).toHaveTextContent('6');
	}
};

export const Range10Centre: Story = {
	args: { pitchRange: 10, deck: deckState({ pitch: pitchFor(10, 'centre') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 10, 'centre');
		await expect(
			canvasElement.querySelector('[data-testid="pitch-range-deck-1"]')
		).toHaveTextContent('10');
	}
};

export const Range10Top: Story = {
	args: { pitchRange: 10, deck: deckState({ pitch: pitchFor(10, 'top') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 10, 'top');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).toHaveAttribute(
			'aria-valuenow',
			'10'
		);
	}
};

export const Range16Centre: Story = {
	args: { pitchRange: 16, deck: deckState({ pitch: pitchFor(16, 'centre') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 16, 'centre');
		await expect(canvasElement).toBeTruthy();
	}
};

export const Range16Top: Story = {
	args: { pitchRange: 16, deck: deckState({ pitch: pitchFor(16, 'top') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 16, 'top');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).toHaveAttribute(
			'aria-valuenow',
			'16'
		);
	}
};

export const Range16Bottom: Story = {
	args: { pitchRange: 16, deck: deckState({ pitch: pitchFor(16, 'bottom') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 16, 'bottom');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).toHaveAttribute(
			'aria-valuenow',
			'-16'
		);
	}
};

export const WideCentre: Story = {
	args: { pitchRange: 100, deck: deckState({ pitch: pitchFor(100, 'centre') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 100, 'centre');
		await expect(
			canvasElement.querySelector('[data-testid="pitch-range-deck-1"]')
		).toHaveTextContent('W');
	}
};

export const WideTop: Story = {
	args: { pitchRange: 100, deck: deckState({ pitch: pitchFor(100, 'top') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 100, 'top');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).toHaveAttribute(
			'aria-valuenow',
			'100'
		);
	}
};

export const WideBottom: Story = {
	args: { pitchRange: 100, deck: deckState({ pitch: pitchFor(100, 'bottom') }) },
	play: async ({ canvasElement }) => {
		await assertRangePosition(canvasElement, 100, 'bottom');
		await expect(canvasElement.querySelector('[data-testid="pitch-fader-deck-1"]')).toHaveAttribute(
			'aria-valuenow',
			'-100'
		);
	}
};

/**
 * Drag to the top of the 16% range: tempo callback receives 1.16 and the slider
 * readout is aria-valuenow="16" (not JogDial's +16.0% text).
 */
export const DragToTop16: Story = {
	args: { pitchRange: 16, deck: deckState({ pitch: 1 }) },
	play: async ({ canvasElement, args }) => {
		const slider = canvasElement.querySelector<HTMLElement>('[data-testid="pitch-fader-deck-1"]')!;
		Object.assign(slider, {
			setPointerCapture: () => {},
			releasePointerCapture: () => {},
			hasPointerCapture: () => false
		});
		const rect = slider.getBoundingClientRect();
		const midX = rect.left + rect.width / 2;
		const midY = rect.top + rect.height / 2;
		fireEvent.pointerDown(slider, { pointerId: 1, button: 0, clientX: midX, clientY: midY });
		fireEvent.pointerMove(slider, {
			pointerId: 1,
			buttons: 1,
			clientX: midX,
			clientY: rect.top - 40
		});
		fireEvent.pointerUp(slider, { pointerId: 1, button: 0, clientX: midX, clientY: rect.top - 40 });
		await waitFor(() =>
			expect(args.onTempoChange).toHaveBeenLastCalledWith(expect.closeTo(1.16, 6))
		);
		await waitFor(() => expect(slider).toHaveAttribute('aria-valuenow', '16'));
		const thumb = slider.querySelector<HTMLElement>('.rb-fader-thumb')!;
		await expect(Number.parseFloat(thumb.style.top)).toBeLessThan(1);
	}
};

/** The range button cycles 6 -> 10 -> 16 -> WIDE -> 6 (DECKCTL-16903): one click at 6 picks 10. */
export const CycleRange6To10: Story = {
	args: { pitchRange: 6, deck: deckState({ pitch: 1 }) },
	play: async ({ canvasElement, args }) => {
		const canvas = within(canvasElement);
		await userEvent.click(canvas.getByTestId('pitch-range-deck-1'));
		await expect(args.onRangeChange).toHaveBeenCalledTimes(1);
		await expect(args.onRangeChange).toHaveBeenCalledWith(10);
		await waitFor(() =>
			expect(canvas.getByTestId('pitch-fader-deck-1')).toHaveAttribute('aria-valuemax', '10')
		);
		await expect(canvas.getByTestId('pitch-range-deck-1')).toHaveAttribute('data-range', '10');
	}
};

export const EmptyDeck: Story = {
	args: {
		deck: deckState({
			stable_id: null,
			title: null,
			artist: null,
			bpm: null,
			key: null,
			duration_ms: null,
			position_ms: 0
		})
	},
	play: async ({ canvasElement, args }) => {
		const slider = canvasElement.querySelector<HTMLElement>('[data-testid="pitch-fader-deck-1"]')!;
		await expect(slider).toHaveAttribute('aria-disabled', 'true');
		Object.assign(slider, {
			setPointerCapture: () => {},
			releasePointerCapture: () => {},
			hasPointerCapture: () => false
		});
		const rect = slider.getBoundingClientRect();
		fireEvent.pointerDown(slider, {
			pointerId: 1,
			button: 0,
			clientX: rect.left + rect.width / 2,
			clientY: rect.top + rect.height / 2
		});
		await expect(args.onTempoChange).not.toHaveBeenCalled();
	}
};
