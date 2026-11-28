<script lang="ts">
	/** Storybook-only frame: IngestDropModal plus the app toast tray for contract assertions. */
	import { toasts } from '$lib/stores.svelte';
	import { selectVisibleToasts } from '$lib/toast-tray-policy';

	import IngestDropModal from './IngestDropModal.svelte';
	import ToastStack from './ToastStack.svelte';
</script>

<div class="dock" data-testid="ingest-drop-modal-story-dock">
	<IngestDropModal />
	<ToastStack items={selectVisibleToasts(toasts)} />
</div>

<style>
	.dock {
		min-height: 100vh;
		position: relative;
	}
</style>
