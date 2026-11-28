import type { Meta, StoryObj } from '@storybook/sveltekit';
import { fn } from 'storybook/test';

import type {
	CrowdRequestRow,
	CrowdRequestsSnapshot,
	CrowdRequestsStore
} from '$lib/rb/crowd-requests-store';

import RequestsPanel from './RequestsPanel.svelte';
import type { LoadToDeck, RequestDeck } from './requests-panel-actions';

const requests: readonly CrowdRequestRow[] = [
	{
		id: 'request-ada',
		created_at: '2026-11-24T16:00:00Z',
		kind: 'track',
		stable_id: 'stable-ada',
		text: null,
		requester_name: 'Ada',
		requester_key: 'ada',
		votes: 3,
		status: 'new',
		status_at: '2026-11-24T16:00:00Z',
		title: 'Blue Monday',
		artist: 'New Order'
	},
	{
		id: 'request-grace',
		created_at: '2026-11-24T16:01:00Z',
		kind: 'track',
		stable_id: 'stable-grace',
		text: null,
		requester_name: 'Grace',
		requester_key: 'grace',
		votes: 7,
		status: 'new',
		status_at: '2026-11-24T16:01:00Z',
		title: 'Windowlicker',
		artist: 'Aphex Twin'
	}
];

function makeStore(rows: readonly CrowdRequestRow[]): CrowdRequestsStore {
	const snapshot: CrowdRequestsSnapshot = Object.freeze({
		requests: Object.freeze([...rows]),
		badge: rows.length,
		error: null
	});
	return {
		open: fn(),
		close: fn(),
		visibilityChanged: fn(),
		stop: fn(),
		dismiss: fn(async (_id: string): Promise<void> => {}),
		markLoaded: fn(async (_id: string): Promise<void> => {}),
		snapshot: fn((): CrowdRequestsSnapshot => snapshot),
		subscribe: fn((_listener: (next: CrowdRequestsSnapshot) => void): (() => void) => () => {})
	};
}

const loadToDeck: LoadToDeck = fn(
	async (_stableId: string, _deck: RequestDeck): Promise<void> => {}
);
const setSessionOpen = fn(async (_open: boolean): Promise<void> => {});

/** Requests shown to the DJ, with load, dismiss, and session controls recorded as Storybook actions. */
const meta = {
	title: 'Components/Browser/RequestsPanel',
	component: RequestsPanel,
	tags: ['autodocs'],
	args: {
		store: makeStore(requests),
		loadToDeck,
		sessionOpen: true,
		setSessionOpen
	}
} satisfies Meta<typeof RequestsPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

/** An empty queue names the state plainly and has no load controls. */
export const Empty: Story = { args: { store: makeStore([]) } };

/** Closed sessions offer Open while retaining the current request count. */
export const Closed: Story = { args: { sessionOpen: false } };
