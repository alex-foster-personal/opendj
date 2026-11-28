<script lang="ts">
	/**
	 * Learn-log console for the MIDI panel (build unit: midi panel).
	 * THE mapping-debug surface: renders the core's rolling learnLog
	 * (last LEARN_LOG_CAP = 500, newest first) via the shared MidiLearnLogRows.
	 * Mapped entries show a friendly action label; unmapped entries are
	 * highlighted red - unmapped traffic is a signal, never noise. The
	 * "pop out" button lifts the same log into a click-through floating
	 * overlay so it stays visible while driving the app. The rows component
	 * owns the visible 50-row limit; this drawer keeps the complete retained log.
	 */
	import { LEARN_LOG_CAP, learnLog } from '$lib/rb/midi/webmidi.svelte';
	import { openLogPopout } from '$lib/components/rb/midi/midi-ui-state.svelte';
	import { captureFileName, toObservedWires } from '$lib/components/rb/midi/midi-learn-capture';
	import MidiLearnLogRows from '$lib/components/rb/midi/MidiLearnLogRows.svelte';

	let selectedDevice = $state('');
	const devices = $derived(Array.from(new Set(learnLog.map((entry) => entry.deviceName))));
	const filteredLog = $derived(
		selectedDevice === ''
			? learnLog
			: learnLog.filter((entry) => entry.deviceName === selectedDevice)
	);

	$effect(() => {
		if (selectedDevice !== '' && !devices.includes(selectedDevice)) selectedDevice = '';
	});

	function clearLog(): void {
		learnLog.length = 0;
	}

	function saveCapture(): void {
		if (selectedDevice === '' || filteredLog.length === 0) return;
		const capture = toObservedWires(filteredLog, {
			device: selectedDevice,
			epochAtPerfZeroMs: performance.timeOrigin
		});
		const blob = new Blob([JSON.stringify(capture, null, 2)], { type: 'application/json' });
		const url = URL.createObjectURL(blob);
		const anchor = document.createElement('a');
		anchor.href = url;
		anchor.download = captureFileName(selectedDevice, new Date().toISOString());
		try {
			document.body.append(anchor);
			anchor.click();
		} finally {
			anchor.remove();
			window.setTimeout(() => URL.revokeObjectURL(url), 0);
		}
	}
</script>

<div class="learn-log">
	<div class="log-toolbar">
		<span class="log-count">{learnLog.length} / {LEARN_LOG_CAP}</span>
		<div class="toolbar-controls">
			<label class="device-filter">
				<span>Log device</span>
				<select bind:value={selectedDevice} aria-label="Log device">
					<option value="">All devices</option>
					{#each devices as device}
						<option value={device}>{device}</option>
					{/each}
				</select>
			</label>
			<div class="toolbar-actions">
				<button
					type="button"
					class="log-btn"
					disabled={!selectedDevice || filteredLog.length === 0}
					onclick={saveCapture}>Save capture</button
				>
				<button type="button" class="log-btn" onclick={openLogPopout}>pop out</button>
				<button type="button" class="log-btn" disabled={learnLog.length === 0} onclick={clearLog}
					>clear</button
				>
			</div>
		</div>
	</div>
	<MidiLearnLogRows device={selectedDevice || null} />
</div>

<style>
	.learn-log {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-height: 0;
	}
	.log-toolbar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 6px;
		flex-wrap: wrap;
	}
	.log-count {
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
	}
	.toolbar-controls,
	.toolbar-actions {
		display: flex;
		align-items: center;
		gap: 4px;
		flex-wrap: wrap;
	}
	.device-filter {
		display: flex;
		align-items: center;
		gap: 4px;
		min-width: 0;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
	}
	.device-filter select {
		min-width: 96px;
		max-width: 150px;
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		padding: 1px 4px;
	}
	.log-btn {
		background: transparent;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		padding: 1px 6px;
		cursor: pointer;
	}
	.log-btn:hover:not(:disabled) {
		color: var(--rb-text);
	}
	.log-btn:disabled {
		opacity: 0.45;
		cursor: default;
	}
</style>
