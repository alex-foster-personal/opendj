<script lang="ts">
	/**
	 * The shared booth's front door (B2BBOOTH-121): START SHARED BOOTH with the room audio choice while
	 * the engine's booth is off, LEAVE BOOTH while it is open, and the engine's refusal of either.
	 * Placement is provisional (the B2B UI tidy with the maintainer); it sits first in the booth section so it is
	 * the obvious next step after pairing on the B2B PARTNER tab.
	 */
	import type { BoothAudioChoice, BoothDoorView } from './booth-view';

	let {
		door,
		onstart,
		onleave,
		onaudio
	}: {
		door: BoothDoorView;
		onstart: () => void;
		onleave: () => void;
		onaudio: (value: BoothAudioChoice) => void;
	} = $props();
</script>

<div class="door" data-testid="booth-door">
	{#if door.start !== null}
		<button
			type="button"
			class="rb-lit-button start"
			disabled={door.start.disabled !== null}
			title={door.start.disabled === null
				? door.start.title
				: `${door.start.title} (inert: ${door.start.disabled})`}
			data-testid="booth-start"
			onclick={onstart}>{door.start.label}</button
		>
	{/if}
	{#if door.audio !== null}
		<select
			class="audio"
			value={door.audio.value}
			disabled={door.audio.disabled !== null}
			title={door.audio.disabled === null
				? door.audio.title
				: `${door.audio.title} (inert: ${door.audio.disabled})`}
			data-testid="booth-start-audio"
			onchange={(event) =>
				onaudio((event.currentTarget as HTMLSelectElement).value as BoothAudioChoice)}
		>
			{#each door.audio.options as option (option.value)}
				<option value={option.value}>{option.label}</option>
			{/each}
		</select>
	{/if}
	{#if door.leave !== null}
		<button
			type="button"
			class="rb-lit-button"
			disabled={door.leave.disabled !== null}
			title={door.leave.disabled === null
				? door.leave.title
				: `${door.leave.title} (inert: ${door.leave.disabled})`}
			data-testid="booth-leave"
			onclick={onleave}>{door.leave.label}</button
		>
	{/if}
	{#if door.note !== null}<span class="note" title={door.note.title} data-testid="booth-door-note"
			>{door.note.text}</span
		>{/if}
</div>

<style>
	.door {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.start {
		font-weight: 700;
	}
	.audio {
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		padding: 2px 4px;
	}
	.note {
		color: var(--rb-text);
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
	}
</style>
