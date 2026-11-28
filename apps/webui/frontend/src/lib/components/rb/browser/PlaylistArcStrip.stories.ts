import type { Meta, StoryObj } from '@storybook/sveltekit';

import type { ArcRow } from '$lib/rb/playlist-arc';
import PlaylistArcStrip from './PlaylistArcStrip.svelte';

const BPMS = [120, 125, 130, 136, 142, 150, 150, 148];
const ENERGIES = [4, 5, 6, 7, 8, 9, 8, 7];
const TARGETS = [4, 5, 6, 7, 8, 9, 8, 6];

const withTarget: ArcRow[] = BPMS.map((bpm, i) => ({
	bpm,
	energy: ENERGIES[i],
	target_energy: TARGETS[i]
}));
const noTarget: ArcRow[] = BPMS.map((bpm, i) => ({ bpm, energy: ENERGIES[i] }));

/**
 * The shape of a playlist: energy and BPM per position, the target energy
 * dashed when there is one, and the largest tempo drift over 5 tracks.
 */
const meta = {
	title: 'Components/PlaylistArcStrip',
	component: PlaylistArcStrip,
	tags: ['autodocs'],
	args: { rows: withTarget }
} satisfies Meta<typeof PlaylistArcStrip>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Eight tracks drifting 25 percent, with the target arc dashed. */
export const WithTarget: Story = {};

/** No row has a target, so no dashed line. */
export const NoTarget: Story = { args: { rows: noTarget } };

/** One track has no energy, so the energy line breaks there. */
export const WithGap: Story = {
	args: { rows: withTarget.map((row, i) => (i === 3 ? { ...row, energy: null } : row)) }
};
