<script module lang="ts">
	let clipSeq = 0;
</script>

<script lang="ts">
	import { ojGlassClasses, type OjGlassState } from './oj-glass-gestures';
	import { OJ_MOTION_FULL } from './oj-glass-motion';
	import { OJ_GLASS_VARIANT, type OjGlassVariantKey } from './oj-glass-variants';
	import type { OjMotion } from './oj-motion-policy';
	import type { OjSloshTarget } from './oj-slosh';
	import OjGlassClient from './OjGlassClient.svelte';
	import OjGlassGraphic from './OjGlassGraphic.svelte';

	let {
		state = 'idle',
		bubbles = false,
		size = 28,
		policy = undefined,
		variant = OJ_GLASS_VARIANT,
		sloshTarget = null
	}: {
		state?: OjGlassState;
		bubbles?: boolean;
		/** Height in px; the width follows the glass. */
		size?: number;
		/** Override; when absent the client half derives one from prefers-reduced-motion and visibility. */
		policy?: OjMotion;
		variant?: OjGlassVariantKey;
		/** Which move sloshes this glass: the panel or popover sliding, or the floating icon's drag. */
		sloshTarget?: OjSloshTarget | null;
	} = $props();

	const clipId = `oj-glass-clip-${++clipSeq}`;

	const effective = $derived(policy ?? OJ_MOTION_FULL);
	const serverClasses = $derived(ojGlassClasses(state, null, effective).join(' '));
</script>

{#if typeof window !== 'undefined'}
	<OjGlassClient {state} {bubbles} {size} {policy} {clipId} {variant} {sloshTarget} />
{:else}
	<OjGlassGraphic classes={serverClasses} {state} {bubbles} {effective} {size} {clipId} {variant} />
{/if}
