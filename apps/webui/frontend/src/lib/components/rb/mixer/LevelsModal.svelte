<script lang="ts">
	/**
	 * MIXUX-15653 (owner, Mon 16 Nov 2026): the per channel R and M meter
	 * calibration buttons and the auto gain number left the channel strips
	 * ("not core functionality and is cluttering"). They live here, one row per
	 * channel, with the same behaviour and the same agent routes:
	 * `level_calibration` for R and M, `auto_gain_offset` for the user's own
	 * value. Opened by drawer_open {drawer: 'levels'} or the speaker arrow.
	 */
	import { DECK_IDS } from '$lib/player/constants';
	import type { DeckId } from '$lib/rb/deck-slots';
	import { applyLevelCalibration } from '$lib/rb/level-calibration-command';
	import { levelCalibrationTitle, type LevelCalibrationKind } from '$lib/rb/level-calibration-view';
	import { levelsModal, setLevelsModalOpen } from '$lib/rb/levels-modal.svelte';
	import { OVERLAY_Z_INDEX } from '$lib/overlays/overlay-stack';
	import { runPerformanceCommandFromUi, uiPrefs } from '$lib/rb/performance-ipc.svelte';
	import AutoGainReadout from './AutoGainReadout.svelte';

	function calibrationEnabled(kind: LevelCalibrationKind): boolean {
		return kind === 'red'
			? uiPrefs.level_calibration.red_enabled
			: uiPrefs.level_calibration.ceiling_enabled;
	}

	function calibrationDbfs(kind: LevelCalibrationKind): number | null {
		return kind === 'red'
			? uiPrefs.level_calibration.red_dbfs
			: uiPrefs.level_calibration.ceiling_dbfs;
	}

	/** Off -> click (re)captures this channel's level and arms it; on -> click disarms
	 * and keeps the number. Same `applyLevelCalibration` the agent command runs. */
	function toggleCalibration(deckId: DeckId, kind: LevelCalibrationKind): void {
		applyLevelCalibration(deckId, kind, !calibrationEnabled(kind));
	}

	function autoGainOffset(deck: DeckId, offsetDb: number | null, stableId: string) {
		return runPerformanceCommandFromUi({
			type: 'auto_gain_offset',
			deck,
			offset_db: offsetDb,
			stable_id: stableId
		});
	}

	function onKeydown(event: KeyboardEvent): void {
		if (levelsModal.open && event.key === 'Escape') {
			event.preventDefault();
			setLevelsModalOpen(false);
		}
	}
</script>

<svelte:window onkeydown={onKeydown} />

{#if levelsModal.open}
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div
		class="levels-backdrop"
		style={`z-index:${OVERLAY_Z_INDEX.levels}`}
		data-testid="levels-backdrop"
		onclick={() => setLevelsModalOpen(false)}
	></div>
	<div
		class="levels-modal"
		role="dialog"
		aria-modal="true"
		aria-label="Levels"
		data-testid="levels-modal"
		style={`z-index:${OVERLAY_Z_INDEX.levels + 1}`}
	>
		<header>
			<h2>Levels</h2>
			<button
				type="button"
				class="close"
				aria-label="close levels"
				onclick={() => setLevelsModalOpen(false)}>Close</button
			>
		</header>
		<p class="hint">
			Auto gain per channel, and the meter calibration: R sets the meter red mark, M the master
			ceiling, each from the loud passage playing on that channel now.
		</p>
		<div class="rows" role="table" aria-label="levels per channel">
			<div class="row head" role="row">
				<span role="columnheader">Ch</span>
				<span role="columnheader">Auto gain</span>
				<span role="columnheader">R</span>
				<span role="columnheader">M</span>
			</div>
			{#each DECK_IDS as deckId (deckId)}
				<div class="row" role="row" data-levels-channel={deckId}>
					<span class="ch" role="cell">{deckId}</span>
					<span role="cell">
						<AutoGainReadout
							{deckId}
							inline
							onoffset={(db, id) => autoGainOffset(deckId, db, id)}
						/>
					</span>
					{#each ['red', 'ceiling'] as const as kind (kind)}
						<span role="cell">
							<button
								type="button"
								class="cal-btn"
								class:active={calibrationEnabled(kind)}
								aria-pressed={calibrationEnabled(kind)}
								aria-label={`${kind === 'red' ? 'meter red anchor' : 'master ceiling'} channel ${deckId}`}
								title={levelCalibrationTitle(kind, calibrationDbfs(kind), calibrationEnabled(kind))}
								onclick={() => toggleCalibration(deckId, kind)}>{kind === 'red' ? 'R' : 'M'}</button
							>
						</span>
					{/each}
				</div>
			{/each}
		</div>
	</div>
{/if}

<style>
	.levels-backdrop {
		position: fixed;
		inset: 0;
		background: transparent;
	}
	.levels-modal {
		position: fixed;
		top: 36px;
		right: 12px;
		width: 280px;
		padding: 10px 12px 12px;
		background: var(--rb-panel, #1c1c1f);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 6px;
		box-shadow: 0 8px 24px rgb(0 0 0 / 45%);
		font-family: var(--rb-font);
		font-size: 12px;
	}
	header {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}
	h2 {
		margin: 0;
		font-size: 13px;
		font-weight: 600;
	}
	.hint {
		margin: 6px 0 8px;
		color: var(--rb-text-dim);
		font-size: 11px;
		line-height: 1.35;
	}
	.rows {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.row {
		display: grid;
		grid-template-columns: 24px 1fr 32px 32px;
		align-items: center;
		gap: 6px;
		min-height: 28px;
	}
	.row.head {
		min-height: 0;
		color: var(--rb-text-dim);
		font-size: 11px;
	}
	.ch {
		font-variant-numeric: tabular-nums;
	}
	.close,
	.cal-btn {
		min-height: 28px;
		min-width: 28px;
		background: transparent;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: 11px;
		cursor: pointer;
	}
	.cal-btn.active {
		color: var(--rb-accent);
		border-color: var(--rb-accent);
	}
</style>
