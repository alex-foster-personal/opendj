<script lang="ts">
	/**
	 * OJ-SKILLS: mounts the sheet only while it is open, from its own lazy chunk, so the editor and
	 * OverType never join a page's first load. Also where OJ's jumps to the editor arrive.
	 */
	import { onMount } from 'svelte';
	import { SKILLS_OPEN_EVENT, skillFromOpenEvent } from './open-editor';
	import { openSkills, skillsSheet } from './skills-sheet.svelte';

	const loadSheet = () => import('./SkillsSheet.svelte');

	// OJ's jump to the place `skills` (view_open, the Open in editor button) lands here.
	onMount(() => {
		const onOpen = (event: Event): void => void openSkills(skillFromOpenEvent(event));
		window.addEventListener(SKILLS_OPEN_EVENT, onOpen);
		return () => window.removeEventListener(SKILLS_OPEN_EVENT, onOpen);
	});
</script>

{#if skillsSheet.open}
	{#await loadSheet() then { default: SkillsSheet }}
		<SkillsSheet />
	{:catch error}
		<p class="failed" role="alert">The skills editor did not load: {error.message}</p>
	{/await}
{/if}

<style>
	.failed {
		position: fixed;
		right: 16px;
		bottom: 16px;
		z-index: 350;
		margin: 0;
		padding: 8px 12px;
		background: var(--rb-panel-raised, #1d1f24);
		color: var(--rb-red, #ff6b6b);
		border: 1px solid var(--rb-red, #ff6b6b);
		border-radius: 4px;
	}
</style>
