<!--
	Issue #10119 (I/O panel): Mixer Mode, internal or external, and the saved
	deck to output-pair map. External sends each mapped deck to its own USB
	pair past the crossfader, for a hardware mixer. The engine reads the setting
	at its next start only, so a change while decks play shows a restart line.
	Agent twin: the `mixer_mode` command, `opendj mixer_mode`, mixer.mixer_mode
	in the mirror. Issue #16021: the panel dispatches that same command, so a
	preset lifecycle lock refuses a UI edit exactly as it refuses an agent.
-->
<script lang="ts">
	import { DECK_IDS } from '$lib/player/constants';
	import { externalRoutingView } from '$lib/rb/external-routing-live';
	import {
		EXTERNAL_OUTPUT_MAX_CHANNEL,
		externalPairChoices,
		externalOutputsSpec,
		mixerModeView,
		usbPairLabel,
		type ExternalOutputs,
		type MixerMode
	} from '$lib/rb/mixer-mode';
	import { runPerformanceCommandFromUi } from '$lib/rb/performance-ipc.svelte';
	import type { PerformanceUiCommandResult } from '$lib/rb/performance-ipc-types';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { TOOLTIP_INFREQUENT } from '$lib/ui/tooltip-timing';
	import ControlExplainer from '../deck/ControlExplainer.svelte';
	import { externalMixerBullets } from './headphone-io-copy';

	let pickError = $state<string | null>(null);
	const live = $derived(externalRoutingView());
	const view = $derived(
		mixerModeView({
			mode: uiPrefs.mixer_mode,
			outputs: uiPrefs.external_outputs,
			active: live.routing,
			activeSource: live.source,
			outputChannels: live.output_channels
		})
	);
	// Offer every pair up to USB 31/32 so a map can be set before the interface is the output;
	// a pair past the device's channels shows the "needs N output channels" text below.
	const pairChoices = externalPairChoices(EXTERNAL_OUTPUT_MAX_CHANNEL);

	function _refusalText(result: PerformanceUiCommandResult): string | null {
		if (result.ok) return null;
		const { error } = result;
		return error instanceof Error ? error.message : String(error);
	}

	function _savedPairValue(deck: (typeof DECK_IDS)[number]): string {
		const left = uiPrefs.external_outputs[String(deck) as '1'];
		return left === undefined ? '' : String(left);
	}

	async function chooseMode(mode: MixerMode, event: MouseEvent): Promise<void> {
		pickError = null;
		const result = await runPerformanceCommandFromUi({ type: 'mixer_mode', mode }, event.timeStamp);
		pickError = _refusalText(result);
	}

	async function choosePair(
		deck: (typeof DECK_IDS)[number],
		select: HTMLSelectElement,
		event: Event
	): Promise<void> {
		pickError = null;
		const next: ExternalOutputs = { ...uiPrefs.external_outputs };
		const key = String(deck) as '1';
		if (select.value === '') delete next[key];
		else next[key] = Number(select.value);
		const result = await runPerformanceCommandFromUi(
			{ type: 'mixer_mode', outputs: externalOutputsSpec(next) },
			event.timeStamp
		);
		pickError = _refusalText(result);
		// A refused pick leaves the saved value unchanged, so Svelte has nothing to re-render:
		// put the select back on the saved pair by hand.
		if (pickError !== null) select.value = _savedPairValue(deck);
	}
</script>

<section class="em" aria-label="Mixer mode" data-io-mixer-mode-section>
	<div class="em-heading">
		<ControlExplainer
			title="MIXER MODE"
			bullets={externalMixerBullets}
			tooltip={TOOLTIP_INFREQUENT}
			placement="right"
		>
			<h3>Mixer mode</h3>
		</ControlExplainer>
		<span class="em-row" role="group" aria-label="mixer mode">
			<button
				type="button"
				aria-pressed={view.mode === 'internal'}
				data-performance-control="mixer-mode-internal"
				onclick={(event) => void chooseMode('internal', event)}>Internal</button
			>
			<button
				type="button"
				aria-pressed={view.mode === 'external'}
				data-performance-control="mixer-mode-external"
				onclick={(event) => void chooseMode('external', event)}>External</button
			>
		</span>
	</div>
	{#if view.mode === 'external'}
		<p class="em-status" data-mixer-mode-channels>
			Output device: {view.output_channels === null
				? 'channel count known once audio starts'
				: `${view.output_channels} output channels`}.
		</p>
		{#each DECK_IDS as deck (deck)}
			<label class="em-row" data-mixer-mode-deck={deck}>
				<span class="em-deck">DECK {deck}</span>
				<select
					aria-label="deck {deck} output pair"
					value={_savedPairValue(deck)}
					onchange={(event) => void choosePair(deck, event.currentTarget, event)}
				>
					<option value="">internal mixer</option>
					{#each pairChoices as left (left)}<option value={String(left)}
							>{usbPairLabel(left)}</option
						>{/each}
				</select>
			</label>
		{/each}
	{/if}
	{#if view.active !== null && view.active.source === 'url'}
		<p class="em-status" data-mixer-mode-url-override>
			This page load uses the address ?extroute= routing, not the saved map.
		</p>
	{/if}
	{#if live.yielded_to_djio}
		<p class="em-status" data-mixer-mode-djio-override>
			This page load uses the address ?djio= controller output, not the saved map.
		</p>
	{/if}
	{#if view.channel_error !== null}
		<p class="em-error" role="alert" data-mixer-mode-channel-error>{view.channel_error}</p>
	{/if}
	{#if pickError !== null}
		<p class="em-error" role="alert">{pickError}</p>
	{/if}
	{#if view.restart_required}
		<p class="em-warn" role="status" data-mixer-mode-restart>
			Restart the engine to apply: the live audio graph still uses the previous routing.
		</p>
	{/if}
</section>

<style>
	.em {
		display: grid;
		gap: 4px;
		padding: 8px 0;
		border-bottom: 1px solid var(--rb-border, #333);
	}
	.em-heading {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 6px;
	}
	.em-heading h3 {
		margin: 0;
		font-size: inherit;
	}
	.em-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px;
	}
	.em-deck {
		min-width: 52px;
	}
	.em select {
		min-width: 0;
		max-width: 100%;
		font: inherit;
	}
	.em button {
		background: var(--rb-panel-raised, #1a1e25);
		border: 1px solid var(--rb-border, #333);
		border-radius: 3px;
		color: var(--rb-text, #c8cdd2);
		padding: 3px 6px;
		font: inherit;
	}
	.em button[aria-pressed='true'] {
		border-color: var(--rb-accent, #4aa3ff);
		color: var(--rb-accent, #4aa3ff);
	}
	.em-status {
		margin: 0;
		color: var(--rb-text-dim, #838990);
		font-size: 10px;
		line-height: 1.35;
		overflow-wrap: anywhere;
	}
	.em-warn,
	.em-error {
		margin: 0;
		color: var(--rb-warn, #e0a040);
		overflow-wrap: anywhere;
	}
</style>
