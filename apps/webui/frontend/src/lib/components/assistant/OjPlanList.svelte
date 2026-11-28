<script lang="ts">
	/** OJ-16261: the plan OJ keeps, as a collapsible checklist inside the OJ panel only. */
	import type { OjPlan } from '$lib/assistant/duties-api';

	interface Props {
		plan: OjPlan | null;
	}

	let { plan }: Props = $props();
	const STATE_WORD: Record<string, string> = {
		pending: 'to do',
		in_progress: 'doing now',
		done: 'done',
		skipped: 'skipped',
		failed: 'failed'
	};
	const done = $derived(plan?.steps.filter((s) => s.state === 'done').length ?? 0);
</script>

{#if plan && plan.steps.length > 0}
	<details class="plan" data-testid="oj-plan">
		<summary>Plan{plan.title ? `: ${plan.title}` : ''} ({done} of {plan.steps.length} done)</summary
		>
		<ol>
			{#each plan.steps as step (step.id)}
				<li class="step state-{step.state}">
					<input
						type="checkbox"
						checked={step.state === 'done'}
						disabled
						aria-label={STATE_WORD[step.state]}
					/>
					<span class="text">{step.text}</span>
					{#if step.state !== 'pending' && step.state !== 'done'}<span class="state"
							>{STATE_WORD[step.state]}</span
						>{/if}
				</li>
			{/each}
		</ol>
	</details>
{/if}

<style>
	.plan {
		margin: 0 10px 6px;
		padding: 4px 8px;
		border: 1px solid var(--sb-line);
		border-radius: 6px;
		font-size: 0.8em;
		color: var(--sb-muted);
	}
	summary {
		cursor: pointer;
		color: var(--sb-fg);
	}
	ol {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
		max-height: 160px;
		overflow-y: auto;
	}
	.step {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.text {
		flex: 1;
		min-width: 0;
		color: var(--sb-fg);
	}
	.state-done .text {
		color: var(--sb-muted);
		text-decoration: line-through;
	}
	.state-failed .state {
		color: var(--sb-danger, #d23c3c);
	}
</style>
