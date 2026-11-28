import type { Meta, StoryObj } from '@storybook/sveltekit';
import { createRawSnippet } from 'svelte';

import ReportPageHeader from './ReportPageHeader.svelte';

const select = (label: string, option: string) =>
	createRawSnippet(() => ({
		render: () =>
			`<label><span>${label}</span><select aria-label="${label}"><option>${option}</option></select></label>`
	}));

/**
 * The report page head shared by /library-wheel and /play-analytics: an
 * optional eyebrow, the title, an optional subtitle and a control on the
 * right. `controlMinWidth` sets the min-width of the control select.
 */
const meta = {
	title: 'Components/ReportPageHeader',
	component: ReportPageHeader,
	tags: ['autodocs']
} satisfies Meta<typeof ReportPageHeader>;

export default meta;
type Story = StoryObj<typeof meta>;

/** The play-analytics page head: eyebrow, title, subtitle and a control. */
export const WithEyebrow: Story = {
	args: {
		eyebrow: 'SESSION HISTORY',
		title: 'Play analytics',
		subtitle: 'Track loads captured by the local set event store.',
		controls: select('Visibility', 'Private')
	}
};

/** The library-wheel page head: no eyebrow, a wider control. */
export const WideControl: Story = {
	args: {
		title: 'Library wheel',
		subtitle: 'Your library as a wheel: genre families, then genres, then tracks.',
		controlMinWidth: '170px',
		controls: select('Axis', 'Genre')
	}
};

/** Title only: no eyebrow, subtitle or controls. */
export const TitleOnly: Story = {
	args: { title: 'Report' }
};
