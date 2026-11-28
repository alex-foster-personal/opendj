<script lang="ts">
	/**
	 * OJ-SKILLS sheet: the editor floating over the right of the main window, 80 percent tall by
	 * default, resized from any side or corner and moved by its header, its size and place
	 * remembered. Fixed and on top, so it covers and never pushes or resizes anything; no scrim,
	 * so the decks stay visible.
	 */
	import { onMount } from 'svelte';
	import SkillsEditor from './SkillsEditor.svelte';
	import { closeSkillsSheet, openSkills, skillsSheet } from './skills-sheet.svelte';
	import {
		DRAG_EDGES,
		clampRect,
		defaultSheetRect,
		dragRect,
		loadRect,
		saveRect,
		type DragEdge,
		type EditorRect
	} from './editor-rect';

	const viewport = () => ({ width: window.innerWidth, height: window.innerHeight });
	let rect = $state<EditorRect>(
		clampRect(loadRect('sheet') ?? defaultSheetRect(viewport()), viewport())
	);

	function startDrag(edge: DragEdge, event: PointerEvent): void {
		if (event.button !== 0) return;
		event.preventDefault();
		const start = { ...rect };
		const x0 = event.clientX;
		const y0 = event.clientY;
		const target = event.currentTarget as HTMLElement;
		target.setPointerCapture(event.pointerId);
		const move = (e: PointerEvent): void => {
			rect = dragRect(start, edge, e.clientX - x0, e.clientY - y0, viewport());
		};
		const end = (): void => {
			target.removeEventListener('pointermove', move);
			target.removeEventListener('pointerup', end);
			target.removeEventListener('pointercancel', end);
			saveRect('sheet', rect);
		};
		target.addEventListener('pointermove', move);
		target.addEventListener('pointerup', end);
		target.addEventListener('pointercancel', end);
	}

	onMount(() => {
		const refit = (): void => {
			rect = clampRect(rect, viewport());
		};
		window.addEventListener('resize', refit);
		return () => window.removeEventListener('resize', refit);
	});
</script>

<div
	class="sheet"
	data-testid="skills-sheet"
	style:left="{rect.x}px"
	style:top="{rect.y}px"
	style:width="{rect.width}px"
	style:height="{rect.height}px"
>
	<SkillsEditor
		initial={skillsSheet.name}
		surface="sheet"
		onclose={closeSkillsSheet}
		ongrab={(e) => startDrag('move', e)}
		onpopout={(name) => {
			closeSkillsSheet();
			void openSkills(name, 'window');
		}}
	/>
	{#each DRAG_EDGES as edge (edge)}
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div
			class="edge {edge}"
			data-testid="skills-sheet-edge-{edge}"
			onpointerdown={(e) => startDrag(edge, e)}
		></div>
	{/each}
</div>

<style>
	.sheet {
		position: fixed;
		/* Over OJ's dock (340 to 346): it was opened from OJ, so it comes to the front. */
		z-index: 350;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 6px;
		overflow: hidden;
		box-shadow: -8px 8px 32px rgba(0, 0, 0, 0.55);
		contain: layout paint;
	}
	.edge {
		position: absolute;
		z-index: 6;
	}
	.n,
	.s {
		left: 8px;
		right: 8px;
		height: 6px;
		cursor: ns-resize;
	}
	.n {
		top: 0;
	}
	.s {
		bottom: 0;
	}
	.e,
	.w {
		top: 8px;
		bottom: 8px;
		width: 6px;
		cursor: ew-resize;
	}
	.e {
		right: 0;
	}
	/* The west edge sits under the 12 px rail reveal strip; both answer, which is fine:
	 * a press resizes, a hover shows the list. */
	.w {
		left: 0;
	}
	.ne,
	.nw,
	.se,
	.sw {
		width: 12px;
		height: 12px;
	}
	.ne {
		top: 0;
		right: 0;
		cursor: nesw-resize;
	}
	.sw {
		bottom: 0;
		left: 0;
		cursor: nesw-resize;
	}
	.nw {
		top: 0;
		left: 0;
		cursor: nwse-resize;
	}
	.se {
		bottom: 0;
		right: 0;
		cursor: nwse-resize;
	}
</style>
