<script lang="ts">
	/**
	 * The booth's state (off / opening / live / degraded), this laptop's role and which laptop is the
	 * AUDIO laptop, with the switch (B2BBOOTH-50, 51). Inert with the engine's reason.
	 */
	import type { BoothScreen } from './booth-view';

	let {
		screen,
		settingsNote,
		onswitch
	}: { screen: BoothScreen; settingsNote: string | null; onswitch: () => void } = $props();
</script>

<div class="line" data-testid="booth-status">
	<span class="state tone-{screen.state.tone}" title={screen.state.title} data-testid="booth-state"
		>{screen.state.text}</span
	>
	{#if screen.role !== null}<span title={screen.role.title} data-testid="booth-role"
			>{screen.role.text}</span
		>{/if}
</div>
{#if screen.audio !== null}
	<div class="line">
		<span class="audio" title={screen.audio.title} data-testid="booth-audio"
			>{screen.audio.text}</span
		>
		{#if screen.audioSwitch !== null}
			<button
				type="button"
				class="rb-lit-button"
				disabled={screen.audioSwitch.disabled !== null}
				title={screen.audioSwitch.disabled === null
					? screen.audioSwitch.title
					: `${screen.audioSwitch.title} (inert: ${screen.audioSwitch.disabled})`}
				data-testid="booth-audio-switch"
				onclick={onswitch}>{screen.audioSwitch.label}</button
			>
		{/if}
	</div>
{/if}
{#if screen.inert !== null}<p class="note" title={screen.inert} data-testid="booth-inert">
		{screen.inert}
	</p>{/if}
{#if settingsNote !== null}<p
		class="note bad"
		title={settingsNote}
		data-testid="booth-settings-note"
	>
		{settingsNote}
	</p>{/if}

<style>
	.line {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.state {
		letter-spacing: 0.08em;
		font-weight: 700;
	}
	.tone-live {
		color: var(--rb-link-ok);
	}
	.tone-degraded,
	.tone-opening {
		color: var(--rb-link-warn);
	}
	.tone-off,
	.tone-unknown {
		color: var(--rb-link-off);
	}
	.audio {
		flex: 1;
		font-weight: 600;
	}
	.note {
		margin: 0;
		color: var(--rb-text-dim);
		line-height: 1.35;
	}
	.note.bad {
		color: var(--rb-text);
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
	}
</style>
