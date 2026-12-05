<script lang="ts" module>
	// Issue #10118: "taps write the grid" is remembered while the page lives
	// (closing and reopening the modal keeps it), never persisted.
	const tapGridSession = $state({ on: false });
</script>

<script lang="ts">
	import { tick } from 'svelte';
	import { clampToViewport } from '$lib/ui/clamp-to-viewport';
	import {
		DECK_IDS,
		deckEffectiveBpm,
		deckStates,
		pitchRanges
	} from '$lib/rb/audio-engine.svelte';
	import { playbackBpm } from '$lib/rb/beat-sync-math';
	import { camelotKeyColor } from '$lib/rb/camelot-color';
	import { coalesceLatest } from '$lib/rb/coalesce';
	import type { DeckId } from '$lib/rb/deck-slots';
	import {
		beatSyncFeaturesInert,
		beatSyncInertTip
	} from '$lib/player/grid-features';
	import { deckKeyAtPlayheadNow } from '$lib/player/key-playhead-lazy.svelte';
	import { deckTempoLock } from '$lib/rb/deck-tempo-lock';
	import { gridBpmWriteUnavailableReason } from '$lib/rb/grid-edit';
	import { runPerformanceCommandFromUi } from '$lib/rb/performance-ipc.svelte';
	import { isUsbTrackId } from '$lib/rb/track-source';
	import {
		halveDoubleVisibility,
		pushTempoTap,
		snapTappedBpm,
		TAP_TEMPO_MIN_TAPS,
		TAP_TEMPO_RESET_MS,
		runTempoWrites,
		tapToGridStatus,
		tapTempoBpm,
		tempoBlurCommits,
		tempoDraftCommit,
		tempoEditKeyAction,
		tempoWritesFromTargetBpm,
		writeTappedBpmToGrid
	} from '$lib/rb/tempo-edit';
	import {
		faderValueFromPitchRatio,
		pitchRatioFromFaderValue
	} from './pitch-fader-geometry';

	let {
		deckId,
		x,
		y,
		onclose
	}: {
		deckId: DeckId;
		x: number;
		y: number;
		onclose: () => void;
	} = $props();

	let pane = $state<HTMLDivElement | null>(null);
	let position = $state({ x: 0, y: 0 });
	let skipBlurCommit = $state(false);
	let drafts = $state<Record<DeckId, string>>({ 1: '', 2: '', 3: '', 4: '' });
	/** Issue #14108: the text the modal last put in each BPM field (never rendered),
	 * so a blur commits only a draft the user actually edited. */
	let shownDrafts: Record<DeckId, string> = { 1: '', 2: '', 3: '', 4: '' };

	const tempoDispatcher = coalesceLatest(async (ratio: number) => {
		await runPerformanceCommandFromUi({ type: 'tempo', deck: deckId, ratio });
	});

	$effect(() => {
		return () => {
			tempoDispatcher.cancel();
			_cancelSettledTapWrite();
		};
	});

	const masterDeckId = $derived(DECK_IDS.find((candidate) => deckStates[candidate].is_master));
	const masterBpm = $derived(masterDeckId === undefined ? null : deckEffectiveBpm(masterDeckId));

	function _effectiveBpm(id: DeckId): number | null {
		const deck = deckStates[id];
		return playbackBpm({
			beats: deck.anlz?.beatgrid.beats,
			positionSec: Math.max(0, deck.position_ms / 1000),
			tempoRatio: deck.pitch,
			tagBpm: deck.bpm
		});
	}

	function _baseBpm(id: DeckId): number | null {
		const deck = deckStates[id];
		return playbackBpm({
			beats: deck.anlz?.beatgrid.beats,
			positionSec: Math.max(0, deck.position_ms / 1000),
			tempoRatio: 1,
			tagBpm: deck.bpm
		});
	}

	/** DECKUX-13420: why the engine refuses a tempo write on this deck now, or null. */
	function _tempoLock(id: DeckId): string | null {
		return deckTempoLock(id, deckStates, DECK_IDS);
	}

	function _formatBpm(bpm: number | null): string {
		return bpm === null ? '--.--' : bpm.toFixed(2);
	}

	function _syncDraftsFromLive(): void {
		const next: Record<DeckId, string> = { 1: '', 2: '', 3: '', 4: '' };
		for (const id of DECK_IDS) {
			next[id] = _formatBpm(_effectiveBpm(id));
		}
		drafts = next;
		shownDrafts = { ...next };
	}

	function _showDraft(id: DeckId, value: string): void {
		drafts[id] = value;
		shownDrafts[id] = value;
	}

	async function placePane(): Promise<void> {
		_syncDraftsFromLive();
		await tick();
		if (pane === null) return;
		const rect = pane.getBoundingClientRect();
		position = clampToViewport(
			x,
			y,
			{ width: rect.width, height: rect.height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		const input = pane.querySelector<HTMLInputElement>(
			`[data-testid="tempo-edit-bpm-deck-${deckId}"]`
		);
		input?.focus();
		input?.select();
	}

	$effect(() => {
		void x;
		void y;
		void placePane();
	});

	async function _dispatchWrites(
		id: DeckId,
		targetBpm: number,
		pressT0Ms?: number
	): Promise<boolean> {
		const base = _baseBpm(id);
		if (base === null || _tempoLock(id) !== null) return false;
		const writes = tempoWritesFromTargetBpm({
			deck: id,
			targetBpm,
			baseBpm: base,
			currentRange: pitchRanges[id]
		});
		if (writes === null) return false;
		// A refused write (preset lock, unloaded deck) resolves ok: false rather
		// than throwing; the caller must not claim the tempo landed.
		const taken = await runTempoWrites(writes, (write) => runPerformanceCommandFromUi(write, pressT0Ms));
		_showDraft(id, _formatBpm(_effectiveBpm(id)));
		return taken;
	}

	async function commitDraft(id: DeckId, raw: string, pressT0Ms?: number): Promise<void> {
		const commit = tempoDraftCommit({
			deck: id,
			raw,
			baseBpm: _baseBpm(id),
			currentRange: pitchRanges[id]
		});
		if (commit.kind === 'write') {
			await runTempoWrites(commit.writes, (write) => runPerformanceCommandFromUi(write, pressT0Ms));
		}
		_showDraft(id, _formatBpm(_effectiveBpm(id)));
	}

	function onBpmBlur(id: DeckId, event: FocusEvent): void {
		if (skipBlurCommit) return;
		const raw = (event.currentTarget as HTMLInputElement).value;
		if (!tempoBlurCommits(raw, shownDrafts[id])) return;
		void commitDraft(id, raw);
	}

	// Escape is a `close` here too, handled once by the window listener below.
	function onBpmKeydown(id: DeckId, event: KeyboardEvent): void {
		const input = event.currentTarget as HTMLInputElement;
		const action = tempoEditKeyAction(event, input.value, _effectiveBpm(id));
		if (action.kind !== 'commit') return;
		event.preventDefault();
		void commitDraft(id, action.raw, event.timeStamp);
	}

	// I12 (TEMPO-SRC-01): tap the tempo this deck should run at. From the
	// fourth tap on, every tap applies the tapped BPM through the same writes
	// as a typed one; a pause longer than 2 s starts a new run.
	let taps: number[] = $state([]);
	/** False when the last tapped tempo could not be applied (no base BPM, or
	 * past the widest pitch range), so the title never claims it was. */
	let tapApplied = $state(true);
	const tappedBpm: number | null = $derived(tapTempoBpm(taps));
	const tapTitle: string = $derived(
		tapGridSession.on
			? tappedBpm === null
				? `Tap the beat: from the ${TAP_TEMPO_MIN_TAPS}th tap the grid takes the tapped BPM when you stop tapping (2 s)`
				: `Tapped ${tappedBpm.toFixed(2)} BPM; the grid takes ${snapTappedBpm(tappedBpm).toFixed(2)} BPM when you stop tapping`
			: tappedBpm === null
			? `Tap the beat: from the ${TAP_TEMPO_MIN_TAPS}th tap this deck runs at the tapped BPM (a 2 s pause starts over)`
			: tapApplied
				? `Tapped ${tappedBpm.toFixed(2)} BPM over the last ${taps.length - 1} intervals; this deck now runs at it`
				: `Tapped ${tappedBpm.toFixed(2)} BPM, but the tempo did not change: this track has no BPM or beatgrid to scale from, or the tempo is past the widest pitch range`
	);

	async function onTap(id: DeckId, event: MouseEvent): Promise<void> {
		// Only the primary button taps; a right or middle click is not a beat.
		if (event.button !== 0) return;
		_cancelSettledTapWrite();
		taps = pushTempoTap(taps, event.timeStamp);
		const bpm = tapTempoBpm(taps);
		if (bpm === null) return;
		_showDraft(id, _formatBpm(bpm));
		if (tapGridSession.on && _gridWriteBlocked(id) === null) {
			// The deck tempo stays put while tapping; the settled run goes to the grid.
			settledTapTimer = setTimeout(() => {
				settledTapTimer = null;
				void onWriteTapToGrid(id);
			}, TAP_TEMPO_RESET_MS);
			return;
		}
		tapApplied = await _dispatchWrites(id, bpm, event.timeStamp);
		if (!tapApplied) _showDraft(id, _formatBpm(_effectiveBpm(id)));
	}

	// Issue #10118 (rekordbox grid edit TAP): store the tapped BPM as the
	// track's grid BPM through the same PUT as `opendj track grid-edit <id> bpm`,
	// then reset this deck to 0 percent so it plays at the new grid tempo.
	let tapGridWriting = $state(false);
	let tapGridStatus = $state<string | null>(null);
	let settledTapTimer: ReturnType<typeof setTimeout> | null = null;

	function _cancelSettledTapWrite(): void {
		if (settledTapTimer !== null) clearTimeout(settledTapTimer);
		settledTapTimer = null;
	}

	function _gridWriteBlocked(id: DeckId): string | null {
		const deck = deckStates[id];
		return gridBpmWriteUnavailableReason(
			deck.stable_id, deck.anlz, deck.stable_id !== null && isUsbTrackId(deck.stable_id)
		);
	}

	async function onWriteTapToGrid(id: DeckId): Promise<void> {
		const bpm = tappedBpm;
		const blocked = _gridWriteBlocked(id);
		if (bpm === null || tapGridWriting) return;
		if (blocked !== null) {
			tapGridStatus = `Grid not written: ${blocked}`;
			return;
		}
		const anchorT = Math.max(0, deckStates[id].position_ms / 1000);
		tapGridWriting = true;
		try {
			// Issue #16932: the grid write is a `grid_edit` performance command, so
			// a preset that owns controls refuses it before anything is stored, and
			// it waits on the deck's persistence scope like the deck grid buttons.
			const result = await writeTappedBpmToGrid(bpm, {
				putGridBpm: async (snapped) => {
					const written = await runPerformanceCommandFromUi({
						type: 'grid_edit',
						deck: id,
						edit: { kind: 'bpm', bpm: snapped, anchor_t: anchorT }
					});
					if (!written.ok) throw written.error;
				},
				resetTempo: () => runPerformanceCommandFromUi({ type: 'tempo', deck: id, ratio: 1 })
			});
			tapGridStatus = tapToGridStatus(result);
		} finally {
			tapGridWriting = false;
		}
		_showDraft(id, _formatBpm(_effectiveBpm(id)));
	}

	async function onHalve(id: DeckId, event: MouseEvent): Promise<void> {
		const effective = _effectiveBpm(id);
		if (effective === null) return;
		await _dispatchWrites(id, effective / 2, event.timeStamp);
	}

	async function onDouble(id: DeckId, event: MouseEvent): Promise<void> {
		const effective = _effectiveBpm(id);
		if (effective === null) return;
		await _dispatchWrites(id, effective * 2, event.timeStamp);
	}

	function onSliderInput(event: Event): void {
		const value = Number((event.currentTarget as HTMLInputElement).value);
		if (!Number.isFinite(value)) return;
		const ratio = pitchRatioFromFaderValue(value, pitchRanges[deckId]);
		void tempoDispatcher.request(ratio);
	}

	const sliderValue = $derived(
		faderValueFromPitchRatio(deckStates[deckId].pitch, pitchRanges[deckId])
	);
	const sliderPct = $derived(Math.round((deckStates[deckId].pitch - 1) * 100));

	function closePane(): void {
		skipBlurCommit = true;
		onclose();
	}

	function onKeydown(event: KeyboardEvent): void {
		if (tempoEditKeyAction(event, '', null).kind === 'close') {
			event.preventDefault();
			closePane();
		}
	}

	function onOutsidePointerDown(event: PointerEvent): void {
		if (pane !== null && event.target instanceof Node && !pane.contains(event.target)) {
			closePane();
		}
	}

	async function toggleMaster(id: DeckId): Promise<void> {
		await runPerformanceCommandFromUi({ type: 'master', deck: id });
	}

	async function toggleBeatSync(id: DeckId): Promise<void> {
		const deck = deckStates[id];
		await runPerformanceCommandFromUi({
			type: 'beat_sync',
			deck: id,
			enabled: !deck.beat_sync_enabled
		});
	}

	async function toggleMasterTempo(id: DeckId): Promise<void> {
		const deck = deckStates[id];
		await runPerformanceCommandFromUi({
			type: 'master_tempo',
			deck: id,
			enabled: !deck.master_tempo_enabled
		});
	}

	async function toggleSyncMode(id: DeckId): Promise<void> {
		const deck = deckStates[id];
		const mode = deck.sync_mode === 'bar' ? 'beat' : 'bar';
		await runPerformanceCommandFromUi({ type: 'sync_mode', deck: id, mode });
	}

	async function nudgeKey(id: DeckId, semitones: -1 | 1): Promise<void> {
		await runPerformanceCommandFromUi({ type: 'key_nudge', deck: id, semitones });
	}
</script>

<svelte:window onkeydown={onKeydown} onpointerdowncapture={onOutsidePointerDown} />

<div
	bind:this={pane}
	class="tempo-edit-modal"
	class:primary-deck={true}
	data-testid="tempo-edit-modal"
	role="dialog"
	aria-label={`tempo edit deck ${deckId}`}
	tabindex="-1"
	style={`left:${position.x}px;top:${position.y}px`}
>
	{#if masterBpm !== null}
		<div class="master-context" title="Effective BPM of the elected tempo MASTER deck">
			Master tempo: {masterBpm.toFixed(2)} BPM
		</div>
	{/if}
	{#each DECK_IDS as id (id)}
		{@const deck = deckStates[id]}
		{@const loaded = deck.stable_id !== null}
		{@const effective = _effectiveBpm(id)}
		{@const buttons = halveDoubleVisibility(effective ?? NaN)}
		{@const beatSyncInert = beatSyncFeaturesInert(deck)}
		{@const keyPlayhead = deckKeyAtPlayheadNow(deck)}
		{@const keyText = keyPlayhead.display ?? '--'}
		{@const keyColor = camelotKeyColor(keyText === '--' ? null : keyText)}
		{@const lock = loaded ? _tempoLock(id) : null}
		<div class="deck-row" class:primary={id === deckId} class:unloaded={!loaded}>
			<span class="deck-label">CH{id}</span>
			<input
				type="text"
				class="bpm-input"
				disabled={!loaded}
				readonly={lock !== null}
				value={drafts[id]}
				data-testid={`tempo-edit-bpm-deck-${id}`}
				aria-label={`tempo bpm deck ${id}`}
				title={lock ?? (loaded ? 'Effective playback BPM' : 'No track loaded')}
				oninput={(e) => (drafts[id] = e.currentTarget.value)}
				onblur={(e) => onBpmBlur(id, e)}
				onkeydown={(e) => onBpmKeydown(id, e)}
			/>
			{#if loaded && lock === null && buttons.halve}
				<button
					type="button"
					class="halve-btn"
					data-testid={`tempo-edit-halve-deck-${id}`}
					aria-label={`halve tempo deck ${id}`}
					title="Halve effective BPM"
					onclick={(e) => void onHalve(id, e)}
				>
					Halve
				</button>
			{/if}
			{#if loaded && lock === null && buttons.double}
				<button
					type="button"
					class="double-btn"
					data-testid={`tempo-edit-double-deck-${id}`}
					aria-label={`double tempo deck ${id}`}
					title="Double effective BPM"
					onclick={(e) => void onDouble(id, e)}
				>
					Double
				</button>
			{/if}
			{#if id === deckId && loaded && lock === null}
				{@const gridBlocked = _gridWriteBlocked(id)}
				<button
					type="button"
					class="tap-btn"
					class:tapping={taps.length > 1}
					class:refused={!tapApplied}
					data-testid={`tempo-edit-tap-deck-${id}`}
					aria-label={`tap tempo deck ${id}`}
					title={tapTitle}
					onpointerdown={(e) => void onTap(id, e)}
					onclick={(e) => {
						if (e.detail === 0) void onTap(id, e);
					}}
				>
					TAP
				</button>
				<button
					type="button"
					class="tap-btn"
					disabled={tappedBpm === null || gridBlocked !== null || tapGridWriting}
					data-rust-command="grid_edit"
					data-testid={`tempo-edit-tap-to-grid-deck-${id}`}
					aria-label={`write tapped tempo to grid deck ${id}`}
					title={gridBlocked ??
						(tappedBpm === null
							? `Tap at least ${TAP_TEMPO_MIN_TAPS} times, then store the tapped BPM as this track's grid tempo`
							: `Store ${snapTappedBpm(tappedBpm).toFixed(2)} BPM as this track's grid tempo and reset the deck to 0 percent`)}
					onclick={() => void onWriteTapToGrid(id)}
				>
					Write to grid
				</button>
				<label class="tap-grid-toggle" title={gridBlocked ?? 'Taps set the grid BPM, not the deck tempo'}>
					<input
						type="checkbox"
						bind:checked={tapGridSession.on}
						disabled={gridBlocked !== null}
						data-testid={`tempo-edit-taps-write-grid-deck-${id}`}
					/>
					taps write the grid
				</label>
				{#if tapGridStatus !== null}
					<span class="tap-grid-status" data-testid={`tempo-edit-tap-grid-status-deck-${id}`}>{tapGridStatus}</span>
				{/if}
				<!-- svelte-ignore a11y_no_redundant_roles -->
				<input
					type="range"
					min="0"
					max="1"
					step="0.001"
					class="tempo-slider"
					style="width: 200px"
					value={sliderValue}
					role="slider"
					aria-orientation="horizontal"
					aria-valuenow={sliderPct}
					aria-valuemin={-pitchRanges[id]}
					aria-valuemax={pitchRanges[id]}
					data-testid={`tempo-edit-slider-deck-${id}`}
					title={`Pitch ${sliderPct >= 0 ? '+' : ''}${sliderPct}%`}
					oninput={onSliderInput}
				/>
			{/if}
			{#if lock !== null}
				<span class="tempo-lock" data-testid={`tempo-edit-lock-deck-${id}`}>{lock}</span>
			{/if}
			<div class="context-controls">
				<button
					type="button"
					class="rb-lit-button"
					class:lit={deck.is_master}
					disabled={!loaded}
					aria-pressed={deck.is_master}
					data-testid={`tempo-edit-master-deck-${id}`}
					aria-label={`master deck ${id}`}
					title="MASTER"
					onclick={() => void toggleMaster(id)}
				>
					MASTER
				</button>
				<button
					type="button"
					class="rb-lit-button"
					class:lit={deck.beat_sync_enabled && !beatSyncInert}
					disabled={!loaded || beatSyncInert}
					aria-pressed={deck.beat_sync_enabled}
					data-testid={`tempo-edit-sync-deck-${id}`}
					aria-label={`beat sync deck ${id}`}
					title={beatSyncInert ? beatSyncInertTip(deck) : 'Beat Sync'}
					onclick={() => void toggleBeatSync(id)}
				>
					BEAT SYNC
				</button>
				<button
					type="button"
					class="rb-lit-button phase-btn"
					class:lit={deck.sync_mode === 'bar'}
					disabled={!loaded}
					aria-pressed={deck.sync_mode === 'bar'}
					data-testid={`tempo-edit-phase-deck-${id}`}
					aria-label={`phase lock deck ${id}`}
					title="Phase lock (BEAT / BAR)"
					onclick={() => void toggleSyncMode(id)}
				>
					{deck.sync_mode === 'bar' ? 'BAR' : 'BEAT'}
				</button>
				<span class="key-group">
					<button
						type="button"
						class="nudge"
						disabled={!loaded || deck.key_shift_semitones === -12}
						aria-label={`lower key deck ${id}`}
						data-testid={`tempo-edit-key-down-deck-${id}`}
						onclick={() => void nudgeKey(id, -1)}
					>
						&lt;
					</button>
					<span class="key-val" style={keyColor !== null ? `color:${keyColor}` : undefined}>
						{keyText}
					</span>
					<button
						type="button"
						class="nudge"
						disabled={!loaded || deck.key_shift_semitones === 12}
						aria-label={`raise key deck ${id}`}
						data-testid={`tempo-edit-key-up-deck-${id}`}
						onclick={() => void nudgeKey(id, 1)}
					>
						&gt;
					</button>
				</span>
				<button
					type="button"
					class="rb-lit-button"
					class:lit={deck.master_tempo_enabled}
					disabled={!loaded}
					aria-pressed={deck.master_tempo_enabled}
					data-testid={`tempo-edit-mt-deck-${id}`}
					aria-label={`master tempo deck ${id}`}
					title="Master Tempo"
					onclick={() => void toggleMasterTempo(id)}
				>
					MT
				</button>
			</div>
		</div>
	{/each}
</div>

<style>
	.tempo-edit-modal {
		position: fixed;
		z-index: 1000;
		min-width: 280px;
		max-width: calc(100vw - 16px);
		max-height: calc(100vh - 16px);
		overflow: auto;
		padding: 8px;
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		background: var(--rb-panel-raised);
		box-shadow: 0 5px 18px rgb(0 0 0 / 45%);
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.master-context {
		font-size: 11px;
		color: var(--rb-text-dim);
		padding-bottom: 4px;
		border-bottom: 1px solid var(--rb-border);
	}
	.deck-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px;
		padding: 4px;
		border-radius: 3px;
	}
	.deck-row.primary {
		background: var(--rb-select);
	}
	.deck-row.unloaded {
		opacity: 0.5;
	}
	.deck-label {
		font-weight: 600;
		font-size: 11px;
		min-width: 28px;
	}
	.bpm-input {
		width: 64px;
		font: inherit;
		font-variant-numeric: tabular-nums;
		padding: 2px 4px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: var(--rb-panel);
		color: var(--rb-text);
	}
	.bpm-input:disabled {
		color: var(--rb-text-dim);
	}
	.tap-btn.tapping {
		border-color: var(--rb-accent);
	}
	.tap-btn.refused {
		border-color: var(--rb-orange);
	}
	.halve-btn,
	.double-btn,
	.tap-btn {
		font-size: 10px;
		padding: 2px 6px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: var(--rb-panel);
		color: var(--rb-text);
		cursor: pointer;
	}
	.halve-btn:hover,
	.double-btn:hover,
	.tap-btn:hover {
		background: var(--rb-select);
	}
	.tap-btn:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}
	.tap-grid-toggle {
		display: inline-flex;
		align-items: center;
		gap: 2px;
		font-size: 10px;
		color: var(--rb-text-dim);
	}
	.tap-grid-status {
		width: 100%;
		font-size: 10px;
		color: var(--rb-text-dim);
	}
	.tempo-slider {
		flex: 0 0 200px;
	}
	.tempo-lock {
		width: 100%;
		font-size: 10px;
		color: var(--rb-orange);
	}
	.context-controls {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 3px;
		width: 100%;
	}
	.context-controls .rb-lit-button {
		font-size: 9px;
		padding: 2px 4px;
	}
	.key-group {
		display: inline-flex;
		align-items: center;
		gap: 2px;
	}
	.key-group .nudge {
		font-size: 10px;
		padding: 0 4px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: var(--rb-panel);
		color: var(--rb-text);
		cursor: pointer;
	}
	.key-group .nudge:disabled {
		opacity: 0.4;
		cursor: not-allowed;
	}
	.key-val {
		font-size: 11px;
		min-width: 24px;
		text-align: center;
	}
</style>
