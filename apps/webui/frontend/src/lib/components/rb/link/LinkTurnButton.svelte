<script lang="ts">
	/**
	 * LINK-43: the ONE role control (the maintainer, Sat 10 Oct 2026): YOUR TURN while this
	 * laptop leads the Link tempo, THEIR TURN while it follows, with a switch glyph
	 * as its right-hand segment like the AutoPlay ">|" split. THEIR TURN runs Take
	 * over (`link_role` on_air); YOUR TURN is a lit state that cannot hand back
	 * (link-session has no hand-over to a peer), so it is disabled with the reason.
	 * Agent twin: window.musicDjToolsLinkTurn.switchTurn().
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { LINK_TURN_GLYPH, linkTurnButton, turnOutputNote } from '$lib/rb/link/link-turn';
	import { mixerOpenDecks } from '$lib/rb/link/link-turn.svelte';
	import { roomSpeakers } from '$lib/rb/link/room-speakers.svelte';
	import { b2bDemo } from '$lib/rb/link/b2b-demo.svelte';
	import type { LinkPanelCommand } from './link-commands';

	let {
		send,
		size = 'bar'
	}: { send: (command: LinkPanelCommand) => unknown; size?: 'bar' | 'panel' } = $props();

	const button = $derived(linkTurnButton(linkSession));
	// LINK-107: the hover also says what THIS laptop is outputting (its own mixer), so YOUR TURN
	// never reads as "you are hearing the other DJ".
	const title = $derived(
		button === null
			? ''
			: `${button.title} ${turnOutputNote(mixerOpenDecks(), b2bDemo.status?.active === true, roomSpeakers.known ? roomSpeakers.on : null)}`
	);
</script>

{#if button !== null}
	<button
		type="button"
		class="rb-lit-button turn size-{size}"
		class:lit={button.lit}
		disabled={button.action === null}
		{title}
		aria-label={`${button.label}. ${title}`}
		data-testid={size === 'bar' ? 'link-topbar-turn' : 'link-turn'}
		data-turn={button.label === 'YOUR TURN' ? 'yours' : 'theirs'}
		onclick={() => void send({ type: 'link_role', role: 'on_air' })}
		><span class="turn-label">{button.label}</span><span class="turn-glyph" aria-hidden="true"
			>{LINK_TURN_GLYPH}</span
		></button
	>
{/if}

<style>
	.turn {
		display: inline-flex;
		align-items: stretch;
		padding: 0;
		font-size: var(--rb-fs-label);
		font-weight: 700;
		letter-spacing: 0.08em;
		line-height: 1;
		white-space: nowrap;
	}
	.turn-label {
		padding: 3px 6px;
	}
	/* The right-hand segment, split by one divider line like AutoPlay's ">|". */
	.turn-glyph {
		display: inline-flex;
		align-items: center;
		padding: 0 5px;
		border-left: 1px solid var(--rb-border);
		font-weight: 400;
		letter-spacing: 0;
	}
	.turn.lit .turn-glyph {
		border-left-color: color-mix(in srgb, var(--rb-on-accent) 45%, var(--rb-accent));
	}
	.size-panel {
		flex: 1;
		font-size: var(--rb-fs-browser);
		justify-content: space-between;
	}
	.size-panel .turn-label {
		flex: 1;
		padding: 7px 10px;
	}
	.size-panel .turn-glyph {
		padding: 0 10px;
	}
	/* YOUR TURN is a state, not an inert control: a lit fill at 0.75 would drop
	   its ink under 4.5:1, so it keeps full opacity; the cursor stays default. */
	.turn.lit:disabled {
		opacity: 1;
	}
	.turn:not(:disabled):not(.lit):hover {
		background: color-mix(in srgb, var(--rb-panel-raised) 88%, var(--rb-text));
	}
</style>
