<script lang="ts">
	/**
	 * /practice/<device>: practice mode for a hardware layout skin (ADR-0137).
	 * ?target=<control id> starts a drill: the named control is outlined, and the page
	 * records reach time on a hit and counts presses on any other control as misses, from the
	 * replica or the real controller (hardware hits, #10251).
	 * Agent parity: `opendj practice <device>` opens this route; the layout it renders is
	 * GET /api/v1/practice/devices/<device>.
	 */
	import {
		createPracticeLayersIpc,
		installPracticeLayersIpc
	} from '$lib/components/rb/practice/practice-pad-layers-ipc';
	import { page } from '$app/state';
	import DeviceReplica from '$lib/components/rb/practice/DeviceReplica.svelte';
	import { fetchPanelLayout, practiceMapFor } from '$lib/components/rb/practice/practice-devices';
	import { createDrill, type DrillState } from '$lib/components/rb/practice/practice-drill';
	import {
		installDrillHardwareHits,
		installPracticeSession
	} from '$lib/components/rb/practice/practice-session';
	import BrowserPanel from '$lib/components/rb/BrowserPanel.svelte';
	import { onMount } from 'svelte';
	import { beforeNavigate } from '$app/navigation';
	import '$lib/rb/theme.css';

	import type { PanelLayout } from '$lib/components/rb/practice/practice-bindings';

	const device = $derived(page.params.device ?? '');
	const target = $derived(page.url.searchParams.get('target'));

	let replica = $state<ReturnType<typeof DeviceReplica> | undefined>(undefined);
	let layout = $state<PanelLayout | null>(null);
	let loadError = $state<string | null>(null);
	let drill = createDrill(null);
	let drillState = $state<DrillState>(drill.state);

	function restart(): void {
		drillState = drill.restart(performance.now());
	}

	// A new device or target is a new drill: reload, and start timing only once the panel is up.
	$effect(() => {
		const wanted = device;
		const drilled = target;
		layout = null;
		loadError = null;
		let live = true;
		fetchPanelLayout(wanted).then(
			(loaded) => {
				if (!live) return;
				layout = loaded;
				drill = createDrill(drilled);
				drillState = drill.start(performance.now());
			},
			(err: unknown) => {
				if (live) loadError = String(err);
			}
		);
		return () => {
			live = false;
		};
	});

	$effect(() => {
		const owner = replica;
		if (owner === undefined) return;
		return installPracticeLayersIpc(
			createPracticeLayersIpc({
				dispatch: (cmd) => owner.dispatchLayer(cmd),
				query: () => owner.queryLayers()
			})
		);
	});

	// Command session, gig teardown, the rust-engine claim, replica browse/load and mixer moves
	// share installPracticeSession() and BrowserPanel's BrowseAdapter registration
	// (PRACTICE-15080, issue #11678).
	// PRACTICE-16545: Library and Player continue the track Practice was playing.
	let exitDestination: string | null = null;
	beforeNavigate((navigation) => {
		exitDestination = navigation.type === 'leave' ? null : (navigation.to?.url.pathname ?? null);
	});
	onMount(() => installPracticeSession(() => exitDestination));

	function onHit(controlId: string): void {
		drillState = drill.press(controlId, performance.now());
	}

	// Hardware hits: only while drilling, only from this route's device; no ?target=, no subscription.
	$effect(() => {
		if (layout === null || target === null) return;
		return installDrillHardwareHits(layout, practiceMapFor(layout), onHit);
	});
</script>

<svelte:head><title>Practice - {device}</title></svelte:head>

<main class="practice perf-root" data-testid="practice-page">
	{#if loadError !== null}
		<p class="error" role="alert">Could not open practice for {device}: {loadError}</p>
	{:else if layout === null}
		<p>Loading the {device} panel...</p>
	{:else}
		<header class="practice-head">
			<h1>Practice: {layout.display_name}</h1>
			<p class="note">
				Schematic replica. Works with {layout.device.toUpperCase()} MIDI. Hover any control to see what
				it does.
			</p>
			{#if target !== null}
				<p class="drill">
					Drill: reach <strong>{target}</strong>.
					<span title="Milliseconds from drill start to pressing the target control"
						>reach {drillState.reachMs ?? '-'} ms</span
					>
					<span title="Presses on other controls before the target">misses {drillState.misses}</span
					>
					<button type="button" title="Start the drill timer again" onclick={restart}
						>Restart</button
					>
				</p>
			{/if}
		</header>
		<div class="practice-replica">
			<DeviceReplica bind:this={replica} {layout} map={practiceMapFor(layout)} {target} {onHit} />
		</div>
		<BrowserPanel />
	{/if}
</main>

<style>
	.practice {
		box-sizing: border-box;
		display: grid;
		grid-template-areas:
			'head'
			'replica'
			'browser';
		grid-template-rows: auto auto minmax(280px, 1fr);
		gap: 8px;
		padding: 8px 12px 12px;
		width: 100%;
		max-width: none;
		margin: 0;
		min-height: min(100vh, 100dvh);
		background: var(--rb-bg, #121418);
		color: var(--rb-fg, #e8ebf0);
	}
	.practice-head {
		grid-area: head;
	}
	.practice-replica {
		grid-area: replica;
		max-width: 1400px;
		width: 100%;
		margin: 0 auto;
		overflow: auto;
	}
	.practice :global(.rb-browser) {
		grid-area: browser;
		min-height: 0;
	}
	h1 {
		font-size: 16px;
		margin: 0 0 4px;
	}
	.note,
	.drill {
		font-size: 12px;
		margin: 0 0 8px;
		display: flex;
		gap: 12px;
		align-items: center;
	}
	.error {
		color: #ff8a8a;
	}
</style>
