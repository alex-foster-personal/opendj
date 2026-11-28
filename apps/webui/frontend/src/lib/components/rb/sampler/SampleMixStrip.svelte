<script lang="ts">
	/**
	 * The edit page's channel strip (EDGESAMP-16448, owner Thu 19 Nov 2026: "looks like a single col
	 * mixer just like in the main UI, with level and volume lights"): HI, MID, LOW and FILTER on the
	 * main mixer's own Knob, then the level fader on the mixer's fader track and thumb with the
	 * mixer's ChannelLevelMeter beside it. Every move goes to `onmove` at once (the playing voice
	 * follows before any save); the edit page owns saving. The meter reads the slot's voice only
	 * while it sounds, through one analyser made on demand.
	 */
	import { EQ_MAX_DB, EQ_MIN_DB, eqDbFromKnob } from '$lib/player/constants';
	import {
		EQ_BANDS,
		NEUTRAL_VECTOR,
		eqKnobFromDb,
		vectorWithEq,
		vectorWithFilter,
		type EqBand
	} from '$lib/player/sampler/sample-mix';
	import { createPeakMeterReader, type LiveMix } from '$lib/player/sampler/sample-live-mix';
	import {
		filterBipolarFromKnob,
		filterKnobFromBipolar
	} from '$lib/player/sampler/sampler-capture-vector';
	import { slotMeterPeak, slotPhase } from '$lib/player/sampler/sampler-store.svelte';
	import { FADER_THUMB_H, faderTravelPx, faderValueFromPress } from '$lib/rb/fader-press-geometry';
	import ChannelLevelMeter from '../mixer/ChannelLevelMeter.svelte';
	import Knob from '../mixer/Knob.svelte';

	let { slotId, mix, onmove }: { slotId: string; mix: LiveMix; onmove: (mix: LiveMix) => void } =
		$props();

	const BAND_KNOBS: Record<EqBand, { label: string; id: string }> = {
		high: { label: 'HI', id: 'sampler-edit:high' },
		mid: { label: 'MID', id: 'sampler-edit:mid' },
		low: { label: 'LOW', id: 'sampler-edit:low' }
	};
	/** Top to bottom like a mixer channel. */
	const BANDS_TOP_DOWN: readonly EqBand[] = [...EQ_BANDS].reverse();
	const EQ_TIP = `This sample's own EQ, ${EQ_MIN_DB} to +${EQ_MAX_DB} dB like a deck EQ. The playing sample changes as you turn it. Double-click resets it to 0.`;
	const FILTER_TIP =
		'Colour filter like a deck FILTER: left is low pass, right is high pass, centre is off. The playing sample changes as you turn it.';
	const LEVEL_TIP =
		'How loud this sample plays. The playing sample changes as you move it; the lights show its level while it sounds.';

	const v = $derived(mix.vector ?? NEUTRAL_VECTOR);
	const sounding = $derived(slotPhase(slotId) !== 'free');
	const read = createPeakMeterReader(
		() => slotMeterPeak(slotId),
		() => performance.now()
	);

	const setEq = (band: EqBand, knob: number): void =>
		onmove({ ...mix, vector: vectorWithEq(mix.vector, band, eqDbFromKnob(knob)) });
	const setFilter = (knob: number): void =>
		onmove({ ...mix, vector: vectorWithFilter(mix.vector, filterBipolarFromKnob(knob)) });
	const setLevel = (unit: number): void =>
		onmove({ ...mix, level: Math.round(Math.min(1, Math.max(0, unit)) * 100) });

	//----- the level fader: the mixer's track and thumb, a press jumps, a drag follows

	let trackEl: HTMLDivElement | undefined = $state();
	let trackH = $state(120);
	const thumbTop = $derived((1 - mix.level / 100) * faderTravelPx(trackH, FADER_THUMB_H));
	$effect(() => {
		if (!trackEl) return;
		const ro = new ResizeObserver(() => trackEl && (trackH = trackEl.clientHeight));
		ro.observe(trackEl);
		return () => ro.disconnect();
	});
	function faderAt(ev: PointerEvent): void {
		if (trackEl)
			setLevel(faderValueFromPress(trackEl.getBoundingClientRect(), ev.clientY, FADER_THUMB_H));
	}
	function faderDown(ev: PointerEvent): void {
		if (ev.button !== 0) return;
		(ev.currentTarget as HTMLElement).setPointerCapture(ev.pointerId);
		faderAt(ev);
	}
	function faderKey(ev: KeyboardEvent): void {
		const step = ev.key === 'ArrowUp' ? 2 : ev.key === 'ArrowDown' ? -2 : 0;
		if (step === 0) return;
		ev.preventDefault();
		setLevel((mix.level + step) / 100);
	}
</script>

<div class="strip" data-testid="edit-sample-strip">
	{#each BANDS_TOP_DOWN as band (band)}
		<div class="cell" data-tip={EQ_TIP} data-band={band}>
			<Knob
				knobId={BAND_KNOBS[band].id}
				label={BAND_KNOBS[band].label}
				accessibleLabel="Sample {BAND_KNOBS[band].label} EQ"
				value={eqKnobFromDb(v.eq_db[band])}
				onchange={(k) => setEq(band, k)}
				size={30}
			/>
		</div>
	{/each}
	<div class="cell" data-tip={FILTER_TIP}>
		<Knob
			knobId="sampler-edit:filter"
			label="FILTER"
			accessibleLabel="Sample filter"
			value={filterKnobFromBipolar(v.filter)}
			onchange={setFilter}
			faceColor="var(--rb-color-fx-filter-face)"
			size={30}
		/>
	</div>
	<div
		class="rb-fader level"
		class:playing={sounding}
		bind:this={trackEl}
		role="slider"
		tabindex="0"
		aria-label="Sample level"
		aria-orientation="vertical"
		aria-valuemin={0}
		aria-valuemax={100}
		aria-valuenow={mix.level}
		aria-valuetext="{mix.level} percent"
		data-tip={LEVEL_TIP}
		data-testid="edit-sample-level"
		onpointerdown={faderDown}
		onpointermove={(ev) => ev.buttons === 1 && faderAt(ev)}
		onkeydown={faderKey}
	>
		<div class="rb-fader-track"></div>
		<ChannelLevelMeter deckId={null} playing={sounding} {read} channelLabel="sample" />
		<div class="rb-fader-thumb" style:top="{thumbTop}px"></div>
	</div>
	<div class="lvl">{mix.level}</div>
</div>

<style>
	.strip {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 6px;
		width: 64px;
		padding: 8px 4px;
		box-sizing: border-box;
		background: var(--es-raised);
		border: 1px solid var(--es-line);
		border-radius: 5px;
	}
	.cell {
		display: grid;
		place-items: center;
	}
	.level {
		height: 132px;
		cursor: ns-resize;
		touch-action: none;
	}
	.level:focus-visible {
		outline: 2px solid var(--es-toggle-ring);
		outline-offset: 2px;
	}
	.lvl {
		font: 11px var(--es-font-mono);
		color: var(--es-muted);
	}
</style>
