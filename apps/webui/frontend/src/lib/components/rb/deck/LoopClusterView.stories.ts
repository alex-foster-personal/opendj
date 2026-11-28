import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect, fn, userEvent, within } from 'storybook/test';

import type { AnlzData } from '$lib/rb/anlz-types';
import type { DeckState } from '$lib/rb/deck-state-types';

import LoopClusterView from './LoopClusterView.svelte';
import { storyDeckState } from './deck-story-fixtures';

/**
 * Pure props: the deck is the shared fixture with a rekordbox beatgrid, and
 * the interval-grid view state LoopCluster.svelte reads from
 * loop-interval-view arrives as args. Every callback is a spy recorded in
 * Actions; no audio engine is involved, so a click changes nothing on screen.
 */
const BPM = 128;
const DURATION_MS = 240_000;
const BEAT_COUNT = Math.floor((DURATION_MS / 1000) * (BPM / 60));

const gridAnlz = (): AnlzData =>
	({
		stable_id: 'a'.repeat(40),
		points: 1200,
		waveform: {},
		beatgrid: {
			source: 'rekordbox',
			beat_count: BEAT_COUNT,
			beats: Array.from({ length: BEAT_COUNT }, (_, i) => ({
				n: (i % 4) + 1,
				bpm: BPM,
				t: (i * 60) / BPM
			}))
		},
		cues: [],
		phrases: []
	}) as unknown as AnlzData;

const deckState = (over: Partial<DeckState> = {}): DeckState =>
	storyDeckState({ anlz: gridAnlz(), ...over });

const meta = {
	title: 'Components/Deck/LoopCluster',
	component: LoopClusterView,
	tags: ['autodocs'],
	parameters: { layout: 'padded' },
	argTypes: { pending: { control: 'boolean' }, intervalGrid: { control: 'boolean' } },
	args: {
		deck: deckState(),
		deckId: 1,
		pending: false,
		allowEstimate: true,
		intervalGrid: false,
		gridBase: 4,
		gridChoices: [4, 8, 16, 32],
		prevGridBase: 2,
		nextGridBase: 8,
		onEngage: fn(async () => {}),
		onDisengage: fn(async () => true),
		onSafetySave: fn(async () => {}),
		onSafetyArm: fn(async () => {}),
		onSafetyClear: fn(async () => {}),
		onIntervalMode: fn(async () => {}),
		onIntervalBase: fn(async () => {}),
		onStoredLoop: fn(async () => true),
		onLoopIn: fn(async () => {}),
		onLoopOut: fn(async () => {}),
		onReloop: fn(async () => {}),
		onSetActive: fn(async () => true),
		onInteraction: fn(),
		onHoverStart: fn(),
		onHoverEnd: fn()
	}
} satisfies Meta<typeof LoopClusterView>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Idle: no loop is active; clicking the 4-beat readout engages a 4-beat loop. */
export const Idle: Story = {
	play: async ({ args, canvasElement }) => {
		const canvas = within(canvasElement);
		const readout = canvas.getByRole('button', { name: 'loop deck 1' });
		await expect(readout).toHaveAttribute('aria-pressed', 'false');
		await expect(readout).toHaveTextContent('4');
		await expect(args.onEngage).not.toHaveBeenCalled();
		await expect(args.onDisengage).not.toHaveBeenCalled();
		await userEvent.click(readout);
		await expect(args.onEngage).toHaveBeenCalledWith(4);
	}
};

/** Looping: an engaged 8-beat loop shows active and its exit calls onDisengage. */
export const Looping: Story = {
	args: {
		deck: deckState({
			loop: { in_ms: 60_000, out_ms: 63_750, engaged: true, beat_length: 8 }
		})
	},
	play: async ({ args, canvasElement }) => {
		const canvas = within(canvasElement);
		const readout = canvas.getByRole('button', { name: 'loop deck 1' });
		await expect(readout).toHaveAttribute('aria-pressed', 'true');
		await expect(readout).toHaveAttribute('title', 'exit loop');
		await userEvent.click(readout);
		await expect(args.onDisengage).toHaveBeenCalled();
	}
};

/** Pending: a deck command is in flight, so the loop controls are disabled. */
export const Pending: Story = {
	args: { pending: true },
	play: async ({ canvasElement }) => {
		const canvas = within(canvasElement);
		await expect(canvas.getByRole('button', { name: 'loop deck 1' })).toBeDisabled();
		await expect(canvas.getByRole('button', { name: 'halve loop deck 1' })).toBeDisabled();
		await expect(canvas.getByRole('button', { name: 'double loop deck 1' })).toBeDisabled();
	}
};
