<script lang="ts">
	// SETREC quality: the set recording's format, each choice with its predicted
	// size per hour from the recorder route (worked out from the format there).
	import {
		getRecordingQuality,
		setRecordingQuality,
		type RecordingQuality
	} from '../../../routes/sets/sets-api';
	import { formatBytesPerHour } from '$lib/sets/performance-recorder';

	let { label }: { label: string } = $props();

	let current = $state<RecordingQuality | null>(null);
	let error = $state<string | null>(null);

	function message(err: unknown): string {
		return err instanceof Error ? err.message : String(err);
	}

	$effect(() => {
		getRecordingQuality().then(
			(q) => (current = q),
			(err) => (error = message(err))
		);
	});

	async function choose(id: string): Promise<void> {
		error = null;
		try {
			current = await setRecordingQuality(id);
		} catch (err) {
			error = message(err);
		}
	}
</script>

{#if current !== null}
	<select
		aria-label={label}
		data-testid="recording-quality"
		value={current.quality}
		onchange={(e) => void choose((e.currentTarget as HTMLSelectElement).value)}
	>
		{#each current.choices as choice (choice.id)}
			<option value={choice.id} title={choice.size_basis}>
				{choice.label}, {choice.size_is_estimate ? 'about ' : ''}{formatBytesPerHour(
					choice.bytes_per_hour
				)}
			</option>
		{/each}
	</select>
{/if}
{#if error !== null}
	<span role="alert">{error}</span>
{/if}
