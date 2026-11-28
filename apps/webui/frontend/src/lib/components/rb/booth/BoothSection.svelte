<script lang="ts">
	/**
	 * The minimal shared booth surface (slice S6, B2BBOOTH-50..59): state, audio laptop, lock my half,
	 * this laptop's master, and one row per deck and mixer unit. It reads this laptop's booth store
	 * (through `boothUi`, set by the Link store when its engine answered the booth probe) and sends
	 * intents to its OWN engine through that store; the engine decides and its answer is shown.
	 *
	 * Lazy boundary (B2BBOOTH-31): only TYPES come from `link/booth/`; the mirror module (refusal
	 * reasons, stale display) is reached by import() once the booth is live, when the wire has
	 * already loaded it. Placement is provisional (the B2B UI tidy with the maintainer): every concern is its
	 * own component in this folder.
	 */
	import { boothUi } from '$lib/rb/link/booth-ui-state.svelte';
	import { roomSpeakers } from '$lib/rb/link/room-speakers.svelte';
	import { localDjName } from '$lib/rb/link/b2b-name.svelte';
	import { peerDjName } from '$lib/rb/link/link-people.svelte';
	import type { BoothMirrorSnapshot, BoothRefusal } from '$lib/rb/link/booth/booth-mirror.svelte';
	import type { BoothOp, BoothSide, BoothUnit, DeckNo } from '$lib/rb/link/booth/booth-protocol';
	import {
		BOOTH_UI_UNITS,
		boothScreen,
		grabOutcomes,
		type BoothActionKind,
		type BoothUnitNote
	} from './booth-view';
	import BoothStatusLine from './BoothStatusLine.svelte';
	import BoothLockToggle from './BoothLockToggle.svelte';
	import BoothMasterLine from './BoothMasterLine.svelte';
	import BoothUnitRow from './BoothUnitRow.svelte';
	import BoothDoor from './BoothDoor.svelte';
	import type { BoothAudioChoice } from './booth-view';

	/** How often the control laptop re-reads the mirror's stale flags while this is mounted (perf register). */
	const BOOTH_STALE_POLL_MS = 500;

	type MirrorModule = {
		boothMirrorRefusals: Record<string, BoothRefusal>;
		boothMirrorSnapshot: () => BoothMirrorSnapshot;
	};

	let mirror = $state<MirrorModule | null>(null);
	let mirrorLoading = false;
	let stale = $state<Partial<Record<DeckNo, boolean>> | null>(null);
	let busy = $state<string[]>([]);
	let ownNotes = $state<Record<string, BoothUnitNote>>({});
	let settingsNote = $state<string | null>(null);
	/** B2BBOOTH-121: the room choice for Start, and the engine's last Start/Leave refusal. */
	let doorAudio = $state<BoothAudioChoice>('this');
	let doorRefused = $state<{ code: string; message: string } | null>(null);

	const store = $derived(boothUi.store);
	const live = $derived(
		store !== null && (store.view.state === 'live' || store.view.state === 'degraded')
	);

	$effect(() => {
		if (!live || mirror !== null || mirrorLoading) return;
		mirrorLoading = true;
		import('$lib/rb/link/booth/booth-mirror.svelte')
			.then((module) => (mirror = module))
			.catch((error: unknown) =>
				console.error(
					'[booth-ui] the mirror module failed to load: refusal reasons and stale flags are unknown',
					error
				)
			)
			.finally(() => (mirrorLoading = false));
	});

	$effect(() => {
		const module = mirror;
		if (module === null || store === null || store.view.role !== 'control') {
			stale = null;
			return;
		}
		const read = (): void => {
			const snap = module.boothMirrorSnapshot();
			stale = snap.installed
				? {
						1: snap.decks[1].stale,
						2: snap.decks[2].stale,
						3: snap.decks[3].stale,
						4: snap.decks[4].stale
					}
				: null;
		};
		read();
		const timer = setInterval(read, BOOTH_STALE_POLL_MS);
		return () => clearInterval(timer);
	});

	/** The newest note per unit: this surface's own intents and the mirror's (deck gate) refusals. */
	const notes = $derived.by(() => {
		const merged: Record<string, BoothUnitNote> = {};
		const fromMirror = mirror?.boothMirrorRefusals ?? {};
		for (const unit of BOOTH_UI_UNITS) {
			const a = ownNotes[unit];
			const m = fromMirror[unit];
			const b =
				m === undefined
					? undefined
					: { reason: String(m.reason), source: m.source, at_perf_ms: m.at_perf_ms };
			const pick = a === undefined ? b : b === undefined ? a : a.at_perf_ms >= b.at_perf_ms ? a : b;
			if (pick !== undefined) merged[unit] = pick;
		}
		return merged;
	});

	const outcomes = $derived.by(() => {
		if (store === null) return {};
		void store.view.seq; // re-fold when a new op commits
		return grabOutcomes(store.committed(), store.view.side);
	});

	const screen = $derived(
		boothScreen({
			probe: boothUi.probe,
			door: { audio: doorAudio, refused: doorRefused },
			booth: store === null ? null : store.view,
			names: { self: localDjName(), partner: peerDjName() },
			outcomes,
			notes,
			stale,
			speakers: { on: roomSpeakers.on, known: roomSpeakers.known },
			busy: new Set(busy)
		})
	);

	function _message(error: unknown): string {
		return error instanceof Error ? error.message : String(error);
	}

	async function act(unit: BoothUnit, kind: BoothActionKind): Promise<void> {
		const target = store;
		if (target === null) return;
		const op: BoothOp = kind === 'grab' ? { op: 'grab', unit, phase: 'ask' } : { op: kind, unit };
		busy = [...busy, unit];
		delete ownNotes[unit];
		try {
			const result = await target.propose(op);
			if (result.refused !== null)
				ownNotes[unit] = {
					reason: String(result.refused),
					source: 'engine',
					at_perf_ms: performance.now()
				};
		} catch (error) {
			ownNotes[unit] = { reason: _message(error), source: 'error', at_perf_ms: performance.now() };
		} finally {
			busy = busy.filter((key) => key !== unit);
		}
	}

	/** Start (both laptops open) or Leave (both end): the engine does it, this shows its answer. */
	async function doorCall(kind: 'start' | 'leave'): Promise<void> {
		const target = store;
		if (target === null) return;
		busy = [...busy, 'door'];
		doorRefused = null;
		try {
			const result = kind === 'start' ? await target.start(doorAudio) : await target.leave();
			if (result.refused !== null)
				doorRefused = { code: result.refused, message: result.message ?? result.refused };
		} catch (error) {
			doorRefused = { code: 'error', message: _message(error) };
		} finally {
			busy = busy.filter((key) => key !== 'door');
		}
	}

	async function setting(change: {
		audio_laptop?: BoothSide;
		lock_half_on_turn?: boolean;
	}): Promise<void> {
		const target = store;
		if (target === null) return;
		busy = [...busy, 'settings'];
		settingsNote = null;
		try {
			const result = await target.setSettings(change);
			if (result.refused !== null)
				settingsNote = `engine: ${String(result.refused).replaceAll('_', ' ')}`;
		} catch (error) {
			settingsNote = `error: ${_message(error)}`;
		} finally {
			busy = busy.filter((key) => key !== 'settings');
		}
	}
</script>

{#if screen.shown}
	<section class="booth" data-testid="booth-section" aria-label="Shared booth">
		{#if screen.door !== null}
			<BoothDoor
				door={screen.door}
				onstart={() => void doorCall('start')}
				onleave={() => void doorCall('leave')}
				onaudio={(value) => (doorAudio = value)}
			/>
		{/if}
		<BoothStatusLine
			{screen}
			{settingsNote}
			onswitch={() =>
				screen.audioSwitch !== null && void setting({ audio_laptop: screen.audioSwitch.to })}
		/>
		{#if screen.lock !== null}
			<BoothLockToggle
				lock={screen.lock}
				ontoggle={() =>
					screen.lock !== null && void setting({ lock_half_on_turn: !screen.lock.on })}
			/>
		{/if}
		{#if screen.master !== null}<BoothMasterLine master={screen.master} />{/if}
		{#if screen.units.length > 0}
			<ul class="units" data-testid="booth-units" aria-label="Booth decks and mixer">
				{#each screen.units as row (row.unit)}
					<BoothUnitRow {row} onaction={(kind) => void act(row.unit, kind)} />
				{/each}
			</ul>
		{/if}
	</section>
{/if}

<style>
	.booth {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 8px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
	}
	.units {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
</style>
