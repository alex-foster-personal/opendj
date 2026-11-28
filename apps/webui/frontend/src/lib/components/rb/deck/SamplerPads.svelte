<script lang="ts">
	// Sampler pad mode (SAMPLER #9991): the cue bank's eight pads play the
	// classic sampler unit, mimicking rekordbox's SAMPLER pads. Pads 1-8 are
	// slots 1-8 of the active bank (the page toggle reaches 9-16); a press
	// sends sampler_unit_trigger held:true and the release held:false, so a
	// gate slot plays while the pad is down. A lit pad follows the slot's
	// playing phase. The header holds the bank selector (A to D), the page
	// toggle and the sampler volume; right-click a pad to load the deck's
	// track, clear it or set its play mode. Bank and page live in the classic
	// sampler store, so the UI mirror's sampler_unit section reports them.
	import {
		SAMPLER_BANK_LETTERS,
		SAMPLER_MODE_LABELS,
		SAMPLER_PAD_MODES,
		samplerBankCommand,
		samplerPadCommand,
		samplerPadLabel,
		samplerPadMenuCommand,
		samplerPageLabel,
		samplerPageToggleCommand,
		samplerVolumeCommand,
		type SamplerPadMenuAction
	} from '$lib/rb/sampler-pads';
	import { classicSampler, classicSlotPhase } from '$lib/player/sampler/classic-sampler.svelte';
	import { samplerPadAddresses } from '$lib/player/sampler/classic-sampler-mirror';
	import {
		MASTER_GAIN_DB_MAX,
		MASTER_GAIN_DB_MIN,
		slotAt,
		slotLabel,
		type SlotAddress
	} from '$lib/player/sampler/classic-sampler-logic';
	import type { DeckState } from '$lib/rb/deck-state-types';
	import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { deckPadSelId } from './deck-pad-selector-ids';

	let {
		deck,
		pending,
		onPress
	}: {
		deck: DeckState;
		pending: boolean;
		onPress: (command: PerformanceCommand) => Promise<{ ok: boolean }>;
	} = $props();

	const bank = $derived(classicSampler.unit.active_bank);
	const page = $derived(classicSampler.page);
	const pads = $derived(
		samplerPadAddresses(bank, page).map((a, i) => {
			const slot = slotAt(classicSampler.unit, a);
			return {
				a,
				number: i + 1,
				label: samplerPadLabel(slot, a),
				filled: slot !== null,
				mode: slot?.mode ?? null,
				lit: slot !== null && classicSlotPhase(a) === 'playing'
			};
		})
	);
	let menuFor: SlotAddress | null = $state(null);

	// An empty pad sends nothing (rekordbox ignores it); right-click loads it.
	function down(a: SlotAddress, filled: boolean, ev: PointerEvent): void {
		if (ev.button !== 0 || !filled) return;
		void onPress(samplerPadCommand(a, true));
	}

	function up(a: SlotAddress, filled: boolean, ev: PointerEvent): void {
		if (ev.button !== 0 || !filled) return;
		void onPress(samplerPadCommand(a, false));
	}

	function openMenu(a: SlotAddress, ev: MouseEvent): void {
		ev.preventDefault();
		menuFor = a;
	}

	async function pick(action: SamplerPadMenuAction): Promise<void> {
		if (menuFor === null) return;
		const command = samplerPadMenuCommand(menuFor, action, deck);
		menuFor = null;
		if (command !== null) await onPress(command);
	}
</script>

<div class="sampler-pads" role="group" aria-label={`sampler pads deck ${deck.deck_id}`}>
	<div class="head">
		{#each SAMPLER_BANK_LETTERS as letter, i (letter)}
			<button
				type="button"
				class="bank"
				aria-pressed={bank === i}
				disabled={pending}
				data-testid={`sampler-bank-${deck.deck_id}-${letter}`}
				title={`sampler bank ${letter}`}
				onclick={() => void onPress(samplerBankCommand(i))}>{letter}</button
			>
		{/each}
		<button
			type="button"
			class="page"
			disabled={pending}
			data-testid={`sampler-page-${deck.deck_id}`}
			title={`pads play slots ${samplerPageLabel(page)}; switch to ${samplerPageLabel(page === 0 ? 1 : 0)}`}
			onclick={() => void onPress(samplerPageToggleCommand(page))}>{samplerPageLabel(page)}</button
		>
		<input
			class="volume"
			type="range"
			min={MASTER_GAIN_DB_MIN}
			max={MASTER_GAIN_DB_MAX}
			step="1"
			value={classicSampler.master_gain_db}
			disabled={pending}
			aria-label={`sampler volume deck ${deck.deck_id}`}
			data-testid={`sampler-volume-${deck.deck_id}`}
			title={`sampler volume ${classicSampler.master_gain_db} dB`}
			oninput={(ev) => void onPress(samplerVolumeCommand(Number(ev.currentTarget.value)))}
		/>
	</div>
	<div class="grid">
		{#each [pads.slice(0, 4), pads.slice(4, 8)] as column, columnIndex (columnIndex)}
			<div class="pad-col">
				{#each column as pad (pad.a.slot)}
					<button
						type="button"
						class="pad"
						class:lit={pad.lit}
						class:empty={!pad.filled}
						disabled={pending}
						use:selectorNode={{
							id: deckPadSelId(deck.deck_id, pad.number),
							kind: 'leaf',
							enabled: !pending
						}}
						aria-label={`sampler pad ${slotLabel(pad.a)} deck ${deck.deck_id}`}
						data-testid={`sampler-pad-${deck.deck_id}-${pad.number}`}
						data-performance-control="sampler-pad"
						data-playing={pad.lit}
						title={pad.filled
							? `${slotLabel(pad.a)}: ${pad.label} (${SAMPLER_MODE_LABELS[pad.mode!]}); right-click for options`
							: `${slotLabel(pad.a)} is empty; right-click to load this deck's track`}
						onpointerdown={(ev) => down(pad.a, pad.filled, ev)}
						onpointerup={(ev) => up(pad.a, pad.filled, ev)}
						oncontextmenu={(ev) => openMenu(pad.a, ev)}
					>
						<span class="letter">{slotLabel(pad.a)}</span>
						<span class="name">{pad.label}</span>
					</button>
				{/each}
			</div>
		{/each}
	</div>
	{#if menuFor !== null}
		<div class="menu" role="menu" aria-label={`sampler slot ${slotLabel(menuFor)} options`}>
			<button
				type="button"
				role="menuitem"
				disabled={deck.stable_id === null}
				onclick={() => void pick({ kind: 'load' })}>Load deck track</button
			>
			<button type="button" role="menuitem" onclick={() => void pick({ kind: 'clear' })}
				>Clear</button
			>
			{#each SAMPLER_PAD_MODES as mode (mode)}
				<button type="button" role="menuitem" onclick={() => void pick({ kind: 'mode', mode })}
					>{SAMPLER_MODE_LABELS[mode]}</button
				>
			{/each}
			<button type="button" role="menuitem" onclick={() => (menuFor = null)}>Close</button>
		</div>
	{/if}
</div>

<style>
	.sampler-pads {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: 3px;
		width: 100%;
	}
	.head {
		display: flex;
		align-items: center;
		gap: 3px;
	}
	.bank,
	.page,
	.menu button {
		padding: 0 4px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		color: var(--rb-text);
		font-size: var(--rb-fs-label, 10px);
		cursor: pointer;
	}
	.bank[aria-pressed='true'] {
		border-color: var(--rb-accent, #4aa3ff);
		color: var(--rb-accent, #4aa3ff);
	}
	.volume {
		flex: 1 1 auto;
		min-width: 40px;
		height: 12px;
	}
	.grid {
		display: flex;
		gap: 4px;
	}
	.pad-col {
		display: flex;
		flex-direction: column;
		gap: 3px;
		flex: 1 1 0;
		min-width: 0;
	}
	.pad {
		display: flex;
		align-items: center;
		gap: 6px;
		height: 18px;
		box-sizing: border-box;
		padding: 0 6px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		color: var(--rb-text);
		font-size: var(--rb-fs-label, 10px);
		cursor: pointer;
		overflow: hidden;
	}
	.pad.lit {
		background: rgba(74, 163, 255, 0.35);
		border-color: var(--rb-accent, #4aa3ff);
	}
	.pad.empty .name {
		color: var(--rb-text-dim);
	}
	.pad:disabled {
		opacity: 0.55;
		cursor: default;
	}
	.letter {
		color: var(--rb-text-dim);
	}
	.name {
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.menu {
		position: absolute;
		z-index: 5;
		top: 18px;
		right: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding: 3px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
	}
</style>
