<script lang="ts">
	import AppModePicker from './AppModePicker.svelte';
</script>

<header class="trackify-topbar" data-app-topbar>
	<AppModePicker />
</header>

<style>
	.trackify-topbar {
		display: flex;
		align-items: center;
		padding: 0.75rem 1rem;
		border-bottom: 1px solid color-mix(in srgb, var(--text) 12%, transparent);
	}
</style>
