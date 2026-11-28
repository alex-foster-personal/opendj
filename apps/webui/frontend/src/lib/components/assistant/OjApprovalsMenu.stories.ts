import type { Meta, StoryObj } from '@storybook/sveltekit';

import type { ApprovalGroup } from '$lib/assistant/assistant-api';
import OjApprovalsMenu from './OjApprovalsMenu.svelte';

const GROUPS: ApprovalGroup[] = [
	{ id: 'playback', label: 'Playback and levels', preapproved: true },
	{ id: 'decks', label: 'Loading decks', preapproved: false },
	{ id: 'transitions', label: 'Transitions and Auto DJ', preapproved: false },
	{ id: 'library', label: 'Library and playlist edits', preapproved: false },
	{ id: 'view', label: 'View and recorder', preapproved: true }
];

/** The OJ panel's Approvals button (OJ approval modes): ticked kinds of action run without asking. */
const meta = {
	title: 'Components/OjApprovalsMenu',
	component: OjApprovalsMenu,
	tags: ['autodocs'],
	args: { groups: GROUPS, onchange: () => {} }
} satisfies Meta<typeof OjApprovalsMenu>;
export default meta;
type Story = StoryObj<typeof meta>;

export const SomeTicked: Story = {};
export const NoneTicked: Story = {
	args: { groups: GROUPS.map((g) => ({ ...g, preapproved: false })) }
};
/** The engine has not answered yet. */
export const Loading: Story = { args: { groups: null } };
export const SaveFailed: Story = { args: { error: 'Could not save approvals; try again.' } };
