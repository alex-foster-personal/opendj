import type { Meta, StoryObj } from '@storybook/sveltekit';
import { createRawSnippet } from 'svelte';

import LibraryFilterStrip from './LibraryFilterStrip.svelte';

/** Stand-in filters: the library table passes its own labels and buttons. */
const filters = (names: string[]) =>
	createRawSnippet(() => ({
		render: () =>
			`<span>${names.map((name) => `<label><input type="checkbox" /> ${name}</label>`).join(' ')}</span>`
	}));

/**
 * The library toolbar's filter row. It is narrow and fades at the right edge;
 * hover it, or tab into it, and it widens to show every filter.
 */
const meta = {
	title: 'Components/LibraryFilterStrip',
	component: LibraryFilterStrip,
	tags: ['autodocs']
} satisfies Meta<typeof LibraryFilterStrip>;

export default meta;
type Story = StoryObj<typeof meta>;

/** More filters than fit at rest: the last ones fade until hover. */
export const Overflowing: Story = {
	args: { children: filters(['Broken', 'Compatible', 'Remixes', 'Vocals', 'Offline']) }
};

/** One short filter: nothing to reveal. */
export const Fits: Story = {
	args: { children: filters(['Broken']) }
};
