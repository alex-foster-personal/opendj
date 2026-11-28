<script lang="ts">
	// OFFLOAD-16557: Settings > Cloud offload. Loaded on demand like the
	// watched-folders row. The secret field starts empty and shows "set" as its
	// placeholder: the stored value never comes back from the engine.
	import {
		credentialsErrorLine,
		credentialsPatch,
		getOffloadCredentials,
		putOffloadCredentials,
		saveChanges,
		saveResultLine,
		testAfterSaveLine,
		testConnectionNeedsSave,
		testOffloadCredentials,
		type OffloadCredentials
	} from '$lib/offload/api-offload-credentials';

	let { label }: { label: string } = $props();

	let accountId = $state('');
	let keyId = $state('');
	let bucket = $state('');
	let secret = $state('');
	let secretSet = $state(false);
	let busy = $state(false);
	let msg = $state<string | null>(null);

	let stored = { accountId: '', keyId: '', bucket: '' };

	const message = credentialsErrorLine;

	function seed(c: OffloadCredentials): void {
		accountId = c.fields.R2_ACCOUNT_ID?.value ?? '';
		keyId = c.fields.R2_ACCESS_KEY_ID?.value ?? '';
		bucket = c.fields.MUSIC_DJ_AUDIO_BUCKET?.value ?? '';
		secretSet = c.fields.R2_SECRET_ACCESS_KEY?.set === true;
		secret = '';
		stored = { accountId, keyId, bucket };
	}

	$effect(() => {
		getOffloadCredentials().then(seed, (err) => (msg = message(err)));
	});

	async function save(): Promise<void> {
		busy = true;
		msg = null;
		try {
			const form = { accountId, keyId, bucket, secret };
			const changed = saveChanges(form, stored);
			const outcome = saveResultLine(changed, { secret, secretSet });
			if (changed) seed(await putOffloadCredentials(credentialsPatch(form)));
			msg = outcome;
		} catch (err) {
			msg = message(err);
		} finally {
			busy = false;
		}
	}

	async function test(): Promise<void> {
		busy = true;
		msg = null;
		try {
			const form = { accountId, keyId, bucket, secret };
			const saving = testConnectionNeedsSave(form, stored);
			if (saving) seed(await putOffloadCredentials(credentialsPatch(form)));
			msg = testAfterSaveLine(saving, await testOffloadCredentials());
		} catch (err) {
			msg = message(err);
		} finally {
			busy = false;
		}
	}
</script>

<div class="coc" role="group" aria-label={label} data-testid="cloud-offload-credentials">
	<input
		aria-label="Account ID"
		placeholder="Account ID"
		bind:value={accountId}
		autocomplete="off"
	/>
	<input
		aria-label="Access key ID"
		placeholder="Access key ID"
		bind:value={keyId}
		autocomplete="off"
	/>
	<input
		aria-label="Secret access key"
		type="password"
		placeholder={secretSet ? 'set' : 'Secret access key'}
		bind:value={secret}
		autocomplete="new-password"
	/>
	<input
		aria-label="Bucket"
		placeholder="Bucket (music-dj-audio)"
		bind:value={bucket}
		autocomplete="off"
	/>
	<div class="coc-actions">
		<button type="button" disabled={busy} onclick={() => void save()}>Save</button>
		<button type="button" disabled={busy} onclick={() => void test()}>Test connection</button>
	</div>
	{#if msg !== null}
		<span class="coc-msg" data-testid="cloud-offload-credentials-msg">{msg}</span>
	{/if}
</div>

<style>
	.coc {
		display: grid;
		gap: 4px;
		min-width: 220px;
	}
	.coc-actions {
		display: flex;
		gap: 6px;
	}
	.coc-msg {
		font-size: 11px;
		opacity: 0.8;
	}
</style>
