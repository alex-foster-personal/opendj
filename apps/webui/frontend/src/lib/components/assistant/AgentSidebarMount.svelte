<script lang="ts">
	/**
	 * The assistant's door on every route, /performance and / included: a
	 * right-edge tab and Cmd+I (Ctrl+I off Mac). The sidebar is a lazy chunk
	 * (the `ai-sidebar` bundle budget) fetched on the first open, then kept
	 * mounted and only hidden, so closing it does not lose the conversation.
	 * It overlays the page with fixed positioning and never takes layout room,
	 * so /performance does not reflow when it opens.
	 *
	 * AISIDE-7892j: behind `assistant.sidebar`, default ON since WEBUI-16290. While it is off there
	 * is no tab and Cmd+I passes through untouched.
	 *
	 * OJ-9477: open state is shared (oj-sidebar.svelte.ts) so the top bar's OJ
	 * button and the `oj_toggle` performance command reach the same panel. It
	 * slides in only when ojMotionPolicy allows it: never while a deck plays on
	 * /performance, never under prefers-reduced-motion.
	 */
	import SkillsSheetHost from '$lib/oj-skills/SkillsSheetHost.svelte';
	import { onMount, untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { installOjNavigate } from '$lib/assistant/oj-jump-deps';
	import OjGlass from './OjGlass.svelte';
	import OjFloatingIcon from './OjFloatingIcon.svelte';
	import { ojMotionPolicy } from './oj-motion-policy';
	import { OJ_SLIDE_SPEED, kickOjSlosh } from './oj-slosh';
	import { ojDrag, ojHeaderGrab } from '$lib/assistant/oj-drag';
	import {
		OJ_ICON_SIZE,
		clampIntoViewport,
		defaultIconPlace,
		defaultPopoverRect,
		fitSize,
		snapToEdges,
		type OjPoint,
		type OjRect,
		type OjViewport
	} from '$lib/assistant/oj-place';
	import { measureOjObstacles, OJ_TOPBAR_SELECTOR } from '$lib/assistant/oj-obstacles';
	import { prefersReducedMotion } from '$lib/motion/reduced-motion';
	import { anyDeckPlaying } from '$lib/rb/playing-gate';
	import {
		loadOjPlaces,
		OJ_PANEL_MAX_PX,
		OJ_PANEL_MIN_PX,
		clampOjPanelWidth,
		ojSidebar,
		setOjPanel,
		setOjPlace,
		setOjView,
		toggleOjSidebar
	} from '$lib/assistant/oj-sidebar.svelte';
	import {
		OJ_KEEPS_PANEL_SELECTOR,
		ojClickAwayView,
		ojSidebarAnimates
	} from '$lib/assistant/oj-sidebar-toggle';
	import { assistantSidebarEnabled } from '$lib/assistant/sidebar-flag';
	import { pushToast, TOAST_DEFAULT_MS } from '$lib/stores.svelte';
	import { assistantChordApplies } from '$lib/assistant/sidebar-toggle';
	import {
		ASSISTANT_CHORD_ARIA,
		ASSISTANT_CHORD_LABEL
	} from '$lib/components/rb/hotkeys/hotkeys-registry';

	type SidebarModule = typeof import('./AgentSidebar.svelte');

	/** Other right-edge fixed chrome (the feedback dock) offsets itself by this. */
	const DOCK_WIDTH_VAR = '--assistant-dock-width';

	let { isEnabled = assistantSidebarEnabled }: { isEnabled?: () => boolean } = $props();
	const enabled = $derived(isEnabled());
	const open = $derived(ojSidebar.open);
	const floating = $derived(ojSidebar.view === 'popover');
	let sidebar = $state.raw<Promise<SidebarModule> | null>(null);
	let dockWidth = $state(0);

	$effect(() => {
		const root = document.documentElement.style;
		root.setProperty(DOCK_WIDTH_VAR, `${floating || !open ? 0 : dockWidth}px`);
		return () => root.removeProperty(DOCK_WIDTH_VAR);
	});

	//----- OJ3: panel width and dock, only ever on the DJ's own action (or an agent's oj_panel)

	const DOCKED_WIDTH_VAR = '--assistant-docked-width';
	const RESIZE_STEP_PX = 24;
	const panelWidth = $derived(ojSidebar.panel.width);
	const docked = $derived(ojSidebar.panel.docked);
	/** The width while the DJ drags the edge, before it is kept. */
	let resizing = $state<number | null>(null);
	const shownWidth = $derived(floating ? null : (resizing ?? panelWidth));

	$effect(() => {
		const root = document.documentElement.style;
		root.setProperty(DOCKED_WIDTH_VAR, `${docked && open && !floating ? dockWidth : 0}px`);
		return () => root.removeProperty(DOCKED_WIDTH_VAR);
	});

	function startResize(event: PointerEvent): void {
		if (event.button !== 0) return;
		event.preventDefault();
		const handle = event.currentTarget as HTMLElement;
		handle.setPointerCapture(event.pointerId);
		const move = (next: PointerEvent) =>
			(resizing = clampOjPanelWidth(innerWidth - next.clientX, innerWidth));
		const end = () => {
			handle.removeEventListener('pointermove', move);
			handle.removeEventListener('pointerup', end);
			handle.removeEventListener('pointercancel', end);
			if (resizing !== null) setOjPanel({ width: resizing });
			resizing = null;
		};
		handle.addEventListener('pointermove', move);
		handle.addEventListener('pointerup', end);
		handle.addEventListener('pointercancel', end);
	}

	/** Left widens, Right narrows, Home and End go to the bounds; Enter on the dock button docks. */
	function resizeKey(event: KeyboardEvent): void {
		const now = panelWidth ?? dockWidth;
		const next =
			event.key === 'ArrowLeft'
				? now + RESIZE_STEP_PX
				: event.key === 'ArrowRight'
					? now - RESIZE_STEP_PX
					: event.key === 'Home'
						? OJ_PANEL_MIN_PX
						: event.key === 'End'
							? OJ_PANEL_MAX_PX
							: null;
		if (next === null) return;
		event.preventDefault();
		setOjPanel({ width: clampOjPanelWidth(next, innerWidth) });
	}

	function toggle(): void {
		toggleOjSidebar();
	}

	//----- views and places (OJ-MON16)

	const view = $derived(ojSidebar.view);
	let innerWidth = $state(0);
	let innerHeight = $state(0);
	let topInset = $state(0);
	const viewport = $derived<OjViewport>({ w: innerWidth, h: innerHeight, top: topInset });
	/** Default places for this session, measured clear of the transports, crossfader and master meter. */
	let defaultIcon = $state.raw<OjPoint | null>(null);
	let defaultPopover = $state.raw<OjRect | null>(null);
	/** Live place while the DJ drags; null otherwise. */
	let dragIcon = $state.raw<OjPoint | null>(null);
	let dragPopover = $state.raw<OjPoint | null>(null);

	onMount(() => loadOjPlaces());
	// OJ3: OJ's take-me-there jumps navigate through this door, which is mounted on every route.
	onMount(() => installOjNavigate((href) => goto(href)));

	function measure(): void {
		topInset = document.querySelector(OJ_TOPBAR_SELECTOR)?.getBoundingClientRect().bottom ?? 0;
	}

	/** Default places are measured when first needed, from the page as it is then. */
	function ensureDefaults(): void {
		if (defaultIcon !== null && defaultPopover !== null) return;
		measure();
		const obstacles = measureOjObstacles(document, viewport);
		defaultIcon ??= defaultIconPlace(obstacles, viewport);
		defaultPopover ??= defaultPopoverRect(obstacles, viewport, ojSidebar.icon ?? defaultIcon);
	}

	$effect(() => {
		if (view === 'icon' || view === 'popover') untrack(ensureDefaults);
	});

	const iconRect = $derived.by<OjRect | null>(() => {
		if (view !== 'icon' || defaultIcon === null || innerWidth === 0) return null;
		const at = dragIcon ?? clampIntoViewport(ojSidebar.icon ?? defaultIcon, OJ_ICON_SIZE, viewport);
		return { ...at, ...OJ_ICON_SIZE };
	});

	const popoverRect = $derived.by<OjRect | null>(() => {
		if (view !== 'popover' || defaultPopover === null || innerWidth === 0) return null;
		const size = fitSize({ w: defaultPopover.w, h: defaultPopover.h }, viewport);
		const at =
			dragPopover ?? clampIntoViewport(ojSidebar.popover ?? defaultPopover, size, viewport);
		return { ...at, ...size };
	});

	// Agents read where OJ is drawn (oj.icon / oj.popover in the page query and the UI mirror).
	$effect(() => {
		ojSidebar.drawn = { icon: iconRect, popover: popoverRect };
	});

	//----- slosh (OJ-16183): the juice answers OJ's moves

	/** Last horizontal step of the drag in progress, so a drop sloshes against the final travel. */
	let lastDragDx = 0;
	/** OJ-16466: how fast that step moved (px per ms), so a flung drop sloshes harder. */
	let lastDragSpeed = 0;
	let lastDragAt = 0;

	function dragStep(from: OjPoint | null, to: OjPoint, target: 'icon' | 'panel'): void {
		const now = performance.now();
		if (from === null) {
			lastDragDx = 0;
			lastDragAt = now;
			return;
		}
		const dx = to.x - from.x;
		if (dx === 0) return;
		lastDragSpeed = Math.abs(dx) / Math.max(1, now - lastDragAt);
		lastDragAt = now;
		// The first move of a drag tips the juice; later moves only steer the drop's direction.
		if (lastDragDx === 0) kickOjSlosh(target, dx, lastDragSpeed);
		lastDragDx = dx;
	}

	function dropKick(target: 'icon' | 'panel'): void {
		kickOjSlosh(target, lastDragDx, lastDragSpeed);
		lastDragDx = 0;
		lastDragSpeed = 0;
	}

	// Opening the panel or popover slides OJ in from the right (travel left); closing drops him
	// back to his icon (travel right). Each glass skips the slosh mid reply or under Reduce Motion.
	let lastView: typeof view | null = null;
	$effect(() => {
		const now = view;
		const before = lastView;
		lastView = now;
		if (before === null || before === now) return;
		if (now === 'panel' || now === 'popover') kickOjSlosh('panel', -1, OJ_SLIDE_SPEED);
		else if (now === 'icon') kickOjSlosh('icon', 1, OJ_SLIDE_SPEED);
	});

	function dropIcon(at: OjPoint): void {
		dragIcon = null;
		dropKick('icon');
		setOjPlace('icon', snapToEdges(at, OJ_ICON_SIZE, viewport));
	}

	function dropPopover(at: OjPoint): void {
		dragPopover = null;
		dropKick('panel');
		if (popoverRect) setOjPlace('popover', snapToEdges(at, popoverRect, viewport));
	}

	const iconMotion = $derived(
		ojMotionPolicy({
			reducedMotion: prefersReducedMotion(),
			anyDeckPlaying: anyDeckPlaying(),
			performanceVisible: onPerformanceRoute(),
			streaming: ojSidebar.activity.busy
		})
	);

	// Any opener (tab, chord, top bar button, oj_toggle) fetches the chunk on first open.
	$effect(() => {
		if (open && sidebar === null) load();
	});

	function onPerformanceRoute(): boolean {
		return (
			typeof location !== 'undefined' &&
			typeof location.pathname === 'string' &&
			location.pathname.startsWith('/performance')
		);
	}

	/** Read once per open, so the decision is the one in force when the panel appears. */
	const animates = $derived(
		open &&
			!floating &&
			untrack(() =>
				ojSidebarAnimates({
					anyDeckPlaying: anyDeckPlaying(),
					performanceVisible: onPerformanceRoute(),
					reducedMotion: prefersReducedMotion()
				})
			)
	);

	function load(): void {
		const attempt = import('./AgentSidebar.svelte');
		sidebar = attempt;
		attempt.catch((error: unknown) => {
			if (sidebar === attempt) sidebar = null;
			setOjView('closed');
			const message = error instanceof Error ? error.message : String(error);
			pushToast(
				`Assistant failed to load: ${message}. Reload the page to retry.`,
				'error',
				TOAST_DEFAULT_MS,
				error
			);
		});
	}

	//----- OJ-16466: clicking away from the side panel shrinks it to the popover

	let dockEl = $state<HTMLElement | null>(null);

	function onPointerDownAway(event: PointerEvent): void {
		const target = event.target instanceof Element ? event.target : null;
		const inside =
			target !== null &&
			(dockEl?.contains(target) === true || target.closest(OJ_KEEPS_PANEL_SELECTOR) !== null);
		const next = ojClickAwayView(view, docked, inside);
		if (next !== null) setOjView(next);
	}

	function onKey(event: KeyboardEvent): void {
		if (!assistantChordApplies(enabled, event)) return;
		event.preventDefault();
		toggle();
	}
</script>

<SkillsSheetHost />

<svelte:window onkeydown={onKey} bind:innerWidth bind:innerHeight onresize={measure} />
<svelte:document onpointerdowncapture={onPointerDownAway} />

{#if enabled && view === 'closed'}
	<button
		type="button"
		class="assistant-tab"
		title="Open the assistant ({ASSISTANT_CHORD_LABEL})"
		aria-label="Open OJ"
		aria-keyshortcuts={ASSISTANT_CHORD_ARIA}
		onclick={toggle}
	>
		<span class="assistant-tab-glass" aria-hidden="true"
			><OjGlass size={38} policy={iconMotion} /></span
		>
	</button>
{/if}
{#if enabled && iconRect}
	<OjFloatingIcon
		rect={iconRect}
		busy={ojSidebar.activity.busy}
		held={ojSidebar.activity.held}
		unread={ojSidebar.activity.unread}
		motion={iconMotion}
		onopen={() => setOjView('popover')}
		onmove={(at) => {
			dragStep(dragIcon ?? iconRect, at, 'icon');
			dragIcon = at;
		}}
		ondrop={dropIcon}
	/>
{/if}
{#if sidebar}
	<div
		class="assistant-dock"
		class:popover={floating}
		class:sized={shownWidth !== null}
		data-oj-docked={docked && !floating}
		class:oj-animate={animates}
		data-oj-sidebar-motion={animates ? 'animated' : 'still'}
		data-oj-view={view}
		data-testid="oj-chat"
		bind:this={dockEl}
		hidden={!open || (floating && popoverRect === null)}
		bind:clientWidth={dockWidth}
		style:width={floating && popoverRect
			? `${popoverRect.w}px`
			: shownWidth !== null
				? `${shownWidth}px`
				: null}
		style:height={floating && popoverRect ? `${popoverRect.h}px` : null}
		style:transform={floating && popoverRect
			? `translate3d(${(dragPopover ?? popoverRect).x}px, ${(dragPopover ?? popoverRect).y}px, 0)`
			: null}
		use:ojDrag={{
			origin: () => (popoverRect ? { x: popoverRect.x, y: popoverRect.y } : { x: 0, y: 0 }),
			onmove: (at) => {
				if (!floating) return;
				dragStep(dragPopover ?? popoverRect, at, 'panel');
				dragPopover = at;
			},
			ondrop: (at) => {
				if (floating) dropPopover(at);
			},
			accepts: (target) => floating && ojHeaderGrab(target)
		}}
	>
		{#if !floating}
			<div
				class="oj-resize"
				role="separator"
				aria-orientation="vertical"
				aria-label="Resize OJ"
				aria-valuemin={OJ_PANEL_MIN_PX}
				aria-valuemax={OJ_PANEL_MAX_PX}
				aria-valuenow={shownWidth ?? dockWidth}
				tabindex="0"
				data-testid="oj-resize"
				onpointerdown={startResize}
				onkeydown={resizeKey}
			></div>
		{/if}
		{#await sidebar then { default: AgentSidebar }}
			<AgentSidebar
				{open}
				layout={floating ? 'popover' : 'panel'}
				onclose={() => setOjView('icon')}
				onexpand={() => setOjView(floating ? 'panel' : 'popover')}
				{docked}
				ondock={() => setOjPanel({ docked: !docked })}
			/>
		{:catch}
			<!-- Already reported as an error toast by load(). -->
		{/await}
	</div>
{/if}

<style>
	.assistant-tab {
		position: fixed;
		right: 0;
		top: 45%;
		z-index: 340;
		display: grid;
		place-items: center;
		width: 2.3rem;
		height: 2.8rem;
		padding: 0;
		border: 1px solid var(--border);
		border-right: none;
		border-radius: 6px 0 0 6px;
		background: var(--surface-raised);
		color: var(--muted);
		opacity: 0.75;
		cursor: pointer;
	}
	.assistant-tab:hover,
	.assistant-tab:focus-visible {
		opacity: 1;
		color: var(--fg);
	}
	.assistant-tab-glass {
		display: contents;
	}
	.assistant-dock {
		position: fixed;
		top: 0;
		right: 0;
		bottom: 0;
		z-index: 340;
		box-shadow: -8px 0 24px rgba(0, 0, 0, 0.35);
	}
	/* OJ3: the left edge drags the panel's width; a sized panel fills it. */
	.oj-resize {
		position: absolute;
		top: 0;
		bottom: 0;
		left: -3px;
		width: 7px;
		cursor: ew-resize;
		z-index: 1;
		touch-action: none;
	}
	.oj-resize:hover,
	.oj-resize:focus-visible {
		background: color-mix(in srgb, currentColor 18%, transparent);
	}
	.oj-resize:focus-visible {
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
	}
	.assistant-dock.sized :global(.agent-sidebar) {
		width: 100%;
	}
	.assistant-dock.popover {
		top: 0;
		left: 0;
		right: auto;
		bottom: auto;
		z-index: 346;
		border-radius: 12px;
		overflow: hidden;
		box-shadow: 0 14px 40px rgba(0, 0, 0, 0.5);
	}
	.assistant-dock.popover :global(.agent-sidebar > header) {
		cursor: grab;
		touch-action: none;
	}
	.assistant-dock.oj-animate {
		animation: oj-slide-in 180ms ease-out;
	}
	@keyframes oj-slide-in {
		from {
			transform: translateX(100%);
		}
		to {
			transform: translateX(0);
		}
	}
	.assistant-dock[hidden] {
		display: none;
	}

	@media (prefers-reduced-motion: reduce) {
		.assistant-dock.popover {
			top: 0;
			left: 0;
			right: auto;
			bottom: auto;
			z-index: 346;
			border-radius: 12px;
			overflow: hidden;
			box-shadow: 0 14px 40px rgba(0, 0, 0, 0.5);
		}
		.assistant-dock.popover :global(.agent-sidebar > header) {
			cursor: grab;
			touch-action: none;
		}
		.assistant-dock.oj-animate {
			animation: none;
		}
	}
	:global(html[data-reduce-motion]) .assistant-dock.oj-animate {
		animation: none;
	}
</style>
