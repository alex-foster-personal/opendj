<script lang="ts">
	// LIBUX-56: library Comment cell inline editor; save recovery via track-editor.
	import TrackEditor from '$lib/track-editing/track-editor.svelte';

	let {
		initial,
		oncommit,
		oncancel,
		onsuccess = undefined
	}: {
		initial: string;
		oncommit: (value: string) => Promise<void>;
		oncancel: () => void;
		onsuccess: (() => void) | undefined;
	} = $props();
</script>

<TrackEditor
	{initial}
	ariaLabel="Edit comment"
	testId="comment-cell-editor"
	onsave={oncommit}
	{oncancel}
	{onsuccess}
/>
