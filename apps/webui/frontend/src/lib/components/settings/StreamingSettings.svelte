<script lang="ts">
	// NOWP Settings > Streaming (issue #15401): the OBS overlay URL with Copy, and
	// the now-playing file path and OBS WebSocket fields saved through
	// GET/PUT /api/v1/now-playing/config. The stored password is never shown.
	import {
		changedFields,
		copyOverlayUrl,
		formFromConfig,
		overlayUrl,
		passwordPlaceholder,
		type StreamingConfig,
		type StreamingForm
	} from '$lib/settings/streaming';
	import { getStreamingConfig, getUiUrl, putStreamingConfig } from '$lib/settings/streaming-api';

	let { label }: { label: string } = $props();

	let saved = $state<StreamingConfig | null>(null);
	let form = $state<StreamingForm>({
		file_path: '',
		obs_url: '',
		obs_input_name: '',
		password: ''
	});
	let passwordCleared = $state(false);
	let url = $state<string | null>(null);
	let error = $state<string | null>(null);
	let copied = $state(false);
	let saving = $state(false);

	const changes = $derived(saved === null ? {} : changedFields(saved, form, passwordCleared));
	const dirty = $derived(Object.keys(changes).length > 0);

	function message(err: unknown): string {
		return err instanceof Error ? err.message : String(err);
	}

	function adopt(cfg: StreamingConfig): void {
		saved = cfg;
		form = formFromConfig(cfg);
		passwordCleared = false;
	}

	$effect(() => {
		getStreamingConfig().then(adopt, (err) => (error = message(err)));
		getUiUrl().then(
			(address) => (url = overlayUrl(address)),
			(err) => (error = message(err))
		);
	});

	async function copy(): Promise<void> {
		if (url === null) return;
		error = null;
		try {
			await copyOverlayUrl(url);
			copied = true;
		} catch (err) {
			error = message(err);
		}
	}

	function clearPassword(): void {
		form.password = '';
		passwordCleared = true;
	}

	async function save(): Promise<void> {
		error = null;
		saving = true;
		try {
			adopt(await putStreamingConfig(changes));
		} catch (err) {
			error = message(err);
		} finally {
			saving = false;
		}
	}
</script>

<div class="streaming" aria-label={label} data-testid="streaming-settings">
	<label>
		<span>Overlay URL (OBS browser source)</span>
		<input readonly data-testid="streaming-overlay-url" value={url ?? ''} />
	</label>
	<button
		type="button"
		data-testid="streaming-overlay-copy"
		disabled={url === null}
		onclick={() => void copy()}
	>
		{copied ? 'Copied' : 'Copy'}
	</button>
	{#if saved !== null}
		<label>
			<span>Now-playing text file</span>
			<input
				data-testid="streaming-file-path"
				placeholder="/absolute/path/now-playing.txt"
				bind:value={form.file_path}
			/>
		</label>
		<label>
			<span>OBS WebSocket URL</span>
			<input
				data-testid="streaming-obs-url"
				placeholder="ws://127.0.0.1:4455"
				bind:value={form.obs_url}
			/>
		</label>
		<label>
			<span>OBS input name</span>
			<input data-testid="streaming-obs-input" bind:value={form.obs_input_name} />
		</label>
		<label>
			<span>OBS WebSocket password</span>
			<input
				type="password"
				autocomplete="off"
				data-testid="streaming-obs-password"
				placeholder={passwordCleared ? 'Will be cleared on save' : passwordPlaceholder(saved)}
				bind:value={form.password}
			/>
		</label>
		{#if saved.password_set}
			<button type="button" data-testid="streaming-obs-password-clear" onclick={clearPassword}
				>Clear password</button
			>
		{/if}
		<button
			type="button"
			data-testid="streaming-save"
			disabled={!dirty || saving}
			onclick={() => void save()}
		>
			Save
		</button>
	{/if}
	{#if error !== null}
		<span role="alert">{error}</span>
	{/if}
</div>

<style>
	.streaming {
		display: flex;
		flex-direction: column;
		gap: 6px;
		align-items: flex-start;
	}
	.streaming label {
		display: flex;
		flex-direction: column;
		gap: 2px;
		width: 100%;
	}
	.streaming input {
		width: 100%;
	}
</style>
