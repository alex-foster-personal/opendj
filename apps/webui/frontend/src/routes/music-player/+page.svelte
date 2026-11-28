<script lang="ts">
	import { onMount } from 'svelte';
	import TrackifyDrawers from '$lib/components/rb/TrackifyDrawers.svelte';
	import { installTrackifySession } from '$lib/rb/trackify-session.svelte';

	onMount(() => installTrackifySession());
</script>

<svelte:head>
	<title>Open DJ - Player</title>
</svelte:head>

<TrackifyDrawers />
