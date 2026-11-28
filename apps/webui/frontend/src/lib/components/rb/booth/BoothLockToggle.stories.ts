import type { Meta, StoryObj } from '@storybook/sveltekit';
import BoothLockToggle from './BoothLockToggle.svelte';

// B2BBOOTH-55: "lock my half on my turn", this DJ's own setting, plus the partner's, read only.
const meta = {
	title: 'Components/BoothLockToggle',
	component: BoothLockToggle,
	tags: ['autodocs'],
	args: {
		lock: {
			on: false,
			label: 'Lock my half on my turn',
			title: 'While you are on air, a grab of your units by the partner ends locked at once',
			disabled: null,
			partner: { text: 'Steve: lock off', title: "Steve's own lock setting (read only)" }
		},
		ontoggle: () => {}
	}
} satisfies Meta<typeof BoothLockToggle>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Both locks off. */
export const Off: Story = {};
/** Mine on, partner's on too. */
export const On: Story = {
	args: {
		lock: {
			on: true,
			label: 'Lock my half on my turn',
			title: 'While you are on air, a grab of your units by the partner ends locked at once',
			disabled: null,
			partner: { text: 'Steve: lock on', title: "Steve's own lock setting (read only)" }
		}
	}
};
/** Inert while the booth is degraded. */
export const Disabled: Story = {
	args: {
		lock: {
			on: false,
			label: 'Lock my half on my turn',
			title: 'While you are on air, a grab of your units by the partner ends locked at once',
			disabled: "The partner's engine is not answering",
			partner: { text: 'Steve: unknown', title: "Steve's lock setting is not known yet" }
		}
	}
};
