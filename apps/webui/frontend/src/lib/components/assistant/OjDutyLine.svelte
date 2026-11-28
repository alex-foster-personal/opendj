<script lang="ts">
	/** OJ-16261b: one compact line per live duty, inside the OJ panel only; nothing else on screen moves. */
	import type { OjDuty } from '$lib/assistant/duties-api';
	import { checkedAgo } from '$lib/assistant/duty-format';

	interface Props {
		duties: OjDuty[];
		now: number;
		error?: string | null;
		oncancel: (id: string) => void;
	}

	let { duties, now, error = null, oncancel }: Props = $props();
</script>

{#each duties as duty (duty.id)}
	<div class="duty" role="status" aria-live="polite" data-testid="oj-duty-line">
		<span class="dot" aria-hidden="true"></span>
		<span class="text" title={duty.line}>{duty.line}</span>
		<span class="ago">{checkedAgo(duty.last_check_at, now)}{error ? ', cannot read' : ''}</span>
		<button type="button" class="stop" onclick={() => oncancel(duty.id)}>Stop watching</button>
	</div>
{/each}

<style>
	.duty {
		display: flex;
		align-items: center;
		gap: 6px;
		margin: 0 10px 6px;
		padding: 4px 8px;
		border: 1px solid var(--sb-line);
		border-radius: 6px;
		font-size: 0.8em;
		color: var(--sb-muted);
		min-width: 0;
	}
	.dot {
		flex: none;
		width: 6px;
		height: 6px;
		border-radius: 50%;
		background: currentColor;
	}
	.text {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--sb-fg);
	}
	.ago {
		flex: none;
		white-space: nowrap;
	}
	.stop {
		flex: none;
		font-size: inherit;
	}
</style>
