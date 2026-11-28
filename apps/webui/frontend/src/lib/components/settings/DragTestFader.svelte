<script lang="ts">
	/**
	 * R6 test fader: the channel fader's drag path (shared R5 gain and falloff,
	 * group select, the dragged control leads, Opt flip) with none of its deck
	 * wiring. Wired to nothing: no audio, no commands, just local state. An
	 * ungrouped press jumps the thumb to the pointer through the live fader's
	 * own geometry (fader-press-geometry.ts), then travel is relative.
	 */
	import {
		beginSelectionDrag,
		isKnobSelected,
		registerKnob,
		setKnobHovered,
		shiftClickKnob,
		stepSelectionDrag,
		unregisterKnob,
		type SelectionDragStart
	} from '$lib/rb/knob-control.svelte';
	import {
		createDragTracker,
		trackDragMove,
		type DragTracker
	} from '$lib/rb/drag-sensitivity.svelte';
	import { FADER_THUMB_H, faderTravelPx, faderValueFromPress } from '$lib/rb/fader-press-geometry';

	interface Props {
		controlId: string;
		label: string;
		value: number;
		onchange: (value: number) => void;
	}

	let { controlId, label, value, onchange }: Props = $props();

	/** Full control height; travel for thumb and drag is track minus thumb (VFader trackH). */
	const TRACK_H = 96 + FADER_THUMB_H;
	const TRAVEL_PX = faderTravelPx(TRACK_H, FADER_THUMB_H);
	let tracker: DragTracker | null = null;
	let group: SelectionDragStart | null = null;
	let virtual = 0;
	const selected = $derived(isKnobSelected(controlId));

	$effect(() => {
		const id = controlId;
		registerKnob({ id, getValue: () => value, setValue: (next) => onchange(next) });
		return () => unregisterKnob(id);
	});

	function handlePointerDown(e: PointerEvent): void {
		if (e.button !== 0) return;
		if (e.shiftKey) {
			e.preventDefault();
			shiftClickKnob(controlId);
			return;
		}
		tracker = createDragTracker(e.clientX, e.clientY);
		group = beginSelectionDrag(controlId);
		const el = e.currentTarget as HTMLElement;
		el.setPointerCapture(e.pointerId);
		if (group !== null) {
			virtual = value;
			return;
		}
		virtual = faderValueFromPress(el.getBoundingClientRect(), e.clientY, FADER_THUMB_H);
		onchange(virtual);
	}

	function handlePointerMove(e: PointerEvent): void {
		if (tracker === null) return;
		const delta = trackDragMove(tracker, e.clientX, e.clientY).dy / TRAVEL_PX;
		if (group !== null) {
			stepSelectionDrag(group, delta, e.altKey);
			return;
		}
		virtual += delta;
		onchange(Math.min(1, Math.max(0, virtual)));
	}

	function handlePointerUp(e: PointerEvent): void {
		if (tracker === null) return;
		tracker = null;
		group = null;
		(e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
	}
</script>

<div
	class="dtf"
	class:selected
	role="slider"
	tabindex="-1"
	aria-label={label}
	aria-valuemin={0}
	aria-valuemax={1}
	aria-valuenow={value}
	data-knob-id={controlId}
	data-testid={`drag-test-${controlId}`}
	style={`height: ${TRACK_H}px;`}
	onpointerdown={handlePointerDown}
	onpointermove={handlePointerMove}
	onpointerup={handlePointerUp}
	onpointercancel={handlePointerUp}
	onpointerenter={() => setKnobHovered(controlId)}
	onpointerleave={() => setKnobHovered(null)}
>
	<div class="dtf-track"></div>
	<div class="dtf-thumb" style={`top: ${(1 - value) * TRAVEL_PX}px;`}></div>
</div>

<style>
	.dtf {
		position: relative;
		width: 18px;
		touch-action: none;
		cursor: ns-resize;
	}
	.dtf-track {
		position: absolute;
		left: 8px;
		top: 6px;
		bottom: 6px;
		width: 2px;
		background: var(--rb-border, #333);
	}
	.dtf-thumb {
		position: absolute;
		left: 1px;
		width: 16px;
		height: 12px;
		border-radius: 2px;
		background: var(--rb-text-dim, #9aa4b2);
	}
	.dtf.selected .dtf-thumb {
		box-shadow: 0 0 0 1px var(--rb-accent, #4aa3ff);
	}
</style>
