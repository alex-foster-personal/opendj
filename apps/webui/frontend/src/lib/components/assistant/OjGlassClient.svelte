<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { prefersReducedMotion, watchReducedMotionMedia } from '$lib/motion/reduced-motion';
	import {
		createGestureScheduler,
		ojGlassClasses,
		type OjGesture,
		type OjGlassState
	} from './oj-glass-gestures';
	import { OJ_MOTION_FULL } from './oj-glass-motion';
	import type { OjGlassVariantKey } from './oj-glass-variants';
	import { ojMotionPolicy, type OjMotion } from './oj-motion-policy';
	import {
		OJ_SLOSH_EVENT,
		OJ_SLOSH_MS,
		ojSloshAllowed,
		type OjSloshDetail,
		type OjSloshDir,
		type OjSloshTarget
	} from './oj-slosh';
	import OjGlassGraphic from './OjGlassGraphic.svelte';

	let {
		state: glassState,
		bubbles,
		size,
		policy,
		clipId,
		variant,
		sloshTarget
	}: {
		state: OjGlassState;
		bubbles: boolean;
		size: number;
		policy: OjMotion | undefined;
		clipId: string;
		variant: OjGlassVariantKey;
		sloshTarget: OjSloshTarget | null;
	} = $props();

	let gesture = $state<OjGesture | null>(null);
	let envPolicy = $state<OjMotion>(OJ_MOTION_FULL);
	let sloshing = $state(false);
	let sloshDir = $state<OjSloshDir>(1);
	/** OJ-16466: how hard the last kick was; the pixel glass scales its surface frames by it. */
	let sloshAmp = $state(1);

	const effective = $derived(policy ?? envPolicy);
	const displayGesture = $derived(glassState === 'idle' && effective.idleGestures ? gesture : null);
	const classes = $derived(ojGlassClasses(glassState, displayGesture, effective).join(' '));

	//----- physical slosh (OJ-16183)

	let sloshTimer: ReturnType<typeof setTimeout> | undefined;

	function stopSlosh(): void {
		globalThis.clearTimeout(sloshTimer);
		sloshTimer = undefined;
		sloshing = false;
	}

	function startSlosh(dir: OjSloshDir, amp: number): void {
		stopSlosh();
		sloshDir = dir;
		sloshAmp = amp;
		// Off then on in the next microtask so a second kick restarts the spring from the new side.
		queueMicrotask(() => {
			sloshing = true;
			sloshTimer = globalThis.setTimeout(stopSlosh, OJ_SLOSH_MS);
		});
	}

	function onKick(event: Event): void {
		const detail = (event as CustomEvent<OjSloshDetail>).detail;
		if (detail?.target !== sloshTarget) return;
		if (ojSloshAllowed(glassState, bubbles, effective)) startSlosh(detail.dir, detail.amp);
	}

	// A reply starting, or motion turning off, mid-slosh levels the juice at once.
	$effect(() => {
		if (sloshing && !ojSloshAllowed(glassState, bubbles, effective)) untrack(stopSlosh);
	});

	onMount(() => {
		const compute = () => {
			envPolicy = ojMotionPolicy({
				// A hidden document is treated as reduced motion: nothing should animate offscreen.
				reducedMotion: prefersReducedMotion() || document.visibilityState === 'hidden',
				anyDeckPlaying: false,
				performanceVisible: false,
				streaming: false
			});
		};
		compute();
		const stopWatchingMotion = watchReducedMotionMedia(() => compute());
		const onVis = () => compute();
		document.addEventListener('visibilitychange', onVis);
		document.addEventListener(OJ_SLOSH_EVENT, onKick);

		const scheduler = createGestureScheduler({
			getState: () => glassState,
			getPolicy: () => effective,
			onGesture: (g) => {
				gesture = g;
			}
		});
		scheduler.start();
		return () => {
			stopWatchingMotion();
			document.removeEventListener('visibilitychange', onVis);
			document.removeEventListener(OJ_SLOSH_EVENT, onKick);
			scheduler.stop();
			stopSlosh();
		};
	});
</script>

<OjGlassGraphic
	{classes}
	state={glassState}
	{bubbles}
	{effective}
	{size}
	{clipId}
	{variant}
	{sloshDir}
	{sloshing}
	{sloshAmp}
/>
