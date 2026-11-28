import type { Meta, StoryObj } from '@storybook/sveltekit';
import { expect, fn } from 'storybook/test';

import SampleMixRows from './SampleMixRows.svelte';

const SETTINGS = {
	launch: 'bar',
	key: 'auto',
	tempo: 'match',
	mode: 'loop',
	repeat: 'loop',
	downbeat_offset: 0,
	level: 80
} as const;

const slot = (stems: boolean) =>
	({
		slot_id: 's1',
		stable_id: 't1',
		source: 'loop_hot_cue',
		cue_letter: 'A',
		in_ms: 0,
		out_ms: 8000,
		beats: 16,
		native_bpm: 124,
		key: '8A',
		energy: null,
		color: '#3fa7ff',
		title: 'Track',
		artist: 'Artist',
		name: null,
		description: '',
		vector: null,
		settings: SETTINGS,
		flags: { broken: false, remix: false, vocals: false, offline: false },
		peaks: { low: [0.5], mid: [0.4], high: [0.3] },
		stems_ready: stems,
		stem_parts: stems ? ['vocals', 'drums', 'bass', 'inst'] : null
	}) as never;

/**
 * The sample edit page's stem rows (EDGESAMP-16448): four stem toggles that go to `onmove` at once,
 * and Reset mix once the slot has its own mix. A track with no stems shows the toggles off limits.
 */
const meta = {
	title: 'Contracts/Sampler/SampleMixRows',
	component: SampleMixRows,
	tags: ['autodocs'],
	args: {
		slot: slot(true),
		mix: { vector: null, level: 80 },
		onmove: fn(),
		onreset: fn()
	}
} satisfies Meta<typeof SampleMixRows>;
export default meta;
type Story = StoryObj<typeof meta>;

/** Stems ready: a toggle press moves the mix with only that part muted. */
export const WithStems: Story = {
	play: async ({ canvasElement, args }) => {
		const vocals = canvasElement.querySelector<HTMLButtonElement>('[data-part="vocals"]')!;
		await expect(vocals.disabled).toBe(false);
		vocals.click();
		await expect(args.onmove).toHaveBeenCalledOnce();
	}
};

/** No stem-set: the four toggles are disabled and the reason shows. */
export const NoStems: Story = {
	args: { slot: slot(false) },
	play: async ({ canvasElement }) => {
		await expect(canvasElement.querySelectorAll('button.stem:disabled')).toHaveLength(4);
		await expect(
			canvasElement.querySelector('[data-testid="edit-sample-mix-no-stems"]')
		).not.toBeNull();
	}
};
