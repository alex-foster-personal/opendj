<script lang="ts" module>
	import type { LinkPanelCommand } from './link-commands';

	export type LiveControlCommand = LinkPanelCommand;
</script>

<script lang="ts">
	/**
	 * The top bar's B2B LINK button once link.tempo_sync is on (LINK-10/11);
	 * `LinkTopBarControl` loads this only then. Every press goes through `send`,
	 * the typed dispatcher's UI entry point, so HTTP and the CLI reach the same
	 * code. The B2B Link panel (LINK-20) loads on first open, never on the top
	 * bar's first paint; the top-bar Link status comes from the Link chunk.
	 */
	import { tick } from 'svelte';
	import { linkTempo, linkTempoAvailable } from '$lib/rb/link/link-tempo.svelte';
	import { clampToViewport } from '$lib/ui/clamp-to-viewport';
	import { linkChunk, linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { linkComponents, loadLinkLive } from '$lib/rb/link/link-session-lazy';
	import { linkPresence } from '$lib/rb/link/link-view';
	import { pushToast } from '$lib/stores.svelte';
	import LinkButtonPeople from './LinkButtonPeople.svelte';
	import { currentPeopleRows, installLinkPeopleToasts } from '$lib/rb/link/link-people.svelte';
	import { ensureB2bNameOnFirstUse } from '$lib/rb/link/b2b-name.svelte';
	import { installB2bWindowHook } from './b2b-join';
	import { linkPanelUi } from './link-panel-ui.svelte';
	import { peerDecks } from '$lib/rb/link/b2b-peer.svelte';
	import { linkButtonLinked } from '$lib/rb/link/link-button-tone';
	import {
		installLinkSessionTempo,
		installLinkSessionTempoWindowHook
	} from '$lib/rb/link/link-session-tempo.svelte';
	import { installLinkTurnWindowHook } from '$lib/rb/link/link-turn.svelte';
	import { b2bRequests, watchB2bRequests } from './b2b-requests.svelte';

	let {
		send,
		onPanelOpen
	}: {
		send: (command: LiveControlCommand) => unknown;
		/** LINK-33: tells the top bar when the LINK panel opens or closes, so it hides the LINK explainer. */
		onPanelOpen?: ((open: boolean) => void) | undefined;
	} = $props();

	const live = $derived(linkTempoAvailable());

	// LINK-20: the top-bar Link status ships in the Link chunk. Tempo-only LINK (or a LINK
	// joined elsewhere) can be on before any B2B session loaded it, so load it then.
	const linkOn: boolean = $derived(linkTempo.enabled || linkSession.enabled);
	const LinkStatus = $derived(linkOn ? (linkComponents()?.LinkTopBarStatus ?? null) : null);
	$effect(() => {
		if (!linkOn || linkChunk.loaded) return;
		loadLinkLive().catch((error: unknown) =>
			pushToast(
				`Link: could not load the Link status: ${error instanceof Error ? error.message : String(error)}`,
				'error'
			)
		);
	});

	// LINK-33: the LINK panel's open state is shared so the top bar can hide the
	// LINK hover explainer the moment the panel opens; FX keeps its own.
	const panelOpen = $derived(linkPanelUi.open);
	$effect(() => {
		onPanelOpen?.(linkPanelUi.open);
	});
	function setPanelOpen(open: boolean): void {
		linkPanelUi.open = open;
	}
	let panelStyle = $state('');
	let linkButton: HTMLButtonElement | null = $state(null);
	const linkPanel = $derived(panelOpen ? import('./LinkB2bPanel.svelte') : null);
	// B2BNEAR-03: the Accept prompt loads only once a nearby Open DJ has asked.
	const requestPrompt = $derived(
		b2bRequests.list.length > 0 ? import('./B2bRequestPrompt.svelte') : null
	);
	$effect(() => {
		if (!live) return;
		return watchB2bRequests();
	});

	async function togglePanel(): Promise<void> {
		setPanelOpen(!panelOpen);
		// M-70: the first LINK press reads the DJ name; a signed-in account's name is saved, else the panel asks.
		if (panelOpen) {
			ensureB2bNameOnFirstUse().catch((error: unknown) =>
				pushToast(
					`Link: could not read the DJ name: ${error instanceof Error ? error.message : String(error)}`,
					'error'
				)
			);
		}
		const anchor = linkButton;
		if (!panelOpen || anchor === null) return;
		const r = anchor.getBoundingClientRect();
		await tick();
		const size = { width: 302, height: 560 };
		const box = clampToViewport(r.left, r.bottom + 6, size, {
			width: window.innerWidth,
			height: window.innerHeight
		});
		panelStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px`;
	}

	// LINK-40: the session tempo controls (panel nudge / ramp and the agent hook
	// window.musicDjToolsLinkTempo) step the held deck through this same `send`,
	// so they exist whenever the live LINK button does, panel open or not.
	$effect(() => {
		if (!live) return;
		installLinkSessionTempo(async (command) => send(command));
		const takeOver = async () => send({ type: 'link_role', role: 'on_air' });
		const removeHook = installLinkSessionTempoWindowHook(takeOver);
		// LINK-43/44: switch turn and read the ON AIR decks without the UI.
		const removeTurnHook = installLinkTurnWindowHook(takeOver);
		// B2B LINK one-step join: window.musicDjToolsB2b.{inviteCode, join(code), joinWithoutPartner, leave}.
		const removeB2bHook = installB2bWindowHook(async (command) => send(command));
		return () => {
			removeHook();
			removeTurnHook();
			removeB2bHook();
			installLinkSessionTempo(null);
		};
	});

	// LINK-20: toast each new Link notice from the store: `tempoNotice` (the ON AIR
	// laptop followed a peer's tempo change) and `roleReason` (the role changed on
	// its own, e.g. another peer took the timeline). Only on the LINK instance,
	// once per change.
	let lastTempoNotice: string | null = null;
	let lastRoleReason: string | null = null;
	$effect(() => {
		const notice = linkSession.tempoNotice;
		if (notice === lastTempoNotice) return;
		lastTempoNotice = notice;
		if (notice !== null)
			pushToast(`Link: ${notice}`, 'info', undefined, undefined, {}, 'link-tempo-notice');
	});
	$effect(() => {
		const reason = linkSession.roleReason;
		if (reason === lastRoleReason) return;
		lastRoleReason = reason;
		if (reason !== null)
			pushToast(`Link: ${reason}`, 'info', undefined, undefined, {}, 'link-role-reason');
	});

	// M-03/04/05/40/71/28: who is linked, re-read once a second so a stale PEER answer drops on time.
	let peopleNowMs = $state(performance.now());
	$effect(() => {
		// TOPBAR-02: also while a PEER answer is held, so a paired laptop that goes quiet drops the purple on time.
		if (!live || (!linkPresence(linkSession).enabled && peerDecks.answer === null)) return;
		const timer = setInterval(() => (peopleNowMs = performance.now()), 1000);
		return () => clearInterval(timer);
	});
	const peopleRows = $derived(currentPeopleRows(peopleNowMs));
	$effect(() => {
		if (!live) return;
		return installLinkPeopleToasts();
	});

	// LINK-41 / TOPBAR-02: LINK is a lit button (DESIGN.md section 4), lit (Link purple) only while
	// actively LINKED (joined, healthy, another peer in the session) or PAIRED (a live Open DJ answer).
	const linkLit = $derived(
		linkButtonLinked({ tempo: linkTempo, peer: peerDecks, nowMs: peopleNowMs })
	);

	const linkTitle = $derived(
		!linkTempo.enabled
			? 'Open B2B Link: join the Ableton Link session through Carabiner, see peers, the shared beat and who is ON AIR.'
			: linkTempo.error !== null
				? `Link: ${linkTempo.error}. Click to open B2B Link.`
				: `Link on: ${peopleRows.map((r) => r.name).join(', ') || 'no one yet'}; session tempo ${linkTempo.session_bpm?.toFixed(2) ?? '--'} BPM. Click to open B2B Link.`
	);
</script>

<!-- LINK-106: the purple LINK section: the LINK button plus, while Link is on, DEMO,
	     YOUR / THEIR TURN and SHOUT, all inside one Link-purple frame. -->
<span
	class="link-section"
	class:joined={linkTempo.enabled || linkSession.enabled}
	data-testid="link-section"
>
	<button
		type="button"
		class="rb-lit-button link-btn live"
		class:lit={linkLit}
		class:faulted={linkTempo.enabled && linkTempo.error !== null}
		bind:this={linkButton}
		aria-label="B2B LINK"
		aria-pressed={linkTempo.enabled}
		aria-expanded={panelOpen}
		title={linkTitle}
		onclick={() => void togglePanel()}><LinkButtonPeople rows={peopleRows} /></button
	>
	{#if LinkStatus !== null}
		<LinkStatus {send} />
	{/if}
</span>
{#if linkPanel !== null}
	{#await linkPanel then mod}
		<mod.default style={panelStyle} {send} onclose={() => setPanelOpen(false)} />
	{/await}
{/if}
{#if requestPrompt !== null}
	{#await requestPrompt then mod}
		<mod.default {send} />
	{/await}
{/if}

<style>
	/* The top bar's own .tb-icon / .link-btn rules are scoped to it, so the live
	   buttons carry the same look here. */
	.tb-icon {
		display: flex;
		align-items: center;
		justify-content: center;
		background: transparent;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		cursor: pointer;
		font-family: var(--rb-font);
		font-size: 10px;
		padding: 2px 4px;
		line-height: 1;
	}
	.tb-icon.active {
		color: var(--rb-accent);
		border-color: var(--rb-accent);
	}
	/* LINK-41: the look comes from .rb-lit-button (theme.css): raised fill,
	   lit = accent fill + glow. Hover is one fill step lighter, never a hue shift (lit steps darker, see below). */
	.link-btn {
		letter-spacing: 0.08em;
		line-height: 1;
	}
	.link-btn:not(.lit):not(.faulted):hover {
		background: color-mix(in srgb, var(--rb-panel-raised) 88%, var(--rb-text));
	}
	/* Purple is Link's colour (the maintainer, Sat 10 Oct 2026; mock v5 V3-1): joined, the button
	   wears a Link-purple frame on a faint purple wash instead of the accent fill, so
	   your blue face and the purple face both read on it. Label stays body ink (AA). */
	/* Specificity beats the skins' `.rb-lit-button.lit` ink overrides (theme.css), which assume an accent fill. */
	:global(html) :global(.perf-root) .link-btn.live.lit,
	:global(html) :global(.perf-root) .link-btn.live.lit:hover {
		background: color-mix(in srgb, var(--rb-link) 16%, var(--rb-panel-raised));
		border-color: var(--rb-link);
		color: var(--rb-text);
		box-shadow: none;
	}
	/* LINK-106: one Link-purple section holds LINK, DEMO, the turn button and SHOUT while
	   Link is on, so they read as one group (the maintainer, Mon 12 Oct 2026). Off, it is invisible. */
	/* A full-height band of the top bar: its top and bottom are the bar's own edges, so
	   only the sides carry the purple rule (a boxed frame did not fit the 28 px bar). */
	.link-section {
		display: inline-flex;
		align-items: center;
		box-sizing: border-box;
		height: var(--rb-topbar-h);
		border-left: 1px solid transparent;
		border-right: 1px solid transparent;
	}
	.link-section.joined {
		padding: 0 6px 0 2px;
		border-left-color: var(--rb-link);
		border-right-color: var(--rb-link);
		background: color-mix(in srgb, var(--rb-link) 12%, transparent);
	}
	/* Inside the section the lit LINK button drops its own purple frame: the section is it. */
	:global(html) :global(.perf-root) .link-section.joined .link-btn.live.lit {
		border-color: transparent;
	}
	.link-btn.faulted {
		color: var(--rb-link-warn);
		border-color: var(--rb-link-warn);
	}
	/* LINK-33: the label on top, the mini 4-beat meter just under it, inside the
	   button so it costs no top bar width. */
	.link-btn.live {
		display: inline-flex;
		flex-direction: column;
		align-items: stretch;
		justify-content: center;
		gap: 2px;
		padding: 2px 8px 2px;
	}
</style>
