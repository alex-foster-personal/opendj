<script lang="ts">
	// OJ-SKILLS pop-out: the skills editor in its own window (opened by the OJ panel's Skills
	// button), so the main window's layout never changes. ?name= picks the skill to show.
	import '$lib/rb/theme.css';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import SkillsEditor from '$lib/oj-skills/SkillsEditor.svelte';
	import { saveRect } from '$lib/oj-skills/editor-rect';

	const initial = page.url.searchParams.get('name');

	// The window's size and place are remembered for the next open (the OS draws the drag edges).
	onMount(() => {
		const remember = (): void =>
			saveRect('window', {
				x: window.screenX,
				y: window.screenY,
				width: window.innerWidth,
				height: window.innerHeight
			});
		window.addEventListener('resize', remember);
		window.addEventListener('beforeunload', remember);
		return () => {
			window.removeEventListener('resize', remember);
			window.removeEventListener('beforeunload', remember);
		};
	});
</script>

<svelte:head><title>OJ skills</title></svelte:head>

<div class="window">
	<SkillsEditor {initial} surface="window" />
</div>

<style>
	:global(html, body) {
		margin: 0;
		height: 100%;
		background: var(--rb-panel, #17181c);
	}
	.window {
		height: 100vh;
	}
</style>
