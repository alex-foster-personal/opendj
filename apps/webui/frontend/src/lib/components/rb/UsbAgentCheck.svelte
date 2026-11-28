<script lang="ts">
	/**
	 * #11168 agentic stick check for one USB volume: read-only report, then a
	 * non-default "Have agent fix it" control that stays disabled until the
	 * warning modal is confirmed and while export or eject holds the stick.
	 * Skill: private-path-redacted/ + private-path-redacted/.
	 */
	import {
		confirmUsbFixWarning,
		fixControlEnabled,
		runUsbAgentCheck,
		runUsbAgentFix,
		usbAgentCheck
	} from '$lib/rb/usb-agent-check.svelte';

	let { volumeId, volumeBusy }: { volumeId: string; volumeBusy: boolean } = $props();

	let warningOpen = $state(false);
	const check = $derived(usbAgentCheck.byVolume[volumeId]);
	const confirmed = $derived(usbAgentCheck.fixWarningConfirmed[volumeId] ?? false);
	const fixEnabled = $derived(fixControlEnabled(check, confirmed, volumeBusy));
</script>

<div class="agent-check">
	<button
		type="button"
		class="agent-btn"
		data-testid="usb-agent-check"
		title="Read-only: Grok with web search reviews this stick using the usb-import-export skill"
		disabled={volumeBusy || check?.state === 'running'}
		onclick={() => void runUsbAgentCheck(volumeId)}
	>
		{check?.state === 'running' ? 'Checking…' : 'Agentic check'}
	</button>
	{#if check?.state === 'busy'}
		<span class="agent-note">Refused: an export or eject holds this stick.</span>
	{:else if check?.state === 'error'}
		<span class="agent-note fail">Agentic check failed: {check.message}</span>
	{:else if check?.state === 'done'}
		<div class="agent-report" data-testid="usb-agent-report">
			<p>{check.report.summary}</p>
			<ul>
				{#each check.report.findings as finding, index (index)}
					<li class={finding.severity}>
						{finding.severity}: {finding.message}{finding.path ? ` (${finding.path})` : ''}
					</li>
				{/each}
			</ul>
			<p class="agent-note">Read-only: nothing was written.</p>
			{#if !confirmed}
				<button
					type="button"
					class="agent-btn secondary"
					data-testid="usb-agent-fix-open"
					disabled={volumeBusy || !check.report.fix_available}
					onclick={() => (warningOpen = true)}
				>
					Have agent fix it…
				</button>
			{:else}
				<button
					type="button"
					class="agent-btn secondary"
					data-testid="usb-agent-fix"
					disabled={!fixEnabled}
					onclick={() => void runUsbAgentFix(volumeId)}
				>
					Have agent fix it
				</button>
			{/if}
			{#if check.fix}
				<p class="agent-note">{check.fix.note}</p>
				<ol>
					{#each check.fix.steps as step, index (index)}
						<li>{step}</li>
					{/each}
				</ol>
			{:else if check.fixError}
				<p class="agent-note fail">Fix refused: {check.fixError}</p>
			{/if}
		</div>
	{/if}
	{#if warningOpen}
		<div
			class="agent-warning"
			role="alertdialog"
			aria-label="Agent fix warning"
			data-testid="usb-agent-fix-warning"
		>
			<p>
				The agent may write to this stick. A backup and a log are taken first, and the fix is
				refused while an export or eject holds the stick.
			</p>
			<button type="button" class="agent-btn" onclick={() => (warningOpen = false)}>Cancel</button>
			<button
				type="button"
				class="agent-btn secondary"
				data-testid="usb-agent-fix-confirm"
				onclick={() => {
					confirmUsbFixWarning(volumeId);
					warningOpen = false;
				}}
			>
				I understand
			</button>
		</div>
	{/if}
</div>

<style>
	.agent-check {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 11px;
	}
	.agent-btn {
		align-self: flex-start;
		padding: 4px 8px;
		border: 1px solid var(--rb-border);
		background: var(--rb-panel);
		color: var(--rb-text);
		cursor: pointer;
	}
	.agent-btn.secondary {
		background: transparent;
		color: var(--rb-text-dim, var(--rb-text));
	}
	.agent-btn:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.agent-note {
		color: var(--rb-text-dim, var(--rb-text));
	}
	.fail,
	.agent-report li.fail {
		color: var(--rb-danger, #e05a5a);
	}
	.agent-report li.warn {
		color: var(--rb-warn, #d9a441);
	}
	.agent-report ul,
	.agent-report ol {
		margin: 0;
		padding-left: 16px;
	}
	.agent-warning {
		padding: 6px;
		border: 1px solid var(--rb-danger, #e05a5a);
		background: var(--rb-panel);
	}
</style>
