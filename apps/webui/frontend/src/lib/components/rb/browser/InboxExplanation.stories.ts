import type { Meta, StoryObj } from '@storybook/sveltekit';

import InboxExplanation from './InboxExplanation.svelte';

const meta = {
	title: 'Components/Browser/InboxExplanation',
	component: InboxExplanation,
	tags: ['autodocs'],
	args: { playlistId: '_incoming', relatedActive: false }
} satisfies Meta<typeof InboxExplanation>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Inbox: Story = {};

export const OrdinaryPlaylist: Story = {
	args: { playlistId: 'playlist-1' }
};

export const BlankPane: Story = {
	args: { playlistId: null }
};

export const RelatedTracks: Story = {
	args: { relatedActive: true }
};
