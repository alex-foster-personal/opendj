import type { Meta, StoryObj } from '@storybook/sveltekit';

import type { OjDuty } from '$lib/assistant/duties-api';
import OjDutyLine from './OjDutyLine.svelte';

const NOW = Date.parse('2026-11-18T20:00:03Z');
const DUTY: OjDuty = {
	id: 'duty-1',
	kind: 'run_set',
	title: '"Warm up"',
	state: 'live',
	line: 'Watching "Warm up", track 2 of 6. Started track 2 on deck 2 as the last one ended.',
	last_check_at: '2026-11-18T20:00:00Z',
	watch_only: false,
	actions: 1
};

/** OJ-16261b: the one compact line per live duty inside the OJ panel, with Stop watching. */
const meta = {
	title: 'Components/OjDutyLine',
	component: OjDutyLine,
	tags: ['autodocs'],
	args: { duties: [DUTY], now: NOW, oncancel: () => {} }
} satisfies Meta<typeof OjDutyLine>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Watching: Story = {};
/** Hold is on: OJ only reports. */
export const HoldOn: Story = {
	args: {
		duties: [
			{
				...DUTY,
				watch_only: true,
				line: 'Watching (hold on, I only report) "Warm up", track 2 of 6. Hold is on, so I did not start the next track of the set.'
			}
		]
	}
};
export const PageClosed: Story = {
	args: {
		duties: [
			{
				...DUTY,
				line: 'Cannot act on "Warm up", track 2 of 6: the player page is closed. The player page is closed, so I cannot play anything until it is back.'
			}
		]
	}
};
export const ReadFailed: Story = { args: { error: 'GET duties answered 502' } };
export const NoDuty: Story = { args: { duties: [] } };
