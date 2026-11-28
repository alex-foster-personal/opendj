<script lang="ts">
	/**
	 * LINK-104 / LINK-105: the 3, 2, 1 beside a self-dismissing bubble's x. It starts when the
	 * bubble is drawn and calls `ondone` at exactly 3 s (`shout-countdown.ts`); unmounting the
	 * bubble first cancels it.
	 */
	import { onDestroy } from 'svelte';
	import {
		SHOUT_AUTO_DISMISS_MS,
		countdownStartLabel,
		startShoutCountdown
	} from './shout-countdown';

	let { ondone, what }: { ondone: () => void; what: string } = $props();

	let left = $state(countdownStartLabel());
	const cancel = startShoutCountdown(
		(secondsLeft) => (left = secondsLeft),
		() => ondone()
	);
	onDestroy(cancel);
</script>

<span
	class="count num"
	data-testid="b2b-shout-countdown"
	title={`This ${what} closes by itself ${SHOUT_AUTO_DISMISS_MS / 1000} s after it appeared: ${left} s left. The x closes it now.`}
	aria-hidden="true">{left}</span
>

<style>
	.count {
		display: inline-block;
		min-width: 1ch;
		margin-right: 4px;
		font-variant-numeric: tabular-nums;
		font-weight: 700;
		opacity: 0.8;
	}
</style>
