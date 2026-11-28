import type { Meta, StoryObj } from '@storybook/sveltekit';
import { fn } from 'storybook/test';

import SoundcloudPanelView from './SoundcloudPanelView.svelte';

/**
 * The SoundCloud source in the tree slot (SC-16800). Stateless: it renders the user's
 * SoundCloud tracks, or why there are none and what to press, from props and never
 * fetches. SoundcloudSourcePanel.svelte is the wrapper that loads the data. Each story
 * is one state the wrapper can hand it.
 */
const meta = {
	title: 'Components/Browser/SoundcloudPanelView',
	component: SoundcloudPanelView,
	tags: ['autodocs'],
	args: {
		mode: { kind: 'api' },
		who: 'alexfdj',
		list: {
			source: 'api',
			more: false,
			tracks: [
				{
					id: 'soundcloud:tracks:1',
					title: 'Live set, Fri 20 Nov 2026',
					permalink_url: 'https://soundcloud.com/alexfdj/live-set-fri-20-nov',
					playback_count: 1234,
					favoritings_count: 48,
					created_at: '2026-11-21T01:12:00Z',
					sharing: 'public'
				},
				{
					id: 'soundcloud:tracks:2',
					title: 'Warm-up, Thu 12 Nov 2026',
					permalink_url: 'https://soundcloud.com/alexfdj/warm-up',
					playback_count: 87,
					favoritings_count: 3,
					created_at: '2026-11-13T00:40:00Z',
					sharing: 'private'
				}
			]
		},
		loading: false,
		error: null,
		hasWindow: true,
		oncollection: fn(),
		onrefresh: fn(),
		onsignin: fn(),
		onreadwindow: fn(),
		onopen: fn()
	}
} satisfies Meta<typeof SoundcloudPanelView>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Tracks: Story = {};

export const SignedOut: Story = {
	args: { mode: { kind: 'sign-in', who: null }, who: null, list: null }
};

export const NotSetUp: Story = {
	args: {
		mode: {
			kind: 'set-up',
			missing: ['OPENDJ_SOUNDCLOUD_CLIENT_ID'],
			registrationUrl: 'https://soundcloud.com/you/apps'
		},
		who: null,
		list: null
	}
};

export const Loading: Story = { args: { loading: true, list: null } };

export const Failed: Story = {
	args: { list: null, error: 'GET /me/tracks -> 429 (retry after 30 s)' }
};
