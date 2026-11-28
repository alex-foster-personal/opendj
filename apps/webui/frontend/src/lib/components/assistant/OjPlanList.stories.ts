import type { Meta, StoryObj } from '@storybook/sveltekit';

import type { OjPlan } from '$lib/assistant/duties-api';
import OjPlanList from './OjPlanList.svelte';

const PLAN: OjPlan = {
	title: 'Vocal swaps',
	steps: [
		{
			id: 1,
			text: 'Swap vocals on track 1 at the drop',
			state: 'done',
			note: 'done at 2026-11-18T19:58:10Z'
		},
		{ id: 2, text: 'Swap vocals on track 2 at the drop', state: 'in_progress', note: null },
		{ id: 3, text: 'Swap vocals on track 3 at the drop', state: 'pending', note: null },
		{ id: 4, text: 'Bring the acapella in on track 4', state: 'failed', note: 'the app refused it' }
	]
};

/** OJ-16261: the plan OJ keeps, as a collapsible checklist inside the OJ panel. */
const meta = {
	title: 'Components/OjPlanList',
	component: OjPlanList,
	tags: ['autodocs'],
	args: { plan: PLAN }
} satisfies Meta<typeof OjPlanList>;
export default meta;
type Story = StoryObj<typeof meta>;

export const InProgress: Story = {};
export const Untitled: Story = { args: { plan: { ...PLAN, title: null } } };
export const NoPlan: Story = { args: { plan: null } };
