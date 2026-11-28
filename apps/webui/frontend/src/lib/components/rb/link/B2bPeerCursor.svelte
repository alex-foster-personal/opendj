<script lang="ts">
	/**
	 * B2BCURSOR-01..03: the other DJ's mouse cursor, live. Loaded lazily by TopBar only
	 * while Link is joined, so a solo set never downloads it.
	 *
	 * - Sends: this page's pointer as (anchor region, fraction) to its OWN engine,
	 *   at most every SEND_INTERVAL_MS and only when it moved; once more with
	 *   visible=false when the pointer leaves the window.
	 * - Reads: `GET /api/v1/b2b/cursor/peer` (this engine pulls the other laptop's
	 *   slot) at POLL_MS while their cursor is live, slower when it is idle.
	 * - Draws: an arrow + name tag in the Link peer purple, moved per frame by a
	 *   preallocated SVGTransform (no per-frame allocation, no layout), smoothed by
	 *   the perfect-cursors port; fades 5 s after their last move, never takes the
	 *   pointer, sits under every modal (z-index) and hides while it would land on an
	 *   open one (an aria-modal box under its target point; some docked panels carry
	 *   aria-modal too, so "any modal exists" would hide it all set).
	 * Pure decisions: `$lib/rb/link/b2b-cursor.ts`. Agent parity: `opendj b2b_cursor`.
	 */
	import { onDestroy, onMount } from 'svelte';
	import { API_BASE } from '$lib/api/base';
	import {
		ANCHOR_SELECTORS,
		ANCHOR_UNION_SELECTOR,
		anchorOf,
		cursorSendOutcome,
		cursorTitle,
		FADE_DURATION_MS,
		msUntilFade,
		nextPollDelay,
		peerNamed,
		peerPollOutcome,
		peerCursorShown,
		pointInAnyRect,
		positionFromPointer,
		resolvePeerCursor,
		samePosition,
		sendDelay,
		type CursorAnchor,
		type CursorPosition,
		type CursorRect,
		type PeerCursorAnswer
	} from '$lib/rb/link/b2b-cursor';
	import { PerfectCursor } from '$lib/rb/perfect-cursor';
	import { prefersReducedMotion, watchReducedMotionMedia } from '$lib/motion/reduced-motion';

	const MODAL_SELECTOR = '[aria-modal="true"], dialog[open]';
	const TAG_PAD_X = 6;

	let answer = $state<PeerCursorAnswer | null>(null);
	/** Why the last poll failed (an engine or contract failure, not an absent peer), or null. */
	let pollError = $state<string | null>(null);
	/** Why the last send failed (never retried, except the 429 rate cap), or null. */
	let sendError = $state<string | null>(null);
	let shown = $state(false);
	/** Their pointer left their window: hide at once, not with the idle fade. */
	let departed = $state(false);
	let tag = $state('');
	let tagWidth = $state(40);
	let reducedMotion = $state(false);

	let groupEl: SVGGElement | null = null;
	let textEl: SVGTextElement | null = null;
	let translate: SVGTransform | null = null;
	let perfect: PerfectCursor | null = null;
	let lastKey = '';

	// ---------------------------------------------------------------- read + draw

	function rectOf(anchor: CursorAnchor): CursorRect | null {
		if (anchor === 'viewport') return null;
		const el = document.querySelector(ANCHOR_SELECTORS[anchor]);
		return el === null ? null : el.getBoundingClientRect();
	}

	let targetX = -100;
	let targetY = -100;

	// Open modal boxes, read once per poll (<= 100 ms while the cursor is live), never per frame.
	let modalRects: CursorRect[] = [];
	let renderedX = -100;
	let renderedY = -100;
	let overModalNow = false;

	function refreshModalRects(): void {
		modalRects = Array.from(document.querySelectorAll(MODAL_SELECTOR), (modal) =>
			modal.getBoundingClientRect()
		);
	}

	// A modal opening or closing refreshes the cached boxes on the next frame (coalesced), without
	// waiting for a poll; a frame with no DOM change reads no layout, and neither does any frame
	// while no peer cursor is drawn (the next poll refreshes the boxes before it can show).
	let modalRefreshQueued = false;
	let modalObserver: MutationObserver | null = null;
	function queueModalRefresh(): void {
		if (modalRefreshQueued || !running || !shown) return;
		modalRefreshQueued = true;
		requestAnimationFrame(() => {
			modalRefreshQueued = false;
			if (!running) return;
			refreshModalRects();
			placeRendered(renderedX, renderedY);
		});
	}

	/** Per frame: hide the arrow while the point it is DRAWN at is over a modal box (cached rects, no layout). */
	function placeRendered(x: number, y: number): void {
		translate?.setTranslate(x, y);
		renderedX = x;
		renderedY = y;
		const over = pointInAnyRect(x, y, modalRects);
		if (over !== overModalNow) {
			overModalNow = over;
			groupEl?.classList.toggle('over-modal', over);
			groupEl?.setAttribute('data-over-modal', String(over));
		}
	}

	function applyAnswer(next: PeerCursorAnswer | null): void {
		answer = next;
		const cursor = next?.cursor ?? null;
		if (next !== null && cursor !== null && perfect !== null) {
			const key = `${next.epoch}:${cursor.seq}`;
			if (key !== lastKey) {
				lastKey = key;
				const landed = resolvePeerCursor(
					cursor,
					next.machine,
					rectOf,
					window.innerWidth,
					window.innerHeight
				);
				if (landed.tag !== tag) tag = landed.tag;
				targetX = landed.x;
				targetY = landed.y;
				perfect.addPoint(landed.x, landed.y, reducedMotion);
			}
		}
		refreshModalRects();
		placeRendered(renderedX, renderedY); // a modal that opened under a still arrow
		departed = cursor !== null && !cursor.visible;
		shown = peerCursorShown(cursor, pointInAnyRect(targetX, targetY, modalRects));
		// The fade deadline runs on a local timer: a slow or hung poll must not keep a stale cursor up.
		if (fadeTimer !== null) clearTimeout(fadeTimer);
		fadeTimer =
			shown && cursor !== null ? setTimeout(() => (shown = false), msUntilFade(cursor)) : null;
		// A pointer move made before the first answer named a peer is still pending: send it now.
		if (dirty && next !== null && next.peer.url !== null) scheduleSend();
	}

	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let fadeTimer: ReturnType<typeof setTimeout> | null = null;
	let running = false;

	function reportPollError(message: string | null): void {
		if (message !== null && message !== pollError) console.error(`[b2b-peer-cursor] ${message}`);
		pollError = message;
	}

	function reportSendError(message: string | null): void {
		if (message !== null && message !== sendError) console.error(`[b2b-peer-cursor] ${message}`);
		sendError = message;
	}

	async function poll(): Promise<void> {
		let next: PeerCursorAnswer | null = null;
		try {
			const response = await fetch(`${API_BASE}/api/v1/b2b/cursor/peer`, { cache: 'no-store' });
			const outcome = peerPollOutcome(response.status);
			if (outcome === 'answer') next = (await response.json()) as PeerCursorAnswer;
			// 'flag-off' (Link flag off here) is expected and draws nothing; 'failed' is reported.
			if (outcome === 'failed')
				reportPollError(
					`GET /api/v1/b2b/cursor/peer answered ${response.status}: ${await response.text()}`
				);
			else reportPollError(null);
		} catch (error) {
			reportPollError(
				`GET /api/v1/b2b/cursor/peer failed: ${error instanceof Error ? error.message : String(error)}`
			);
		}
		if (!running) return; // unmounted while the poll was in flight: no animation, timer or send
		applyAnswer(next);
		pollTimer = setTimeout(() => void poll(), nextPollDelay(next));
	}

	// ---------------------------------------------------------------- send

	let pointerX = 0;
	let pointerY = 0;
	let pointerTarget: Element | null = null;
	let pointerInside = true;
	let dirty = false;
	let inFlight = false;
	let lastSentAt = -Infinity;
	let lastSent: CursorPosition | null = null;
	let lastSentVisible: boolean | null = null;
	let sendTimer: ReturnType<typeof setTimeout> | null = null;

	function currentPosition(): CursorPosition {
		const region = pointerTarget?.closest(ANCHOR_UNION_SELECTOR) ?? null;
		const anchor = region === null ? 'viewport' : anchorOf((selector) => region.matches(selector));
		return positionFromPointer(
			anchor,
			region?.getBoundingClientRect() ?? null,
			pointerX,
			pointerY,
			window.innerWidth,
			window.innerHeight
		);
	}

	function scheduleSend(): void {
		// No peer named yet: no timer per pointermove; applyAnswer re-arms a pending move once one is.
		if (sendTimer !== null || inFlight || !peerNamed(answer)) return;
		sendTimer = setTimeout(() => void flushSend(), sendDelay(lastSentAt, performance.now()));
	}

	async function flushSend(): Promise<void> {
		sendTimer = null;
		if (!dirty || !peerNamed(answer)) return;
		dirty = false;
		const position = currentPosition();
		const visible = pointerInside;
		// A visibility change is a send even at the same spot (re-entering where it left).
		if (lastSentVisible === visible && samePosition(lastSent, position)) return;
		lastSentAt = performance.now();
		inFlight = true;
		try {
			const response = await fetch(`${API_BASE}/api/v1/b2b/cursor`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ ...position, visible })
			});
			const outcome = cursorSendOutcome(response.status);
			if (outcome === 'sent') {
				lastSent = position;
				lastSentVisible = visible;
			}
			if (outcome === 'retry') dirty = true; // the 25 Hz cap: the newest position goes on the next tick
			if (outcome === 'failed')
				reportSendError(
					`POST /api/v1/b2b/cursor answered ${response.status}: ${await response.text()}`
				);
			else reportSendError(null);
		} catch (error) {
			// Not retried: the next pointer move sends again.
			reportSendError(
				`POST /api/v1/b2b/cursor failed: ${error instanceof Error ? error.message : String(error)}`
			);
		} finally {
			inFlight = false;
			if (dirty && running) scheduleSend();
		}
	}

	function onPointerMove(event: PointerEvent): void {
		pointerX = event.clientX;
		pointerY = event.clientY;
		pointerTarget = event.target instanceof Element ? event.target : null;
		pointerInside = true;
		dirty = true;
		scheduleSend();
	}

	function onPointerLeave(): void {
		pointerInside = false;
		dirty = true;
		scheduleSend();
	}

	// ---------------------------------------------------------------- lifecycle

	let stopMotionWatch: (() => void) | null = null;
	const onMotionChange = (): void => {
		reducedMotion = prefersReducedMotion();
		// Turning reduced motion on mid-glide: cancel it and jump to where the glide was going.
		if (reducedMotion && perfect !== null && lastKey !== '')
			perfect.addPoint(targetX, targetY, true);
	};

	function portal(node: HTMLElement): { destroy: () => void } {
		(document.querySelector('.perf-root') ?? document.body).appendChild(node);
		return { destroy: () => node.remove() };
	}

	onMount(() => {
		reducedMotion = prefersReducedMotion();
		stopMotionWatch = watchReducedMotionMedia(onMotionChange);
		translate = groupEl?.transform.baseVal.getItem(0) ?? null;
		perfect = new PerfectCursor(placeRendered);
		window.addEventListener('pointermove', onPointerMove, { passive: true });
		document.documentElement.addEventListener('pointerleave', onPointerLeave);
		// Re-entry is a visibility send even before the pointer moves again.
		document.documentElement.addEventListener('pointerenter', onPointerMove);
		running = true;
		modalObserver = new MutationObserver(queueModalRefresh);
		modalObserver.observe(document.body, {
			subtree: true,
			childList: true,
			attributes: true,
			attributeFilter: ['aria-modal', 'open']
		});
		void poll();
	});

	onDestroy(() => {
		running = false;
		if (pollTimer !== null) clearTimeout(pollTimer);
		if (fadeTimer !== null) clearTimeout(fadeTimer);
		if (sendTimer !== null) clearTimeout(sendTimer);
		modalObserver?.disconnect();
		perfect?.dispose();
		stopMotionWatch?.();
		stopMotionWatch = null;
		if (typeof window !== 'undefined') {
			window.removeEventListener('pointermove', onPointerMove);
			document.documentElement.removeEventListener('pointerleave', onPointerLeave);
			document.documentElement.removeEventListener('pointerenter', onPointerMove);
		}
	});

	// The tag's pill is sized to its text when the text changes (poll cadence, never per frame).
	$effect(() => {
		if (tag && textEl !== null)
			tagWidth = Math.ceil(textEl.getComputedTextLength()) + TAG_PAD_X * 2;
	});
</script>

<div
	class="peer-cursor-layer"
	aria-hidden="true"
	use:portal
	data-testid="b2b-peer-cursor-layer"
	data-poll-error={pollError ?? ''}
	data-send-error={sendError ?? ''}
	style:--peer-cursor-fade="{FADE_DURATION_MS}ms"
>
	<svg class="peer-cursor-svg" width="100%" height="100%">
		<g
			bind:this={groupEl}
			class="peer-cursor"
			class:shown
			class:departed
			class:reduced={reducedMotion}
			transform="translate(-100 -100)"
			data-testid="b2b-peer-cursor"
			data-shown={shown}
		>
			<title>{answer === null ? '' : cursorTitle(answer)}</title>
			<path d="M0 0 L0 17 L4.6 12.8 L7.7 19.6 L10.6 18.3 L7.6 11.7 L13.4 11.4 Z" class="arrow" />
			<g transform="translate(14 18)">
				<rect class="tag-bg" x="0" y="0" width={tagWidth} height="17" rx="4" />
				<text
					bind:this={textEl}
					class="tag-text"
					x={TAG_PAD_X}
					y="12.5"
					data-testid="b2b-peer-cursor-tag">{tag}</text
				>
			</g>
		</g>
	</svg>
</div>

<style>
	.peer-cursor-layer {
		position: fixed;
		inset: 0;
		/* Above the deck chrome (<= 120), below every modal (EditSuiteModal 200 and up). */
		z-index: 190;
		pointer-events: none;
		overflow: hidden;
		contain: strict;
	}
	.peer-cursor-svg {
		display: block;
		overflow: visible;
	}
	.peer-cursor {
		opacity: 0;
		transition: opacity var(--peer-cursor-fade) ease-out;
		will-change: transform;
	}
	.peer-cursor.shown {
		opacity: 1;
		transition: opacity 120ms ease-out;
	}
	/* Their pointer left their window: hidden at once; the 400 ms fade is for going idle. */
	.peer-cursor.departed {
		transition: none;
	}
	/* Gliding across, or sitting on, an open modal box: hidden at once (no fade). */
	.peer-cursor.shown:global(.over-modal) {
		opacity: 0;
		transition: none;
	}
	.peer-cursor.reduced,
	.peer-cursor.reduced.shown {
		transition: none;
	}
	@media (prefers-reduced-motion: reduce) {
		.peer-cursor {
			transition: none;
		}
	}
	.arrow {
		fill: var(--rb-link-peer, #b58cff);
		stroke: var(--rb-bg, #111);
		stroke-width: 1.2;
		stroke-linejoin: round;
	}
	.tag-bg {
		fill: var(--rb-link-peer, #b58cff);
	}
	.tag-text {
		fill: var(--rb-bg, #111);
		font: 600 10.5px var(--rb-font, -apple-system, sans-serif);
	}
</style>
