<script lang="ts">
	// Hover/focus teaching chrome for performance controls. This popover is the
	// one visual tooltip. `data-custom-tip` tells the document hover layer
	// (single-hover-tooltip.ts) to park any live `title` on the control so
	// WKWebView does not add its native tooltip beside this popover. The
	// parked string is restored on pointer leave. UI-only. Copy must match
	// audio-engine.
	import { onDestroy, onMount, tick } from 'svelte';
	import type { Snippet } from 'svelte';
	import {
		explainerModalRect,
		placeFloating,
		placeOutsideModal,
		type Size
	} from '$lib/ui/clamp-to-viewport';
	import {
		explainerPopInteractive,
		explainerShowsAction,
		resolveExplainerDismiss,
		type ExplainerDismiss
	} from '$lib/rb/explainer-dismiss';
	import { OVERLAY_Z_INDEX } from '$lib/overlays/overlay-stack';
	import type { TooltipTiming } from '$lib/ui/tooltip-timing';
	import ControlExplainerDemo, { type ExplainerDemo } from './ControlExplainerDemo.svelte';

	const INTERACTIVE_HIDE_DELAY_MS = 150;

	export type { ExplainerDemo };

	let {
		title,
		bullets = [],
		warning = null,
		action = null,
		demo = null,
		placement = 'auto',
		tooltip,
		pinOnClick = false,
		compact = false,
		disabled = false,
		programmaticOpen = false,
		onProgrammaticClose = undefined,
		dismiss = undefined,
		children
	}: {
		/** Native tooltip text mirrored for screen readers / slow hover. */
		title: string;
		/** Short factual bullets shown in the rich popover. */
		bullets?: readonly string[];
		/** Red, factual warning shown above an optional interactive action. */
		warning?: string | null;
		/** Optional action that must drive an existing typed UI dispatcher. */
		action?: Snippet | null;
		/** Optional mini SVG animation that teaches the control. */
		demo?: ExplainerDemo | null;
		/** Prefer above; `auto` flips below when near the top of the viewport.
		 * `right` sits beside the trigger (flipping left when it would overflow),
		 * for stacked menus where above/below would cover sibling controls. */
		placement?: 'auto' | 'above' | 'below' | 'right';
		/** Required show debounce and the reason for it (issue #927). */
		tooltip: TooltipTiming;
		/** Click pins the popover open until Escape or an outside click. Native
		 * selects in the action slot need this; hover-only would close them. */
		pinOnClick?: boolean;
		/** Small one-line help, used by the I/O entry before the settings panel opens. */
		compact?: boolean;
		/** Suppress hover help while the control's separate persistent panel is open. */
		disabled?: boolean;
		/** Parent-driven pin (e.g. bottom-tray I/O entry). Opens and pins until dismissed. */
		programmaticOpen?: boolean;
		onProgrammaticClose?: (() => void) | undefined;
		/**
		 * `instant`: informational, click-through, closes the moment the pointer
		 * leaves the trigger so it never blocks the control underneath; an action
		 * slot shows only once click-pinned. `stay`: interactive, stays open while
		 * the pointer is over the popover. Omitted: `stay` with an action, else
		 * `instant` (see $lib/rb/explainer-dismiss).
		 */
		dismiss?: ExplainerDismiss;
		children: Snippet;
	} = $props();

	let wrapEl: HTMLSpanElement | undefined = $state();
	let popEl: HTMLDivElement | undefined = $state();
	let open = $state(false);
	let pinned = $state(false);
	let popStyle = $state('');
	let hideTimer: ReturnType<typeof setTimeout> | undefined;
	let showTimer: ReturnType<typeof setTimeout> | undefined;

	const hasRich: boolean = $derived(
		!disabled && (bullets.length > 0 || warning !== null || action !== null || demo !== null)
	);
	$effect(() => {
		if (disabled) _close();
	});
	const dismissMode: ExplainerDismiss = $derived(resolveExplainerDismiss(dismiss, action !== null));
	const showAction: boolean = $derived(explainerShowsAction(dismissMode, action !== null, pinned));
	const popInteractive: boolean = $derived(explainerPopInteractive(dismissMode, pinned));

	function _estimateSize(): Size {
		// Tall action menus (the I/O device pickers) must not be estimated as
		// a 120px tooltip: clamp then paints them over the trigger and the
		// CUEOUT-06 SHOW AUDIO I/O click hits the overlay.
		return showAction ? { width: 280, height: 320 } : { width: 240, height: 120 };
	}

	function _place(measured: Size | null = null): void {
		if (!wrapEl) return;
		const r = wrapEl.getBoundingClientRect();
		const size = measured ?? _estimateSize();
		const viewport = { width: window.innerWidth, height: window.innerHeight };
		// UX-FLOAT-15676: a control inside a modal gets its explainer beside the modal, never over it.
		const modal = explainerModalRect(wrapEl);
		if (modal !== null) {
			const outside = placeOutsideModal({
				trigger: { left: r.left, top: r.top, width: r.width, height: r.height },
				modal,
				size,
				viewport
			});
			popStyle = `left:${Math.round(outside.x)}px;top:${Math.round(outside.y)}px;z-index:${OVERLAY_Z_INDEX.tooltip}`;
			return;
		}
		const box =
			placement === 'right'
				? placeFloating({
						trigger: { left: r.left, top: r.top, width: r.width, height: r.height },
						size,
						viewport,
						preferred: 'right',
						gap: 8
					})
				: placeFloating({
						trigger: {
							left: r.left + r.width / 2 - size.width / 2,
							top: r.top,
							width: size.width,
							height: r.height
						},
						size,
						viewport,
						preferred:
							placement === 'above' || (placement === 'auto' && r.top > 170) ? 'above' : 'below',
						gap: 6
					});
		popStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px;z-index:${OVERLAY_Z_INDEX.tooltip}`;
	}

	/**
	 * Escape TopBar stacking contexts that trap fixed z-index. Deliberately a DOM
	 * portal rather than the Popover API: the shipped macOS 11 WKWebView predates
	 * HTMLElement.showPopover().
	 */
	function _portalToBody(node: HTMLElement): { destroy: () => void } {
		document.body.appendChild(node);
		return {
			destroy: () => node.remove()
		};
	}

	function _placeFromPop(): void {
		if (popEl == null) return;
		const width = popEl.offsetWidth;
		const height = popEl.offsetHeight;
		if (width <= 0 || height <= 0) return;
		_place({ width, height });
	}

	async function _openNow(): Promise<void> {
		showTimer = undefined;
		_place();
		open = true;
		await tick();
		_placeFromPop();
	}

	function _show(): void {
		if (hideTimer !== undefined) clearTimeout(hideTimer);
		hideTimer = undefined;
		if (showTimer !== undefined) clearTimeout(showTimer);
		showTimer = undefined;
		if (!hasRich) return;
		if (tooltip.delay > 0) {
			showTimer = setTimeout(_openNow, tooltip.delay);
		} else {
			_openNow();
		}
	}

	function _close(): void {
		if (hideTimer !== undefined) clearTimeout(hideTimer);
		hideTimer = undefined;
		if (showTimer !== undefined) clearTimeout(showTimer);
		showTimer = undefined;
		const wasProgrammatic = pinned && programmaticOpen;
		pinned = false;
		open = false;
		if (wasProgrammatic) onProgrammaticClose?.();
	}

	function _hide(event: FocusEvent | PointerEvent): void {
		if (pinned) return;
		const next = event.relatedTarget;
		if (next instanceof Node && wrapEl?.contains(next)) return;
		if (next instanceof Element && next.closest?.('[data-explainer-pop]')) return;
		if (event instanceof PointerEvent && dismissMode === 'stay') {
			if (hideTimer !== undefined) clearTimeout(hideTimer);
			hideTimer = setTimeout(_close, INTERACTIVE_HIDE_DELAY_MS);
			return;
		}
		_close();
	}

	function _pinFromClick(): void {
		if (!pinOnClick) return;
		pinned = true;
		_show();
	}

	function _pinPlacementArmed(): boolean {
		const g = window as unknown as Record<string, unknown>;
		const armed = g.__mdtPinPlacementArmed as { get?: () => boolean } | undefined;
		return armed?.get?.() === true;
	}

	function _onDocumentPointerDown(event: PointerEvent): void {
		if (!pinned) return;
		if (_pinPlacementArmed()) return;
		const target = event.target;
		// The press that ARMS pin placement lands before the armed flag is set,
		// so pin-arm chrome must not close a pinned menu the pin is meant for.
		if (target instanceof Element && target.closest('.fb-place-skip') !== null) return;
		if (target instanceof Node && wrapEl?.contains(target)) return;
		if (target instanceof Node && popEl?.contains(target)) return;
		// Native <select> menus paint outside the DOM. Skip only that case:
		// a select inside this explainer is focused AND the hit is the page root.
		const active = document.activeElement;
		if (
			active instanceof HTMLSelectElement &&
			wrapEl?.contains(active) &&
			target instanceof Element &&
			(target === document.documentElement || target === document.body)
		) {
			return;
		}
		_close();
	}

	function _onKeydown(event: KeyboardEvent): void {
		if (event.key !== 'Escape') return;
		event.preventDefault();
		wrapEl?.querySelector<HTMLElement>('button, [tabindex]')?.focus();
		_close();
	}

	onMount(() => {
		document.addEventListener('pointerdown', _onDocumentPointerDown, true);
		return () => document.removeEventListener('pointerdown', _onDocumentPointerDown, true);
	});
	onDestroy(_close);

	$effect(() => {
		// The parent unpinned it (openMidiDrawer -> closeIoView): close here too.
		// Writes only, not _close(): no second onProgrammaticClose, and no read
		// that would rerun this on a hover or click pin and close that as well.
		if (!programmaticOpen) {
			pinned = open = false;
			return;
		}
		pinned = true;
		void _openNow();
	});

	$effect(() => {
		if (!open || popEl == null) return;
		_placeFromPop();
		const ro = new ResizeObserver(() => _placeFromPop());
		ro.observe(popEl);
		const onViewport = (): void => _placeFromPop();
		window.addEventListener('resize', onViewport);
		window.addEventListener('scroll', onViewport, true);
		return () => {
			ro.disconnect();
			window.removeEventListener('resize', onViewport);
			window.removeEventListener('scroll', onViewport, true);
		};
	});
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<span
	class="explainer"
	data-custom-tip={hasRich ? '' : undefined}
	bind:this={wrapEl}
	onpointerenter={_show}
	onpointerleave={_hide}
	onfocusin={_show}
	onfocusout={_hide}
	onpointerdown={_pinFromClick}
	onkeydown={_onKeydown}
>
	{@render children()}
	{#if open && hasRich}
		<div
			class="pop"
			class:has-action={showAction}
			class:click-through={!popInteractive}
			class:compact
			data-dismiss={dismissMode}
			data-explainer-pop=""
			use:_portalToBody
			bind:this={popEl}
			style={popStyle}
			role={showAction ? 'dialog' : 'tooltip'}
			aria-label={title}
			onpointerenter={_show}
			onpointerleave={_hide}
		>
			<p class="head">{title}</p>
			{#if warning !== null}
				<p class="warning">{warning}</p>
			{/if}
			{#if demo !== null}
				<ControlExplainerDemo {demo} />
			{/if}
			{#if bullets.length > 0}
				<ul>
					{#each bullets as line (line)}
						<li>{line}</li>
					{/each}
				</ul>
			{/if}
			{#if showAction && action !== null}
				<div class="action">{@render action()}</div>
			{/if}
		</div>
	{/if}
</span>

<style>
	.explainer {
		position: relative;
		display: inline-flex;
		align-items: center;
		justify-content: center;
	}
	.pop {
		position: fixed;
		width: max-content;
		max-width: 240px;
		padding: 7px 9px 8px;
		background: var(--rb-well, #0a0c0f);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.55);
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: 10px;
		line-height: 1.35;
		pointer-events: auto;
		text-align: left;
	}
	/* Instant (informational) popovers never take the pointer: the hit goes to
	   the control underneath, the trigger gets pointerleave, and it closes. */
	.pop.click-through {
		pointer-events: none;
	}
	.pop.has-action {
		max-width: 280px;
	}
	.pop.compact {
		max-width: 185px;
		padding: 5px 7px;
		font-size: 9px;
	}
	.pop.compact .head {
		display: none;
	}
	.pop.compact ul {
		list-style: none;
		padding: 0;
	}
	.head {
		margin: 0 0 4px;
		font-weight: 650;
		color: var(--rb-text);
		letter-spacing: 0.02em;
	}
	.warning {
		margin: 0 0 5px;
		color: var(--rb-red);
		font-weight: 650;
	}
	.action {
		margin-top: 6px;
	}
	ul {
		margin: 0;
		padding: 0 0 0 12px;
		color: var(--rb-text-dim);
	}
	li {
		margin: 0 0 2px;
	}
</style>
