<script lang="ts">
	// SC-16800: the SoundCloud source (far-left rail). Loads the user's own tracks,
	// newest first, with links and play counts: through the SoundCloud API when he is
	// signed in (`GET /api/v1/soundcloud/tracks`), else read from the app's SoundCloud
	// window (`read_tracks` on the shell bus). Never a made-up row: a failure says why.
	// Agents reach the same through OJ's soundcloud_* tools and `opendj api`.
	import { onMount } from 'svelte';
	import {
		fetchApiTracks,
		fetchBrowserTracks,
		fetchSoundcloudStatus,
		modeFor,
		startSoundcloudSignIn,
		type SoundcloudMode,
		type SoundcloudTracks
	} from '$lib/soundcloud/soundcloud-api';
	import { nativeShellKind, openExternal } from '$lib/shell/native-shell';
	import SoundcloudPanelView from './SoundcloudPanelView.svelte';

	let { oncollection }: { oncollection: () => void } = $props();

	let mode = $state<SoundcloudMode | null>(null);
	let who = $state<string | null>(null);
	let list = $state<SoundcloudTracks | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	const hasWindow = nativeShellKind() === 'electron';

	async function guarded(run: () => Promise<void>): Promise<void> {
		loading = true;
		error = null;
		try {
			await run();
		} catch (exc) {
			error = exc instanceof Error ? exc.message : String(exc);
		} finally {
			loading = false;
		}
	}

	function load(): Promise<void> {
		return guarded(async () => {
			const status = await fetchSoundcloudStatus();
			mode = modeFor(status);
			who = status.username;
			list = mode.kind === 'api' ? await fetchApiTracks() : null;
		});
	}

	function readFromWindow(): Promise<void> {
		return guarded(async () => {
			list = await fetchBrowserTracks();
		});
	}

	function signIn(): Promise<void> {
		return guarded(async () => {
			const answer = await startSoundcloudSignIn();
			if (!answer.opened) await openExternal(answer.authorize_url);
		});
	}

	function openLink(url: string): void {
		void openExternal(url).catch(() => window.open(url, '_blank', 'noopener'));
	}

	onMount(() => {
		void load();
	});
</script>

<SoundcloudPanelView
	{mode}
	{who}
	{list}
	{loading}
	{error}
	{hasWindow}
	{oncollection}
	onrefresh={() => void load()}
	onsignin={() => void signIn()}
	onreadwindow={() => void readFromWindow()}
	onopen={openLink}
/>
