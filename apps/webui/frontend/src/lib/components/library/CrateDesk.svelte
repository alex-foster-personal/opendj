<script lang="ts">
	// LIBWS-01: Library mode's Crate Desk. The same browser Gig mounts under
	// its decks gets the whole window here, with a preview bar above it and a
	// track inspector beside it. Loaded lazily by routes/+page.svelte so a cold
	// open of "/" (which PERFMODE-11 sends on to Gig) does not download it.
	// Palette is scoped under .perf-root (theme.css); never touch :root.
	import '$lib/rb/theme.css';
	import BrowserPanel from '$lib/components/rb/BrowserPanel.svelte';
	import LibraryPreviewBar from './LibraryPreviewBar.svelte';
	import LibraryTopBar from './LibraryTopBar.svelte';
	import TrackInspector from './TrackInspector.svelte';
	import CrateDeskView from './CrateDeskView.svelte';
	import TrackDetailDrawer from './TrackDetailDrawer.svelte';
	import { onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { libraryWorkspace, publishLibrarySelection } from '$lib/library/library-workspace.svelte';
	import {
		gigDeckLoadHref,
		libraryAudioRefusal,
		libraryPreviewPlayer,
		freezeGigCarryPlayback,
		startGigCarryInLibrary,
		previewLibraryRow,
		stopLibraryPreview
	} from '$lib/library/library-preview.svelte';
	import {
		createLibraryPreviewIpc,
		installLibraryPreviewIpc
	} from '$lib/library/library-preview-ipc';
	import { setAppMode } from '$lib/rb/prefs.svelte';
	import { installLibraryCommandSession } from '$lib/rb/performance-ipc.svelte';
	import { gigRuntimeReleaseSettled, markLibraryModeExit } from '$lib/rb/library-mode-runtime';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { effectiveLibraryLayout } from '$lib/rb/skin-layout';
	import { ojSidebar } from '$lib/assistant/oj-sidebar.svelte';

	// SKINLAYOUT-8869: the skin's library preset. The three-panel extras are
	// their own lazy chunk (bundle surface three-panel-layout), fetched only
	// when a skin selects that preset.
	const layout = $derived(effectiveLibraryLayout(uiPrefs.layout_override.library, uiPrefs.ui_skin));
	let threePanel = $state<typeof import('./three-panel') | null>(null);
	let threePanelError = $state<string | null>(null);
	$effect(() => {
		if (layout !== 'three-panel' || threePanel !== null) return;
		import('./three-panel').then(
			(mod) => (threePanel = mod),
			(exc: unknown) => (threePanelError = exc instanceof Error ? exc.message : String(exc))
		);
	});

	// LIBWS-01/04/06: the browser learns it is in Library mode from this prop,
	// from its first render: it publishes its selection here, plays previews
	// through the engine-free preview player, and hands deck loads to Gig.
	const library = {
		publish: publishLibrarySelection,
		preview: previewLibraryRow,
		async loadToDeck(row: { stable_id: string }, deck: 1 | 2 | 3 | 4 | null): Promise<void> {
			// Gig comes back with empty decks (PERFMODE-14), so "next free" is 1.
			// CARRYLOAD-16490: fix a carried Gig master's live position BEFORE the
			// preview stops, or Gig reclaims it paused at where Gig was left.
			freezeGigCarryPlayback();
			stopLibraryPreview();
			// However Library mode was entered (picker, persisted mode, reload),
			// Gig must not replay the session from before it (PERFMODE-14).
			markLibraryModeExit();
			// Entered from a running Gig, its teardown may still be disposing the
			// engine: remounting Gig before it settles strands the old decks and
			// drops this load (Codex P1, PR #6189).
			await gigRuntimeReleaseSettled();
			setAppMode('performance');
			await goto(gigDeckLoadHref(row.stable_id, deck ?? 1));
		}
	};

	// Agents drive the same preview through window.musicDjToolsLibraryPreview
	// (LIBWS-04 agent parity); a selected row's refusal applies to them too.
	onMount(() =>
		installLibraryPreviewIpc(
			createLibraryPreviewIpc({
				player: libraryPreviewPlayer,
				refusal: (id) => {
					const row = libraryWorkspace.selected_rows.find((r) => r.stable_id === id);
					return row === undefined ? null : libraryAudioRefusal(row);
				}
			})
		)
	);

	// LIBWS-16583: the browser's playlist, sort and related clicks run on the
	// shared command bus, which needs a command session on this route too.
	// Started before the browser's first render so its mount-time commands run.
	onDestroy(installLibraryCommandSession());

	// PERFMODE-16122: the track Gig's master deck was playing continues here.
	onMount(startGigCarryInLibrary);

	// The preview's AudioContext and decoded audio never outlive the desk; a
	// carried track's position is kept for the return to Gig first.
	onDestroy(() => {
		freezeGigCarryPlayback();
		stopLibraryPreview();
	});
</script>

{#if threePanelError !== null}
	<p class="three-panel-error" role="alert">Three-panel layout failed to load: {threePanelError}</p>
{/if}
<CrateDeskView layout={threePanel === null ? 'crate-desk' : layout} ojOpen={ojSidebar.open}>
	{#snippet topbar()}<LibraryTopBar />{/snippet}
	{#snippet preview()}<LibraryPreviewBar />{/snippet}
	{#snippet browser()}<BrowserPanel {library} />{/snippet}
	{#snippet inspector()}<TrackInspector />{/snippet}
	{#snippet nowplaying()}{#if threePanel}<threePanel.NowPlayingPanel />{/if}{/snippet}
	{#snippet overlay()}<TrackDetailDrawer />{/snippet}
	{#snippet playingon()}{#if threePanel}<threePanel.PlayingOnStrip />{/if}{/snippet}
</CrateDeskView>

<style>
	.three-panel-error {
		position: fixed;
		bottom: 0;
		left: 0;
		z-index: 10;
		margin: 0;
		padding: 4px 8px;
		color: var(--rb-red, #ff6b6b);
	}
</style>
