import type { Meta, StoryObj } from '@storybook/sveltekit';

import type { ModelState } from '$lib/assistant/assistant-api';
import OjModelMenu from './OjModelMenu.svelte';

const MODEL: ModelState = {
	model: 'deepseek/deepseek-v4.1-flash-1017',
	choices: [
		{
			id: 'deepseek/deepseek-v4.1-flash-1017',
			label: 'DeepSeek V4.1 Flash',
			note: 'cheapest, about $0.003 a turn'
		},
		{
			id: 'google/gemini-3.7-flash',
			label: 'Gemini 3.7 Flash',
			note: 'the earlier default, about $0.016 a turn'
		}
	],
	env_override: null
};

/** The OJ panel's Model menu (OJ backlog B8): which model answers, and what the last message cost. */
const meta = {
	title: 'Components/OjModelMenu',
	component: OjModelMenu,
	tags: ['autodocs'],
	args: { model: MODEL, lastCost: 0.0029, onopen: () => {}, onchange: () => {} }
} satisfies Meta<typeof OjModelMenu>;
export default meta;
type Story = StoryObj<typeof meta>;

export const DeepSeekChosen: Story = {};
/** The engine has not answered yet. */
export const Loading: Story = { args: { model: null } };
/** MDT_ASSISTANT_MODEL pins the model on this computer, so the choices are disabled. */
export const EnvOverride: Story = {
	args: { model: { ...MODEL, env_override: 'x/pinned', model: 'x/pinned' } }
};
export const SaveFailed: Story = { args: { error: 'Not saved: the engine refused the model.' } };
