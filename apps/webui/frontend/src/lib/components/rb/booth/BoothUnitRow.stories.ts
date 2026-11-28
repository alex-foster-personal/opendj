import type { Meta, StoryObj } from '@storybook/sveltekit';
import BoothUnitRow from './BoothUnitRow.svelte';
import type { BoothUnitRowView } from './booth-view';

// B2BBOOTH-52..57, 59: one booth unit, who holds it, GRAB or RELEASE, a pending grab, the turn
// lock, the engine's refusal and a deck's transfer state; dimmed while its playhead is stale.
const free: BoothUnitRowView = {
	unit: 'deck:1',
	label: { text: 'DECK 1', title: 'Booth deck 1: transport, tempo, jog and loops; your half' },
	holder: {
		text: 'free',
		title: 'Nobody holds DECK 1: either DJ can grab it',
		mine: false,
		free: true
	},
	pending: null,
	lock: null,
	outcome: null,
	note: null,
	transfer: null,
	dim: null,
	actions: [{ kind: 'grab', label: 'GRAB', title: 'Take DECK 1', disabled: null }]
};

const meta = {
	title: 'Components/BoothUnitRow',
	component: BoothUnitRow,
	tags: ['autodocs'],
	args: { row: free, onaction: () => {} }
} satisfies Meta<typeof BoothUnitRow>;

export default meta;
type Story = StoryObj<typeof meta>;

/** A free deck: GRAB. */
export const Free: Story = {};
/** Mine, with the partner asking for it: YIELD or REFUSE, track ready. */
export const PartnerAsks: Story = {
	args: {
		row: {
			...free,
			holder: { text: 'the maintainer', title: 'the maintainer holds DECK 1', mine: true, free: false },
			pending: {
				text: 'Steve asks',
				title: 'Steve asks for DECK 1: YIELD hands it over, REFUSE keeps it'
			},
			transfer: { text: 'ready', title: 'DECK 1 track: ready on both laptops' },
			actions: [
				{ kind: 'release', label: 'RELEASE', title: 'Let go of DECK 1', disabled: null },
				{ kind: 'yield', label: 'YIELD', title: 'Hand DECK 1 to Steve', disabled: null },
				{ kind: 'refuse', label: 'REFUSE', title: 'Keep DECK 1', disabled: null }
			]
		}
	}
};
/** Held by the partner under the turn lock, my grab refused. */
export const LockedRefused: Story = {
	args: {
		row: {
			...free,
			unit: 'strip:2',
			label: { text: 'CH 2', title: 'Channel strip 2: trim, EQ, filter and fader for deck 2' },
			holder: { text: 'Steve', title: 'Steve holds CH 2', mine: false, free: false },
			lock: { text: "locked: Steve's turn", title: 'Steve is on air with the turn lock on' },
			outcome: { text: 'your grab: locked', title: 'The engine committed your grab as locked' },
			actions: [
				{ kind: 'grab', label: 'GRAB', title: 'Take CH 2', disabled: "Locked on Steve's turn" }
			]
		}
	}
};
/** Stale playhead: dimmed, receiving the file. */
export const StaleReceiving: Story = {
	args: {
		row: {
			...free,
			transfer: { text: 'receiving 42%', title: '42% of the file received from the partner' },
			dim: 'The shown playhead is stale'
		}
	}
};
