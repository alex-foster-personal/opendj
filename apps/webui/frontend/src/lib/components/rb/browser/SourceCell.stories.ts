import type { Meta, StoryObj } from '@storybook/sveltekit';

import SourceCell from './SourceCell.svelte';

const OLTF = {
	service: 'spotify',
	source_id: '1GxhwEBSNpxMLoik4WsRuz',
	name: 'OLTF',
	url: 'https://open.spotify.com/playlist/1GxhwEBSNpxMLoik4WsRuz',
	matched_by: 'isrc'
} as const;

const meta = {
	title: 'Browser/SourceCell',
	component: SourceCell,
	tags: ['autodocs'],
	args: { sources: [OLTF] }
} satisfies Meta<typeof SourceCell>;
export default meta;
type Story = StoryObj<typeof meta>;

export const SpotifyPlaylist: Story = {};
export const SeveralSources: Story = {
	args: {
		sources: [
			OLTF,
			{ ...OLTF, source_id: '3ePybXpknenC1jErd2gcg8', name: 'Viva 26', matched_by: 'artist_title' }
		]
	}
};
export const RekordboxLibrary: Story = {
	args: {
		sources: [
			{
				service: 'rekordbox',
				source_id: 'rekordbox',
				name: 'rekordbox',
				url: null,
				matched_by: 'library'
			}
		]
	}
};
export const LocalFolder: Story = {
	args: {
		sources: [
			{
				service: 'local',
				source_id: '/Music/Promos',
				name: 'Promos',
				url: null,
				matched_by: 'folder'
			}
		]
	}
};
export const NoSource: Story = { args: { sources: [] } };
