<script lang="ts">
	// PLAYS-9745: the History source (rekordbox History, mimicked). Loads the
	// nights over `GET /history`, one night over `GET /history/{day}`, saves a
	// night with `POST /history/{day}/playlist`. Titles come from the library
	// index the browser already holds. Agents reach every action through those
	// routes and `opendj history list|show|save-playlist`.
	import { onMount, untrack } from 'svelte';
	import { sessionPlayed } from '$lib/rb/session-played.svelte';
	import type { HistorySessionAddress } from '$lib/history/history-session-pane';
	import ContextMenu from '../ContextMenu.svelte';
	import { bindMenuItems, type BoundMenuItem } from '$lib/context-menu/bind';
	import {
		loadMenuRegistry,
		menuRegistry,
		preloadMenuRegistry
	} from '$lib/context-menu/lazy.svelte';
	import { subscribeKind } from '$lib/api/events-bus';
	import { loadLibraryIndex } from '$lib/rb/library-index';
	import {
		fetchHistorySessions,
		type HistorySessions,
		fetchHistoryDay,
		fetchHistoryDays,
		saveHistoryDayAsPlaylist,
		type HistoryDay
	} from '$lib/history/history-api';
	import {
		historyPlayRows,
		historySavedMessage,
		keepOpenNight,
		type HistoryPlayView
	} from '$lib/history/history-view';
	import {
		historyMenuRunnersForDay,
		historyMenuRunnersForPlay
	} from '$lib/history/history-browser-menu';
	import { reportMenuLoadFailure } from './track-context-menu';
	import HistoryPanelView from './HistoryPanelView.svelte';

	let {
		oncollection,
		onsaved,
		onopennight,
		onopensession,
		selectedSessionId = null,
		selectedSessionError = null,
		onretrysession,
		toast
	}: {
		oncollection: () => void;
		onopensession: (address: HistorySessionAddress) => void;
		selectedSessionId?: string | null;
		selectedSessionError?: string | null;
		onretrysession: () => void;
		/** A night was opened: show its plays in the track table with Played at (rekordbox History). */
		onopennight: (date: string) => void;
		/** A night was saved: the new playlist's id, so the browser can open it. */
		onsaved: (playlistId: string) => void;
		toast: (message: string, level: 'info' | 'error') => void;
	} = $props();

	let sessionHistory = $state<HistorySessions>({ current: null, sessions: [] });
	let sessionsLoading = $state(true);
	let sessionsError = $state<string | null>(null);
	let sessionSequence = 0;
	let daysSequence = 0;

	async function loadSessions(): Promise<void> {
		const sequence = ++sessionSequence;
		sessionsLoading = true;
		sessionsError = null;
		try {
			const result = await fetchHistorySessions();
			if (sequence === sessionSequence) sessionHistory = result;
		} catch (exc) {
			if (sequence === sessionSequence)
				sessionsError = exc instanceof Error ? exc.message : String(exc);
		} finally {
			if (sequence === sessionSequence) sessionsLoading = false;
		}
	}

	// Only acknowledged tracker documents trigger reads; pending visible IDs do not.
	$effect(() => {
		void sessionPlayed.doc;
		untrack(() => void loadSessions());
	});

	let days = $state<HistoryDay[]>([]);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let night = $state<string | null>(null);
	let plays = $state<HistoryPlayView[]>([]);
	let playsLoading = $state(false);
	let playsError = $state<string | null>(null);
	let saving = $state(false);
	let menu = $state<{ x: number; y: number; items: () => BoundMenuItem[] } | null>(null);
	let nightSequence = 0;

	$effect(preloadMenuRegistry);

	async function loadDays(): Promise<void> {
		const sequence = ++daysSequence;
		loading = true;
		try {
			const result = await fetchHistoryDays();
			if (sequence !== daysSequence) return;
			days = result.days;
			error = null;
			night = keepOpenNight(night, days);
		} catch (exc) {
			if (sequence !== daysSequence) return;
			error = exc instanceof Error ? exc.message : String(exc);
		} finally {
			if (sequence === daysSequence) loading = false;
		}
	}

	async function loadNight(date: string): Promise<void> {
		const sequence = ++nightSequence;
		playsLoading = true;
		playsError = null;
		try {
			const [day, index] = await Promise.all([fetchHistoryDay(date), loadLibraryIndex()]);
			if (sequence !== nightSequence) return;
			plays = historyPlayRows(day.plays, index.items);
		} catch (exc) {
			if (sequence !== nightSequence) return;
			playsError = exc instanceof Error ? exc.message : String(exc);
		} finally {
			if (sequence === nightSequence) playsLoading = false;
		}
	}

	function openNight(date: string): void {
		night = date;
		plays = [];
		void loadNight(date);
		onopennight(date);
	}

	function backToNights(): void {
		nightSequence += 1;
		night = null;
		plays = [];
		playsError = null;
		playsLoading = false;
	}

	async function saveNight(date: string): Promise<void> {
		saving = true;
		try {
			const saved = await saveHistoryDayAsPlaylist(date);
			toast(historySavedMessage(saved), 'info');
			onsaved(saved.playlist_id);
		} catch (exc) {
			toast(
				`Save as playlist failed: ${exc instanceof Error ? exc.message : String(exc)}`,
				'error'
			);
		} finally {
			saving = false;
		}
	}

	function openMenu(event: MouseEvent, items: () => BoundMenuItem[]): void {
		loadMenuRegistry(reportMenuLoadFailure);
		event.preventDefault();
		event.stopPropagation();
		menu = { x: event.clientX, y: event.clientY, items };
	}

	function openDayMenu(event: MouseEvent, day: HistoryDay): void {
		openMenu(event, () =>
			bindMenuItems(
				menuRegistry()!.menuFor(
					{ kind: 'history-day', date: day.date },
					{ empty: day.count === 0 }
				),
				historyMenuRunnersForDay(day)
			)
		);
	}

	function openPlayMenu(event: MouseEvent, play: HistoryPlayView): void {
		const playId = play.play_id;
		openMenu(event, () =>
			bindMenuItems(
				menuRegistry()!.menuFor({ kind: 'history-row' }, {}),
				playId === null
					? {}
					: historyMenuRunnersForPlay({
							stable_id: play.stable_id,
							play_id: playId,
							title: play.title
						})
			)
		);
	}

	onMount(() => {
		void loadDays();
		// A play logged or deleted anywhere (deck load, the delete menus, the CLI) re-reads the list.
		const unsubscribe = subscribeKind('plays', () => {
			void loadDays();
			if (night !== null) void loadNight(night);
		});
		return () => {
			sessionSequence += 1;
			daysSequence += 1;
			nightSequence += 1;
			unsubscribe();
		};
	});
</script>

<HistoryPanelView
	current={sessionHistory.current}
	sessions={sessionHistory.sessions}
	{sessionsLoading}
	{sessionsError}
	{selectedSessionId}
	{selectedSessionError}
	onopensession={(address) => {
		backToNights();
		onopensession(address);
	}}
	onretrysessions={() => void loadSessions()}
	{onretrysession}
	{days}
	{loading}
	{error}
	{night}
	{plays}
	{playsLoading}
	{playsError}
	{saving}
	{oncollection}
	onopen={openNight}
	onback={backToNights}
	onsave={(date) => void saveNight(date)}
	ondaymenu={openDayMenu}
	onplaymenu={openPlayMenu}
/>

{#if menu !== null && menuRegistry() !== null}
	<ContextMenu items={menu.items()} x={menu.x} y={menu.y} onclose={() => (menu = null)} />
{/if}
