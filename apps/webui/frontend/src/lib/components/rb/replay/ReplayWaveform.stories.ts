import type { Meta, StoryObj } from '@storybook/sveltekit';
import ReplayWaveform from './ReplayWaveform.svelte';

// SETREC-13: the hosted replay's three-band waveform. A synthetic 60 s mix at a
// 0.1 s hop, enough to show the zoom window and the overview progress shade.
const HOP_S = 0.1;
const N = 600;
const band = (phase: number): number[] =>
	Array.from({ length: N }, (_, i) => 0.2 + 0.7 * Math.abs(Math.sin(i / 9 + phase)));
const waveform = { hop_s: HOP_S, low: band(0), mid: band(1.3), high: band(2.1) };

const meta = {
	title: 'Components/ReplayWaveform',
	component: ReplayWaveform,
	tags: ['autodocs'],
	args: { waveform, t: 20, durationS: N * HOP_S, mode: 'zoom' },
	argTypes: { mode: { control: 'inline-radio', options: ['zoom', 'overview'] } }
} satisfies Meta<typeof ReplayWaveform>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Deck-style window scrolling under a fixed centre playhead. */
export const Zoom: Story = {};
/** The whole mix with a progress shade; click seeks. */
export const Overview: Story = { args: { mode: 'overview', height: 48 } };
