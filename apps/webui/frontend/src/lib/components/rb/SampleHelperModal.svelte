<script lang="ts">
	/**
	 * Paste a YouTube short or watch URL, rip audio through the engine, stage to
	 * the ingest inbox, materialize it, and preview the original or a real
	 * validated stem part before closing. Stem preparation uses the existing
	 * stems.separate job; it never invents a playable part.
	 */
	import {
		getSampleStemJob,
		downloadSampleFromUrl,
		requestSampleStem,
		samplePreviewSrc,
		type SampleDownloadOut,
		type SampleStemJob,
		type SampleStemPart
	} from '$lib/rb/api-sample-helper';
	import { materializeIngestBatch, startIngestRefresh } from '$lib/rb/api-ingest';
	import { refreshIngestPending } from '$lib/rb/ingest-pending.svelte';
	import { pushToast } from '$lib/stores.svelte';
	import { focusTrap } from '$lib/keyboard/focus-trap';

	let { open = $bindable(false) } = $props<{
		open?: boolean;
	}>();

	let url = $state('');
	let batch = $state('');
	let busy = $state(false);
	let result = $state<SampleDownloadOut | null>(null);
	let stableId = $state<string | null>(null);
	let selectedPart = $state<SampleStemPart | 'original'>('original');
	let stemSrc = $state<string | null>(null);
	let stemJob = $state<SampleStemJob | null>(null);
	let stemState = $state<
		'idle' | 'preparing' | 'queued' | 'running' | 'cancelling' | 'ready' | 'failed' | 'unavailable'
	>('idle');
	let stemMessage = $state<string | null>(null);
	let sessionGeneration = 0;
	let downloadGeneration = 0;
	let stemGeneration = 0;
	let previewAudio = $state<HTMLAudioElement | null>(null);

	const previewSrc = $derived(samplePreviewSrc(result?.preview_url ?? null));
	const selectedStemSrc = $derived(samplePreviewSrc(stemSrc));
	const activePreviewSrc = $derived(selectedPart === 'original' ? previewSrc : selectedStemSrc);
	const canPrepareStem = $derived(stableId !== null && selectedPart !== 'original');
	const stemParts: readonly SampleStemPart[] = ['vocals', 'drums', 'bass', 'other'];
	const terminalJobStatuses = new Set(['succeeded', 'failed', 'cancelled', 'unknown']);

	function _defaultBatch(): string {
		const d = new Date();
		const p = (n: number) => String(n).padStart(2, '0');
		return `yt-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
	}

	function resetStemState(): void {
		stableId = null;
		selectedPart = 'original';
		stemSrc = null;
		stemJob = null;
		stemState = 'idle';
		stemMessage = null;
	}

	let wasOpen = $state(false);
	$effect(() => {
		if (open && !wasOpen) {
			url = '';
			batch = _defaultBatch();
			result = null;
			busy = false;
			sessionGeneration += 1;
			downloadGeneration += 1;
			stemGeneration += 1;
			resetStemState();
		}
		wasOpen = open;
	});

	function close(): void {
		sessionGeneration += 1;
		downloadGeneration += 1;
		stemGeneration += 1;
		open = false;
		result = null;
		url = '';
		resetStemState();
	}

	function onKeydown(e: KeyboardEvent): void {
		if (open && e.key === 'Escape') close();
	}

	/** Escape closes from inside; Tab reaches the focus trap; every other key stops here, off the page shortcuts. */
	function onDialogKeydown(e: KeyboardEvent): void {
		if (e.key === 'Escape') {
			e.preventDefault();
			close();
		}
		if (e.key !== 'Tab') e.stopPropagation();
	}

	async function download(): Promise<void> {
		const trimmed = url.trim();
		if (!trimmed) {
			pushToast('Paste a YouTube URL first', 'error');
			return;
		}
		const requestSession = sessionGeneration;
		const requestGeneration = ++downloadGeneration;
		busy = true;
		stemGeneration += 1;
		resetStemState();
		try {
			const downloaded = await downloadSampleFromUrl(trimmed, batch);
			if (requestSession !== sessionGeneration || requestGeneration !== downloadGeneration) return;
			result = downloaded;
			const stagedResult = downloaded.results.find(
				(item) => item.verdict === 'new' && item.staged_path !== null
			);
			if (stagedResult !== undefined) {
				const materialized = await materializeIngestBatch(downloaded.batch);
				if (requestSession !== sessionGeneration || requestGeneration !== downloadGeneration)
					return;
				const track = materialized.tracks.find(
					(item) => item.relative_path === stagedResult.filename
				);
				if (track === undefined) {
					throw new Error(`materialize did not resolve ${stagedResult.filename}`);
				}
				stableId = track.stable_id;
				await startIngestRefresh(downloaded.dest_dir);
				await refreshIngestPending();
			}
			pushToast(
				stagedResult !== undefined
					? `staged sample ${downloaded.video_id} to ingest`
					: `held sample ${downloaded.video_id} (duplicate policy)`,
				stagedResult !== undefined ? 'info' : 'warn'
			);
		} catch (err) {
			if (requestSession === sessionGeneration && requestGeneration === downloadGeneration) {
				pushToast(`sample download failed: ${err instanceof Error ? err.message : err}`, 'error');
			}
		} finally {
			if (requestSession === sessionGeneration && requestGeneration === downloadGeneration) {
				busy = false;
			}
		}
	}

	function choosePart(part: SampleStemPart | 'original'): void {
		stemGeneration += 1;
		selectedPart = part;
		stemSrc = null;
		stemJob = null;
		stemState = 'idle';
		stemMessage = null;
	}

	function jobMessage(job: SampleStemJob): string {
		return job.error ?? job.message ?? `stems job is ${job.status}`;
	}

	async function observeStemJob(
		jobId: string,
		part: SampleStemPart,
		requestSession: number,
		requestGeneration: number
	): Promise<void> {
		while (requestSession === sessionGeneration && requestGeneration === stemGeneration && open) {
			await new Promise((resolve) => window.setTimeout(resolve, 400));
			if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
				return;
			try {
				const job = await getSampleStemJob(jobId);
				if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
					return;
				stemJob = job;
				stemState =
					job.status === 'queued'
						? 'queued'
						: job.status === 'running'
							? 'running'
							: job.status === 'cancelling'
								? 'cancelling'
								: job.status === 'succeeded'
									? 'preparing'
									: 'failed';
				stemMessage =
					job.status === 'failed' || job.status === 'cancelled' || job.status === 'unknown'
						? jobMessage(job)
						: null;
				if (!terminalJobStatuses.has(job.status)) continue;
				if (job.status !== 'succeeded') return;
				const resolved = await requestSampleStem(stableId ?? '', part, false);
				if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
					return;
				if (resolved.status !== 'ready') {
					stemState = 'unavailable';
					stemMessage = 'separation finished without a validated bundle part';
					return;
				}
				stemSrc = resolved.preview_url;
				stemState = 'ready';
				return;
			} catch (err) {
				if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
					return;
				stemState = 'unavailable';
				stemMessage = err instanceof Error ? err.message : String(err);
				return;
			}
		}
	}

	async function prepareStem(): Promise<void> {
		if (stableId === null || selectedPart === 'original') return;
		const requestSession = sessionGeneration;
		const requestGeneration = ++stemGeneration;
		const part = selectedPart;
		stemSrc = null;
		stemJob = null;
		stemState = 'preparing';
		stemMessage = null;
		try {
			const selected = await requestSampleStem(stableId, part);
			if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
				return;
			if (selected.status === 'ready') {
				stemSrc = selected.preview_url;
				stemState = 'ready';
				return;
			}
			stemJob = null;
			stemState = 'queued';
			await observeStemJob(selected.job_id, part, requestSession, requestGeneration);
		} catch (err) {
			if (requestSession !== sessionGeneration || requestGeneration !== stemGeneration || !open)
				return;
			stemState = 'unavailable';
			stemMessage = err instanceof Error ? err.message : String(err);
		}
	}

	$effect(() => {
		activePreviewSrc;
		if (previewAudio !== null) {
			previewAudio.pause();
			previewAudio.load();
		}
	});
</script>

<svelte:window onkeydown={onKeydown} />

{#if open}
	<div class="scrim" role="presentation" onclick={close} onkeydown={onKeydown}>
		<div
			class="modal"
			role="dialog"
			aria-modal="true"
			aria-label="Sample from YouTube"
			data-testid="sample-helper-modal"
			tabindex="-1"
			use:focusTrap
			onclick={(e) => e.stopPropagation()}
			onkeydown={onDialogKeydown}
		>
			<div class="m-title">Paste YouTube link</div>
			<label class="m-field">
				URL
				<input
					type="url"
					bind:value={url}
					placeholder="https://www.youtube.com/shorts/..."
					spellcheck="false"
					disabled={busy}
					data-testid="sample-helper-url"
				/>
			</label>
			<label class="m-field">
				batch
				<input type="text" bind:value={batch} spellcheck="false" disabled={busy} />
			</label>
			{#if result?.preview_url}
				<audio
					class="m-preview"
					controls
					bind:this={previewAudio}
					src={activePreviewSrc ?? undefined}
					data-testid="sample-helper-preview"
				></audio>
				<div class="m-note">Staged under {result.dest_dir}</div>
			{/if}
			{#if stableId !== null}
				<label class="m-field" data-testid="sample-helper-stem-picker">
					preview part
					<select
						value={selectedPart}
						onchange={(event) =>
							choosePart(
								(event.currentTarget as HTMLSelectElement).value as SampleStemPart | 'original'
							)}
					>
						<option value="original">Original</option>
						{#each stemParts as part}
							<option value={part}>{part}</option>
						{/each}
					</select>
				</label>
				{#if selectedPart !== 'original'}
					<button
						class="m-btn primary"
						type="button"
						data-testid="sample-helper-prepare-stem"
						disabled={!canPrepareStem ||
							stemState === 'preparing' ||
							stemState === 'queued' ||
							stemState === 'running' ||
							stemState === 'cancelling'}
						onclick={() => void prepareStem()}
					>
						{stemState === 'queued' ||
						stemState === 'running' ||
						stemState === 'cancelling' ||
						stemState === 'preparing'
							? 'Preparing stem...'
							: 'Prepare stem'}
					</button>
				{/if}
				{#if stemJob !== null}
					<div class="m-progress" data-testid="sample-helper-stem-progress">
						<div>{stemJob.status} {Math.round(stemJob.progress * 100)}%</div>
						{#if stemJob.message !== null}<div>{stemJob.message}</div>{/if}
						{#if stemJob.error !== null}<div>{stemJob.error}</div>{/if}
					</div>
				{/if}
				{#if stemMessage !== null}
					<div class="m-error" data-testid="sample-helper-stem-error">{stemMessage}</div>
				{/if}
			{/if}
			<div class="m-actions">
				<button class="m-btn" type="button" onclick={close} disabled={busy}>Close</button>
				<button
					class="m-btn primary"
					type="button"
					data-testid="sample-helper-download"
					disabled={busy}
					onclick={() => void download()}
				>
					{busy ? 'Downloading...' : 'Download & stage'}
				</button>
			</div>
		</div>
	</div>
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 12000;
		display: flex;
		align-items: center;
		justify-content: center;
		background: rgb(0 0 0 / 55%);
	}
	.modal {
		width: min(28rem, 92vw);
		padding: 1rem 1.1rem;
		border-radius: 8px;
		background: var(--rb-panel, #1a1a1e);
		color: var(--rb-fg, #eee);
		box-shadow: 0 12px 40px rgb(0 0 0 / 45%);
	}
	.m-title {
		font-size: 1.05rem;
		font-weight: 600;
		margin-bottom: 0.75rem;
	}
	.m-field {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		margin-bottom: 0.65rem;
		font-size: 0.85rem;
	}
	.m-field input {
		padding: 0.4rem 0.5rem;
		border: 1px solid rgb(255 255 255 / 18%);
		border-radius: 4px;
		background: rgb(0 0 0 / 25%);
		color: inherit;
	}
	.m-preview {
		width: 100%;
		margin: 0.5rem 0;
	}
	.m-note {
		font-size: 0.8rem;
		opacity: 0.85;
		margin-bottom: 0.5rem;
	}
	.m-progress,
	.m-error {
		margin: 0.35rem 0;
		font-size: 0.8rem;
	}
	.m-error {
		color: var(--rb-danger, #ff8d8d);
	}
	.m-actions {
		display: flex;
		justify-content: flex-end;
		gap: 0.5rem;
		margin-top: 0.75rem;
	}
	.m-btn {
		padding: 0.35rem 0.75rem;
		border-radius: 4px;
		border: 1px solid rgb(255 255 255 / 20%);
		background: transparent;
		color: inherit;
		cursor: pointer;
	}
	.m-btn.primary {
		background: var(--rb-accent, #3d7eff);
		border-color: transparent;
		color: var(--rb-on-accent, #fff);
	}
	.m-btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
