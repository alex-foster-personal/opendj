<script lang="ts">
	/**
	 * B2BROOM-01..03: the Speakers switch and the "Room:" line at the top of the LINK panel,
	 * on both tabs. Speakers off silences only this laptop's room path; the headphone CUE/MIX
	 * keeps master (except on an output that carries the headphones too, which the note says).
	 * The Room line is the engine's verdict, `GET /api/v1/b2b/room`, polled every 2 s only while
	 * mounted, with a warning on both (double audio) and none (silent room).
	 * Agent twins: `opendj b2b_room` and `opendj b2b_room speakers on|off`.
	 */
	import { onMount } from 'svelte';
	import { API_BASE } from '$lib/api/base';
	import { mixerState } from '$lib/player/state.svelte';
	import {
		roomSpeakers,
		setRoomSpeakers,
		startRoomSpeakersSync
	} from '$lib/rb/link/room-speakers.svelte';
	import {
		roomLine,
		roomPathFor,
		WHOLE_OUTPUT_NOTE,
		type RoomAnswer
	} from '$lib/rb/link/room-output';

	const ROOM_POLL_MS = 2000;

	let answer = $state<RoomAnswer | null>(null);
	let readError = $state<string | null>(null);
	let busy = $state(false);
	let actionError = $state<string | null>(null);

	const line = $derived(answer === null ? null : roomLine(answer));
	const wholeOutput = $derived(
		roomPathFor(roomSpeakers.topology, mixerState.headphones.output_mode) === 'whole_output'
	);

	async function refresh(): Promise<void> {
		const response = await fetch(`${API_BASE}/api/v1/b2b/room`, { cache: 'no-store' });
		if (!response.ok)
			throw new Error(`GET /api/v1/b2b/room: HTTP ${response.status} ${await response.text()}`);
		answer = (await response.json()) as RoomAnswer;
		readError = null;
	}

	async function toggle(): Promise<void> {
		busy = true;
		try {
			await setRoomSpeakers(!roomSpeakers.on);
			actionError = null;
		} catch (error) {
			actionError = error instanceof Error ? error.message : String(error);
		} finally {
			busy = false;
		}
	}

	onMount(() => {
		const releaseRoomSpeakers = startRoomSpeakersSync();
		let alive = true;
		let inFlight = false;
		async function tick(): Promise<void> {
			if (inFlight) return;
			inFlight = true;
			try {
				await refresh();
			} catch (error) {
				if (alive) readError = error instanceof Error ? error.message : String(error);
			} finally {
				inFlight = false;
			}
		}
		void tick();
		const timer = setInterval(() => void tick(), ROOM_POLL_MS);
		return () => {
			alive = false;
			clearInterval(timer);
			releaseRoomSpeakers();
		};
	});
</script>

<section class="room" data-testid="b2b-room" aria-label="Room output">
	<div class="row">
		<button
			type="button"
			class="speakers"
			class:off={!roomSpeakers.on}
			aria-pressed={roomSpeakers.on}
			disabled={busy || !roomSpeakers.known}
			title={roomSpeakers.known
				? `Speakers ${roomSpeakers.on ? 'on' : 'off'}: whether this laptop plays to the room. Off silences only the room output; your headphone CUE/MIX keeps master.`
				: `Waiting for the engine's Speakers setting${roomSpeakers.error ? `: ${roomSpeakers.error}` : ''}`}
			data-testid="b2b-speakers-toggle"
			onclick={() => void toggle()}
		>
			Speakers {roomSpeakers.known ? (roomSpeakers.on ? 'on' : 'off') : '--'}
		</button>
		{#if line !== null}
			<span
				class="verdict"
				class:warn={answer?.warning !== null}
				title={line.title}
				data-testid="b2b-room-line"
				data-room={answer?.room}>{line.text}</span
			>
		{:else if readError !== null}
			<span class="verdict" title={readError} data-testid="b2b-room-line" data-room="error"
				>Room: not known</span
			>
		{/if}
	</div>
	{#if answer?.warning}
		<p class="warning" role="status" data-testid="b2b-room-warning" data-code={answer.warning.code}>
			{answer.warning.text}
		</p>
	{/if}
	{#if roomSpeakers.known && !roomSpeakers.on && wholeOutput}
		<p class="note" data-testid="b2b-room-whole-output">{WHOLE_OUTPUT_NOTE}</p>
	{/if}
	{#if actionError !== null}
		<p class="warning" role="alert" data-testid="b2b-speakers-error">{actionError}</p>
	{/if}
</section>

<style>
	.room {
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding: 3px 5px;
		color: var(--rb-text);
		line-height: 1.35;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.speakers {
		font: inherit;
		padding: 1px 8px;
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		background: transparent;
		color: var(--rb-text);
		cursor: pointer;
	}
	.speakers.off {
		color: var(--rb-link-warn);
		border-color: var(--rb-link-warn);
	}
	.speakers:disabled {
		cursor: default;
		opacity: 0.6;
	}
	.verdict.warn {
		color: var(--rb-link-warn);
		font-weight: 600;
	}
	.warning {
		margin: 0;
		padding-left: 5px;
		border-left: 2px solid var(--rb-link-warn);
	}
	.note {
		margin: 0;
		color: var(--rb-text-dim, var(--rb-text));
	}
</style>
