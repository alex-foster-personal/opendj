<script lang="ts">
	// /performance - rekordbox 7 Performance-mode parity route.
	// Full-viewport grid: topbar / wavestack / decks+mixer / browser
	// (SCREENSHOT-SPEC sections 1-5). The root layout renders this route
	// WITHOUT the app shell (sidebar/topbar/padding) - see +layout.svelte.
	// Palette is scoped under .perf-root (theme.css); never touch :root.
	import { bootSurfacesClear, noteLaunchMilestone, whenLaunchModeChosen } from '$lib/launch/launch-state.svelte';
	import { closeRouteOwnedLinks } from '$lib/player/route-owned-links';
	import { beforeNavigate, goto, replaceState } from '$app/navigation';
	import {
		carryPlaybackFor,
		leaveGig,
		libraryGraceMsFromSearch,
		reclaimGig
	} from '$lib/rb/gig-engine-park';
	import { carryBackToGig, createGigExitPlan, type CarryDeckRead } from '$lib/rb/gig-carry';
	import {
		dropGigLeaveConfirm,
		gigLeave,
		gigLeaveNeedsConfirm,
		openGigLeaveConfirm,
		planGigLeave,
		takeGigLeaveDecision
	} from '$lib/rb/gig-leave-guard.svelte';
	import GigLeaveModal from '$lib/components/rb/GigLeaveModal.svelte';
	import { handOverMasterToLightPlayer } from '$lib/rb/gig-light-handover';
	import { onMount } from 'svelte';
	import { STEM_WAVE_ROW_MAX } from '$lib/components/rb/wave/stem-waveform-ui';
	import '$lib/rb/theme.css';
	import '$lib/rb/perf-layout.css';
	import AutoPlayStallBanner from '$lib/components/rb/AutoPlayStallBanner.svelte';
	import ReplayTakeoverBar from '$lib/components/rb/ReplayTakeoverBar.svelte';
	import MidiFirstRunPrompt from '$lib/components/rb/midi/MidiFirstRunPrompt.svelte';
	import HotkeysHintPill from '$lib/components/rb/hotkeys/HotkeysHintPill.svelte';
	import TabLeaderBanner from '$lib/components/rb/TabLeaderBanner.svelte';
	import BrowserPanel from '$lib/components/rb/BrowserPanel.svelte';
	import { cmdkV2Enabled } from '$lib/rb/cmdk-flag';
	import { cmdkBrowser, publishCmdkBrowser } from '$lib/rb/cmdk-browser-source.svelte';
	import Deck from '$lib/components/rb/Deck.svelte';
	import EqOverlay from '$lib/components/rb/EqOverlay.svelte';
	import IngestDropModal from '$lib/components/rb/IngestDropModal.svelte';
	import SampleHelperModal from '$lib/components/rb/SampleHelperModal.svelte';
	import Mixer from '$lib/components/rb/Mixer.svelte';
	import SkipLink from '$lib/components/rb/SkipLink.svelte';
	import QuickDrawMenuLoader from '$lib/components/rb/QuickDrawMenuLoader.svelte';
	import TrackLoadResetPanelLoader from '$lib/components/rb/TrackLoadResetPanelLoader.svelte';
	import RescueRestoreProgress from '$lib/components/rb/RescueRestoreProgress.svelte';
	import ReloadResumeBanner from '$lib/components/rb/ReloadResumeBanner.svelte';
	import RustEngineBadge from '$lib/components/rb/RustEngineBadge.svelte';
	import TopBar from '$lib/components/rb/TopBar.svelte';
	import LinkTopBarControl from '$lib/components/rb/link/LinkTopBarControl.svelte';
	import { installSelectorDebugHandle, selId, selectorNode } from '$lib/keyboard/selector-register';
	import SelectorRing from '$lib/components/keyboard/SelectorRing.svelte';
	import { prefetchStageOverlay } from '$lib/components/lyrics/stage-overlay-loader';
	import { TOAST_DEFAULT_MS, pushToast, toasts } from '$lib/stores.svelte';
	import PerfViewArea from '$lib/components/rb/PerfViewArea.svelte';
	import { engine, getDeckState } from '$lib/rb/audio-engine.svelte';
	import {
		claimPerformanceMount,
		currentPerformanceMount,
		dispatchPerformanceCommand,
		installPerformanceBrowserIpc,
		retirePerformanceBrowserIpc,
		runPerformanceCommandFromUi
	} from '$lib/rb/performance-ipc.svelte';
	import { replayTakeOver } from '$lib/rb/set-replay.svelte';
	import { replayTakeover } from '$lib/rb/set-replay-takeover.svelte';
	import { installLiveReplayFromSearch, replayLive } from '$lib/rb/set-replay-live.svelte';
	import { formatClock } from '$lib/sets/replay-bundle';
	import { flushPerformanceSessionSnapshot, installPerformanceSessionRestore } from '$lib/rb/performance-session.svelte';
	import { installRescueRingWriter } from '$lib/rb/rescue-ring-writer.svelte';
	import { runPerformanceRescueAutoRestore } from '$lib/rb/rescue-restore.svelte';
	import {
		installDeckLayoutHotkeys,
		lessMockVariantFromSearch,
		installLargeLibraryHotkey,
		largeLibrary,
		mixerColumnPx
	} from '$lib/rb/deck-layout-hotkeys';
	import { installMixerPerformanceListeners } from '$lib/rb/mixer-performance-listeners';
	import { hydratePerformanceFeedback } from '$lib/rb/performance-feedback';
	import { installPerformanceHotkeys } from '$lib/rb/performance-hotkeys';
	import { installKeyboardKeymapRuntime } from '$lib/keyboard/keymap-runtime.svelte';
	import { installPreviewSpaceStop } from '$lib/player/preview-space-stop';
	import { previewCue, stopPreviewCue } from '$lib/player/preview-cue.svelte';
	import { installPlaylistHistoryHotkeys } from '$lib/rb/playlist-history-hotkeys';
	import { installTechnicallyWorkingHotkeys } from '$lib/rb/technically-working-hotkeys';
	import {
		isDeckSlotVisible,
		isEdgeVisible,
		isEqRaised,
		isHomelessVisible,
		isOptRevealActive,
		isTechModeActive
	} from '$lib/rb/technically-working.svelte';
	import { effectivePerformanceLayout } from '$lib/rb/skin-layout';
	import { perfViewCollapsesWavestack } from '$lib/rb/view-registry';
	import { setAppMode, uiPrefs } from '$lib/rb/prefs.svelte';
	import { isCompactDecksActive } from '$lib/rb/compact-decks-auto.svelte';
	import {
		MIXER_COLUMN_ART_PX,
		librarySongCapacity,
		noteHiddenWaveRowPx
	} from '$lib/rb/library-song-capacity.svelte';
	import { installAutoPlay } from '$lib/rb/auto-play.svelte';
	import { startDeckEffects } from '$lib/rb/deck-effects.svelte';
	import { decideAutoPlayNow } from '$lib/rb/auto-play-early.svelte';
	import {
		armAutoPlayNext,
		cancelAutoPlayNext,
		installAutoPlayNextPrepare,
		registerAutoPlayNextPlanRunner,
		setAutoPlayNextIntent
	} from '$lib/rb/auto-play-next.svelte';
	import { executeAgentOrder, readAgentPlanMirror } from '$lib/rb/agent-orders';
	import { registerAutoPlayNextController, registerPerformanceLinkController } from '$lib/rb/performance-ipc.svelte';
	import { installLinkFeatures } from '$lib/rb/link/link-features';
	import { linkEnginePort } from '$lib/rb/engine-tempo-trim';
	import { installDeckObserverEmitter } from '$lib/sets/deck-observer-install';
	import { retireSetAutoRecSession } from '$lib/sets/auto-rec';
	import { installControlEventCapture } from '$lib/sets/control-event-install';
	import { installPlayCounter } from '$lib/plays/play-counter';
	import { performanceContextFromSearch } from '$lib/rb/app-mode';
	import { installUiMirror, MIRROR_CLIENT_ID } from '$lib/rb/ui-mirror';
	import { bootScheduler } from '$lib/rb/boot-scheduler';
	import { installTabLeadership } from '$lib/rb/tab-leadership.svelte';
	import {
		installDemotionSilencer,
		installLeaderOnlyEventWriters,
		installLeaderOnlyRestore,
		silenceDemotedTab
	} from '$lib/rb/leader-only-writers';
	import { confirmedLeadership, whileLeader } from '$lib/rb/tab-leadership';
	import { bindNextUpLeadership } from '$lib/rb/autoplay-next-up-lazy';
	import { applyDesktopPassthrough } from '$lib/rb/desktop-passthrough';
	import { installLibraryModeProbe, libraryRescueHold, noteGigRuntimeMounted } from '$lib/rb/library-mode-runtime';
	import { createPerformanceRouteTeardown } from '$lib/rb/performance-route-teardown';
	import {
		performanceToastAnnouncement,
		syncPerformanceToastAnnouncements
	} from '$lib/rb/toasts.svelte';

	/**
	 * The deck id, declared inline rather than imported.
	 *
	 * Deliberate, and the same call perf-event-log.ts and
	 * presentation-clock-report.ts make for the same reason: `deck-slots.ts`
	 * is the tree's fan-in ceiling and the quality ratchet holds that key at
	 * its measured floor with ZERO headroom on purpose, so the next importer
	 * reds the gate for every lane at once. A four-member union is not worth
	 * doing that to whoever rebases next.
	 */
	type DeckId = 1 | 2 | 3 | 4;

	/** Which column edge owns a deck's own panel (1&3 left, 2&4 right - see
	 * .deck-area's grid-template-areas below). Waveform rows have no owning
	 * edge of their own; every deck's row lives under 'top'. */
	const DECK_COLUMN_EDGE: Record<DeckId, 'left' | 'right'> = {
		1: 'left',
		3: 'left',
		2: 'right',
		4: 'right'
	};

	let { disposeOnUnmount = true }: { disposeOnUnmount?: boolean } = $props();

	// PERFMODE-16116: where this Gig is being left for; a backstage page keeps the room playing.
	let exitDestination: string | null = null;
	// GIGLEAVE-16473: "keep the set playing" parks the engine wherever the app goes.
	let exitKeepPlaying = false;
	beforeNavigate((navigation) => {
		const to = navigation.type === 'leave' ? null : (navigation.to?.url ?? null);
		const decision = takeGigLeaveDecision();
		// GIGLEAVE-16473: a playing set is never stopped by a navigation the DJ has not confirmed.
		if (decision === null && disposeOnUnmount && to !== null && gigLeaveNeedsConfirm(to.pathname, _anyDeckPlaying())) {
			navigation.cancel();
			// Back/Forward replay their own history step, so confirming never pushes a new entry.
			const delta = navigation.type === 'popstate' ? (navigation.delta ?? null) : null;
			openGigLeaveConfirm(planGigLeave(to, libraryGraceMsFromSearch(location.search)), (href) => {
				if (delta !== null && delta !== 0) {
					history.go(delta);
					return;
				}
				goto(href).catch((error: unknown) => pushToast(`Could not leave Gig for ${href}: ${String(error)}`, 'error'));
			});
			return;
		}
		exitDestination = to?.pathname ?? null;
		exitKeepPlaying = decision === 'keep';
		// PERFMODE-16122: the snapshot is the kept config a later return restores; write it
		// now, while the URL is still /performance (the writer is throttled to 10 s).
		flushPerformanceSessionSnapshot();
	});
	// CMDK-01..03: the Cmd-K bar reads the browser's open playlist and loads
	// through its deck-load path.
	let browserPanel = $state<BrowserPanel | undefined>(undefined);
	/* PGMIX-7692b under TOPVIEW-01: the waveform row height the current view
	 * collapses, so the mixer art counts library rows as in waveform view. */
	let hiddenWaveRowPx = $state(0);
	let sampleHelperOpen = $state(false);
	$effect(() => {
		noteHiddenWaveRowPx(hiddenWaveRowPx);
	});
	$effect(() => {
		return () => noteHiddenWaveRowPx(0);
	});
	$effect(() => {
		syncPerformanceToastAnnouncements(toasts);
	});
	// CMDK-9467: the v2 bar mounts from the root layout (lazy chunk). This route
	// publishes its browser panel and keeps the shipped v1 bar until the host lands.
	// #11466: the v1 bar, the enrich pill and the edge sampler overlay load on
	// demand, so none of them is charged to this route's first paint.
	let CommandBarV1 = $state<
		typeof import('$lib/components/rb/CommandBar.svelte').default | null
	>(null);
	let commandBarV1Requested = false;
	let EnrichCard = $state<typeof import('$lib/components/rb/EnrichCard.svelte').default | null>(
		null
	);
	let EdgeSamplerOverlay = $state<
		typeof import('$lib/components/rb/sampler/EdgeSamplerOverlay.svelte').default | null
	>(null);
	$effect(() => {
		const panel = browserPanel;
		if (!panel) return undefined;
		return publishCmdkBrowser(panel);
	});
	$effect(() => {
		if (commandBarV1Requested) return;
		if (cmdkV2Enabled() && cmdkBrowser.hostMounted) return;
		commandBarV1Requested = true;
		void import('$lib/components/rb/CommandBar.svelte').then(
			(mod) => {
				CommandBarV1 = mod.default;
			},
			(error: unknown) => {
				console.warn('[cmdk] v1 bar failed to load', error);
			}
		);
	});

	function _reportStageOverlayLoadFailure(error: unknown): void {
		const message = error instanceof Error ? error.message : String(error);
		pushToast(
			`Stage view failed to load: ${message}. Reload the page to retry.`,
			'error',
			TOAST_DEFAULT_MS,
			error
		);
	}

	// LAUNCH-MON16: the edge sampler's first slot listing is heavy first-use work
	// (it slowed the boot index by up to a minute on silver), so it waits until
	// the launch screen and the start menu are gone, never behind them.
	$effect(() => {
		if (!uiPrefs.sampler_enabled || EdgeSamplerOverlay !== null) return;
		if (!bootSurfacesClear()) return;
		noteLaunchMilestone('sampler', 'pending');
		void import('$lib/components/rb/sampler/EdgeSamplerOverlay.svelte').then((mod) => {
			EdgeSamplerOverlay = mod.default;
		});
	});

	const techActive = $derived(isTechModeActive());
	const animate = $derived(uiPrefs.technically_working_animate);
	/** SKINLAYOUT-10489: the skin's performance preset (skin-layout.ts); deck-grid on every skin but practice-ddj-flx4 (replica-desk, #10271);
	 * the route mounts nothing different for replica-desk until #9646.
	 * The layout_override pref (#10199) wins over the skin default when it is not 'auto'. */
	const perfLayout = $derived(
		effectivePerformanceLayout(uiPrefs.layout_override.performance, uiPrefs.ui_skin)
	);
	/** Pin 862cd3: MORE/LESS two-deck performance layout. */
	// SKINLAYOUT-10207: library-first ignores deck_layout and always shows two decks.
	const deckLayoutLess = $derived(uiPrefs.deck_layout === 'less' || perfLayout === 'library-first');
	/** LESSV-15737: the owner's pick between three candidate LESS layouts (?less=a|b|c). */
	const lessMock = lessMockVariantFromSearch(globalThis.location?.search ?? '');
	const showStemWaveforms = $derived(uiPrefs.show_stems);
	const deckLayoutDurationMs = $derived(
		uiPrefs.deck_layout_animate ? uiPrefs.deck_layout_duration_ms : 0
	);
	const eqRaised = $derived(isEqRaised());
	const deckIsLoaded = (deck: DeckId): boolean => getDeckState(deck).stable_id !== null;
	const deckColumnVisible = (deck: DeckId): boolean =>
		isDeckSlotVisible(deck, DECK_COLUMN_EDGE[deck], deckIsLoaded);
	const deckWaveformVisible = (deck: DeckId): boolean => isDeckSlotVisible(deck, 'top', deckIsLoaded);

	// Tech mode makes html/body transparent too (see desktop-passthrough.ts).
	$effect(() => applyDesktopPassthrough(techActive));

	/**
	 * Bug #31: silence THIS tab after another tab or browser took control. Local
	 * output only: every deck (stems ride the deck), the preview cue and AutoPlay's
	 * armed handoff. The tab's mirror, session and rescue writers are already
	 * stopped, so nothing here reaches the engine's shared state.
	 */
	function _silenceDemotedTab(): void {
		silenceDemotedTab({
			pauseDeck: (deck) => engine.pause(deck),
			stopPreviewCue,
			cancelAutoPlayNext,
			reportError: (deck, error) => console.error(`demoted tab could not pause deck ${deck}`, error)
		});
	}

	function _anyDeckPlaying(): boolean {
		return ([1, 2, 3, 4] as const).some((deck) => getDeckState(deck).playing);
	}

	function _readCarryDeck(deck: DeckId): CarryDeckRead {
		const state = getDeckState(deck);
		return {
			stable_id: state.stable_id,
			playing: state.playing,
			is_master: state.is_master,
			position_ms: state.position_ms,
			duration_ms: state.duration_ms,
			title: state.title
		};
	}

	function _reportCarryError(message: string): void {
		console.error(message);
		pushToast(message, 'error');
	}

	/** PERFMODE-16122: once the decks are back, the carried track picks up where Library has it. */
	function _carryBack(reclaim: ReturnType<typeof reclaimGig>): void {
		if (reclaim.kind === 'none' || reclaim.carry === null) return;
		const carry = reclaim.carry;
		void carryBackToGig(carry, carryPlaybackFor(carry.stable_id), {
			read: _readCarryDeck,
			pause: (deck) => engine.pause(deck),
			dispatch: (step) => dispatchPerformanceCommand(step),
			reportError: _reportCarryError,
			now: () => performance.now(),
			sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms))
		}).catch((error: unknown) => _reportCarryError(`Could not pick the track back up on deck ${carry.deck} (${String(error)})`));
	}

	onMount(() => {
		prefetchStageOverlay(_reportStageOverlayLoadFailure);
		bootScheduler.defer('performance:enrich-card', () => {
			void import('$lib/components/rb/EnrichCard.svelte').then((mod) => {
				EnrichCard = mod.default;
			});
		});
		// PERFMODE-16122: what the last exit left (a held engine, or a kept config to restore).
		const reclaim = reclaimGig();
		const libraryGraceMs = libraryGraceMsFromSearch(location.search);
		// RETURN TO GIG, Esc and Back pick no mode, so the posture stayed Prep and the
		// rescue ring (Gig posture only) stopped while the set played on.
		if (reclaim.kind !== 'none' && performanceContextFromSearch(location.search) === 'gig') setAppMode('performance');
		noteGigRuntimeMounted();
		installSelectorDebugHandle();
		// Claimed before any await: a remount that has not finished hydrating must already
		// count as the engine's owner, or this page's deferred teardown disposes it underneath.
		const mountGeneration = claimPerformanceMount();
		const beginTeardown = createPerformanceRouteTeardown();
		// Pin (review thread, #1119): the IPC's `version` flips to 1 the
		// instant it is installed, and a browser-driven test/agent treats that
		// as "safe to query" - see performance-feedback-browser.spec.ts's
		// waitForFunction. Installing it before feedback hydration settles let
		// such a caller observe {count: 0, last_mark: null} despite persisted
		// marks. So the IPC is not published until hydration resolves (success
		// OR failure - a failed hydrate is genuinely "nothing recorded", not a
		// reason to leave `window.musicDjToolsPerformance` unset forever).
	let uninstallIpc: (() => void) | null = null;
	let mirrorClosed: Promise<void> = Promise.resolve();
		let uninstallLeaderRestore: (() => void) | null = null;
		let unmounted = false;
		let resolveRestoreSettled: () => void = () => {};
		const restoreSettled = new Promise<void>((resolve) => (resolveRestoreSettled = resolve));
		// AGENT-18: one leader tab per engine. Followers are pure viewers: no
		// deck restore, no session/rescue/play/set writers (leader-only-writers.ts).
		const tabLeadership = installTabLeadership();
		// Restore and shared writers wait until the ENGINE accepted this tab as leader.
		const leaderGate = confirmedLeadership(tabLeadership.leadership);
		// Bug #31: a tab that stops leading goes silent at once (its own output only).
		const uninstallDemotionSilencer = installDemotionSilencer({
			leadership: leaderGate,
			silence: _silenceDemotedTab
		});
		void hydratePerformanceFeedback().finally(async () => {
			if (unmounted) return;
			uninstallIpc = installPerformanceBrowserIpc();
			// RESCUE-17257: nothing loads or plays behind the start menu. The IPC is up (an agent
			// chooses the mode through it), but deck restore and the rescue ring wait for the choice.
			await whenLaunchModeChosen();
			if (unmounted) return;
			uninstallLeaderRestore = installLeaderOnlyRestore({
				leadership: leaderGate,
				preserveLiveEngineOnArrival: reclaim.kind === 'live',
				runRescueAutoRestore: () => runPerformanceRescueAutoRestore(),
				libraryRescueHold,
				installSessionRestore: (restoreOpts) =>
					installPerformanceSessionRestore({
						replaceState: (url) => replaceState(url, {}),
						...restoreOpts,
						restoreKeptConfig: reclaim.kind === 'restore',
						onDeckRestoreSettled: () => {
							restoreOpts.onDeckRestoreSettled?.();
							resolveRestoreSettled();
							_carryBack(reclaim);
						},
						autoPlayEnabled: () => uiPrefs.auto_play_enabled
					}),
				installRescueRingWriter: () => {
					const rescueWriter = installRescueRingWriter();
					return () => rescueWriter.dispose();
				}
			});
		});
		// Installed BEFORE the performance hotkeys, and the order is the whole
		// guarantee: both are window capture-phase keydown listeners (the deck
		// Space toggle moved to capture in #4009 for LIBUX-21), and listeners on
		// one target in one phase fire in registration order. Installed second,
		// the deck toggle ran first and Space stopped the room along with the
		// preview (CUEOUT-15 R5).
		const uninstallPreviewSpaceStop = installPreviewSpaceStop({
			isPreviewPlaying: () => previewCue.playing,
			stopPreview: stopPreviewCue
		});
		const uninstallKeyboardKeymap = installKeyboardKeymapRuntime();
		const uninstallHotkeys = installPerformanceHotkeys();
		const uninstallHistoryHotkeys = installPlaylistHistoryHotkeys();
		const uninstallDeckLayoutHotkeys = installDeckLayoutHotkeys();
		const uninstallLargeLibraryHotkey = installLargeLibraryHotkey(() => {
			void runPerformanceCommandFromUi({ type: 'toggle_large_library' });
		});
		const uninstallTechHotkeys = installTechnicallyWorkingHotkeys();
		const uninstallAutoPlay = installAutoPlay();
		const stopDeckEffects = startDeckEffects();
		const uninstallAutoPlayNextPrepare = installAutoPlayNextPrepare();
		const unregisterAutoPlayNextPlans = registerAutoPlayNextPlanRunner({
			schedule: async (plan) => {
				const { steps } = await executeAgentOrder({ kind: 'plan', payload: plan });
				return { failed: steps[0]?.status === 'failed' ? (steps[0].error ?? 'the plan was refused') : null };
			},
			abort: async (planId) => {
				const { steps } = await executeAgentOrder({ kind: 'plan_amend', payload: { id: planId, action: 'abort' } });
				if (steps[0]?.status === 'failed') throw new Error(`plan ${planId} abort refused: ${steps[0].error ?? 'no reason'}`);
			},
			status: () => readAgentPlanMirror()
		});
		const unregisterAutoPlayNext = registerAutoPlayNextController({
			arm: armAutoPlayNext,
			cancel: cancelAutoPlayNext,
			decideNow: decideAutoPlayNow,
			setIntent: setAutoPlayNextIntent
		});
		// LINK-10/11, LINK-20..23, B2BBOOTH: B2B Link and the shared booth, behind the
		// link.tempo_sync and b2b.shared_booth flags; they refuse with the reason until those are on.
		const uninstallLinkFeatures = installLinkFeatures({
			dispatch: dispatchPerformanceCommand,
			registerController: registerPerformanceLinkController,
			linkEngine: {
				...linkEnginePort,
				play: (deck, atContextSec) => engine.play(deck, undefined, atContextSec),
				pause: (deck) => engine.pause(deck),
				// LINK-114: a BAR-mode deck joins the Link bar by a phase-keeping beat jump.
				beatJump: (deck, beats) => engine.beatJump(deck, beats),
				// LINK-115: an armed Link play on a gridless track waits for its analysis grid.
				requestBeatGrid: (deck) => console.warn(`[link] CH${deck} has no beat grid yet; its Link start waits for analysis`)
			}
		});
		// The set recorder's own-deck source is push-fed: nothing server-side
		// can see these decks, so this is what makes REC record an Open DJ set.
		// It lives here rather than in the root layout because the deck engine
		// only exists on this route.
		// PLAYS-01: the play counter is always-on, unlike the recorder, so
		// everyday plays count toward the library's play count too. Both write
		// shared state, so both run in the leader tab only (AGENT-18).
		const uninstallLeaderEventWriters = installLeaderOnlyEventWriters({
			leadership: leaderGate,
			installDeckObserver: () => installDeckObserverEmitter(),
			// PERFMODE-16456: a play heard in Practice is not a gig play.
			installPlayCounter: () =>
				installPlayCounter({
					counts: () => performanceContextFromSearch(window.location.search) === 'gig'
				})
		});
		const uninstallControlEventCapture = whileLeader(leaderGate, () =>
			installControlEventCapture()
		);
		// SETREC-17109: ?replay=<session or bundle> replays a recorded set on the real decks (flag sets.replay_live),
		// once THIS mount's session restore has settled.
		const uninstallLiveReplay = whileLeader(leaderGate, () =>
			installLiveReplayFromSearch(location.search, restoreSettled)
		);
		const uninstallUiMirror = installUiMirror(tabLeadership.leadership);
		// NATIVE-5886: the engine's one next-up list is the confirmed leader's to write.
		const unbindNextUp = bindNextUpLeadership(leaderGate, MIRROR_CLIENT_ID);
		const uninstallMixerListeners = installMixerPerformanceListeners();
		return () => {
			unmounted = true;
			retireSetAutoRecSession();
			try {
				uninstallMixerListeners();
				mirrorClosed = uninstallUiMirror();
				uninstallLeaderEventWriters();
				uninstallControlEventCapture();
				uninstallLiveReplay();
				unbindNextUp();
				cancelAutoPlayNext();
				unregisterAutoPlayNext();
				uninstallLinkFeatures();
				unregisterAutoPlayNextPlans();
				uninstallAutoPlayNextPrepare();
				stopDeckEffects();
				uninstallAutoPlay();
				uninstallTechHotkeys();
				uninstallDeckLayoutHotkeys();
				uninstallLargeLibraryHotkey();
				uninstallHistoryHotkeys();
				uninstallKeyboardKeymap();
				uninstallHotkeys();
				uninstallPreviewSpaceStop();
				uninstallDemotionSilencer();
				uninstallLeaderRestore?.();
				// I18: the remote speaker's peers sit outside the audio graph; they close with the route.
				closeRouteOwnedLinks();
				// The command channel stays up until the plan runner has cancelled any launch it fired.
				const ipcUninstall = uninstallIpc;
				// A remount may take the install over before this cleanup runs.
				retirePerformanceBrowserIpc();
				void mirrorClosed.finally(() => ipcUninstall?.());
				tabLeadership.dispose();
			} finally {
				// The plan runner disposes asynchronously and may still cancel an armed launch on the engine, so teardown waits for it.
				// A remount has taken the shared engine over, so this page's teardown must not dispose it underneath the new mount.
				// PERFMODE-16116: a backstage destination parks the teardown; the room keeps playing.
				installLibraryModeProbe();
				dropGigLeaveConfirm();
				if (disposeOnUnmount)
					leaveGig(
						exitDestination,
						createGigExitPlan(
							{
								read: _readCarryDeck,
								pause: (deck) => engine.pause(deck),
								reportError: _reportCarryError,
								handOver: handOverMasterToLightPlayer
							},
							() => {
								void mirrorClosed.finally(() => {
									if (currentPerformanceMount() === mountGeneration) void beginTeardown();
								});
							},
							libraryGraceMs
						),
						undefined,
						exitKeepPlaying
					);
			}
		};
	});
</script>

<svelte:head>
	<title>Open DJ - Performance</title>
</svelte:head>

<div
	class="perf-root"
	data-layout={perfLayout}
	data-layout-variant={perfLayout === 'library-first' ? uiPrefs.layout_variant_library_first : undefined}
	style={`--rb-deck-layout-duration: ${deckLayoutDurationMs}ms; --rb-stem-rows: ${STEM_WAVE_ROW_MAX}; --mixer-col-art-extra: ${librarySongCapacity.showMixerColumnArt ? MIXER_COLUMN_ART_PX : 0}px`}
	class:tw-active={techActive}
	class:tw-no-animate={!animate}
	class:deck-layout-less={deckLayoutLess}
	data-less-mock={deckLayoutLess && lessMock !== null ? lessMock : undefined}
	class:large-library={largeLibrary.on}
	class:rb-compact-decks={isCompactDecksActive()}
	class:perf-view-list={perfViewCollapsesWavestack(uiPrefs.perf_view)}
	class:pads-hidden={!uiPrefs.show_pads}
	class:sampler-gutter={uiPrefs.sampler_enabled}
	class:show-stem-waveforms={showStemWaveforms}
	class:tw-top-visible={isEdgeVisible('top', deckIsLoaded)}
	class:tw-left-visible={isEdgeVisible('left', deckIsLoaded)}
	class:tw-right-visible={isEdgeVisible('right', deckIsLoaded)}
	class:tw-bottom-visible={isEdgeVisible('bottom', deckIsLoaded)}
	class:tw-homeless-visible={isHomelessVisible()}
	class:tw-opt-reveal={isOptRevealActive()}
	class:tw-deck1-visible={deckColumnVisible(1)}
	class:tw-deck2-visible={deckColumnVisible(2)}
	class:tw-deck3-visible={deckColumnVisible(3)}
	class:tw-deck4-visible={deckColumnVisible(4)}
	class:tw-wave1-visible={deckWaveformVisible(1)}
	class:tw-wave2-visible={deckWaveformVisible(2)}
	class:tw-wave3-visible={deckWaveformVisible(3)}
	class:tw-wave4-visible={deckWaveformVisible(4)}
>
	<SkipLink />
	{#if performanceToastAnnouncement.current}
		<div
			class="perf-toast-a11y"
			role={performanceToastAnnouncement.current.role}
			aria-live={performanceToastAnnouncement.current.ariaLive}
			data-performance-toast-status={performanceToastAnnouncement.current.status}
			data-performance-toast-id={performanceToastAnnouncement.current.logId}
		>
			{performanceToastAnnouncement.current.message}
		</div>
	{/if}
	<IngestDropModal onYoutubeLink={() => (sampleHelperOpen = true)} />
	<SampleHelperModal bind:open={sampleHelperOpen} />
	<!-- K4 (#9372): keyboard selector focus ring; W A S D / E / Q show it (#9395), Esc hides it. -->
	<SelectorRing />
	<div
		class="sel-node"
		role="region"
		aria-label="Top bar"
		use:selectorNode={{ id: selId.section('topbar'), kind: 'section', enabled: true }}>
		<TopBar>
			{#snippet enrich()}
				{#if EnrichCard}
					<EnrichCard />
				{/if}
			{/snippet}
			{#snippet linkControl(inert, onPanelOpen)}
				<LinkTopBarControl send={runPerformanceCommandFromUi} {inert} {onPanelOpen} />
			{/snippet}
		</TopBar>
	</div>
	<RescueRestoreProgress />
	{#if gigLeave.pending}
		<GigLeaveModal
			pending={gigLeave.pending}
			onChoose={(choice) => void runPerformanceCommandFromUi({ type: 'gig_leave_choose', choice })}
		/>
	{/if}
	<!-- PLAY-08: fixed-position, outside the grid, so a mid-set AutoPlay stop
	     cannot reflow the decks while it explains itself. -->
	<AutoPlayStallBanner />
	{#if replayTakeover.active}
		<ReplayTakeoverBar
			live={Object.values(replayTakeover.live)}
			takenOverAll={replayTakeover.taken_over_all}
			clock={replayLive.running ? `${formatClock(replayLive.t)} / ${formatClock(replayLive.duration_s)}` : null}
			problem={replayLive.error}
			onTakeOverAll={() => {
				try {
					replayTakeOver('all', 'user');
				} catch (error) {
					console.error(error);
				}
			}}
		/>
	{/if}
	<MidiFirstRunPrompt />
	<HotkeysHintPill />
	<!-- RESCUE-07: a reload that stopped playing decks says so and offers a one-click resume. -->
	<ReloadResumeBanner />
	<TabLeaderBanner />
	<!-- ENRICH-01: the enrich pill renders inside the top bar (the `enrich` snippet above), in flow. -->
	<RustEngineBadge />
	<div
		class="sel-node"
		role="region"
		aria-label="Waveforms"
		use:selectorNode={{ id: selId.section('waveforms'), kind: 'section', enabled: true }}>
		<PerfViewArea view={uiPrefs.perf_view} lessLayout={deckLayoutLess} />
	</div>
	<div class="wavestack-hidden-sizer" aria-hidden="true" bind:clientHeight={hiddenWaveRowPx}></div>
	<div
		class="deck-area"
		role="region"
		aria-label="Decks"
		use:selectorNode={{ id: selId.section('decks'), kind: 'section', enabled: true }}
		style:--rb-mixer-w={`${mixerColumnPx(uiPrefs.mixer_stems)}px`}>
		<div class="deck-col">
			<Deck deckId={1} />
			<Deck deckId={3} />
		</div>
		<Mixer />
		<div class="deck-col">
			<Deck deckId={2} />
			<Deck deckId={4} />
		</div>
	</div>
	<div
		id="perf-library"
		class="sel-node"
		role="region"
		aria-label="Library"
		use:selectorNode={{ id: selId.section('library'), kind: 'section', enabled: true }}>
		<BrowserPanel bind:this={browserPanel} />
	</div>
	{#if browserPanel && CommandBarV1 && !(cmdkV2Enabled() && cmdkBrowser.hostMounted)}
		<CommandBarV1
			rows={browserPanel.commandBarRows()}
			playlistTitle={browserPanel.commandBarTitle()}
			load={browserPanel.commandBarLoad}
			soloVocals={browserPanel.commandBarSoloVocals}
		/>
	{/if}
	<QuickDrawMenuLoader />
	<TrackLoadResetPanelLoader />
	{#if eqRaised}
		<EqOverlay />
	{/if}
	{#if EdgeSamplerOverlay}
		<EdgeSamplerOverlay />
	{/if}
</div>

<style>
	.perf-toast-a11y {
		position: absolute;
		width: 1px;
		height: 1px;
		padding: 0;
		margin: -1px;
		overflow: hidden;
		clip: rect(0, 0, 0, 0);
		white-space: nowrap;
		border: 0;
	}
	/* #9397: selector-node wrappers stay out of grid/flex layout. */
	:global(.sel-node) {
		display: contents;
	}
	/* Fixed to the viewport so the clone owns the whole window regardless of
	 * any surrounding document flow. */
	/* Toggled on document.documentElement/body by the $effect above - app.css
	 * owns their normal opaque background, this only overrides it while a
	 * /performance instance is in tech mode. */
	:global(html.tw-desktop-passthrough),
	:global(body.tw-desktop-passthrough) {
		background: transparent;
	}

	/* Edge sampler (spec 7.4): inset the grid visually without shrinking the
	 * fixed root's hit target, which left 3px body strips (#13523). */
	.perf-root.sampler-gutter {
		padding-left: 3px;
		padding-right: 3px;
		box-sizing: border-box;
	}

	.perf-root {
		position: fixed;
		inset: 0;
		/* OJ3: a docked OJ panel takes its own column; 0 when undocked or closed. */
		right: var(--assistant-docked-width, 0px);
		display: grid;
		grid-template-areas:
			'topbar'
			'wavestack'
			'deckarea'
			'browser';
		/* Deck ceiling is content-tight, not generous: one deck needs 248px
		 * (header 75 + strip 28 + main-row 113 + stems 16 + padding/gaps 16),
		 * so a two-deck column needs 497px - that is the deck's own FLOOR,
		 * not just documentation, because `.rb-deck` uses overflow: hidden
		 * and a shorter box genuinely clips hot-cue/transport/jog/pitch/stem
		 * controls (PR #1007 discussion r3921321752 caught this floor being
		 * unenforced: it was only a comment, and the LIBUX-01 reservation
		 * below pushed decks under it at the repo's standard 1280x800
		 * Playwright viewport).
		 *
		 * Sol P1 finding on pin 246b0f5 round 1 (comment 3963232872,
		 * BLOCKING), and FIX ROUND 3's correction to it: `.deck-area`'s
		 * single grid row is ALSO `<Mixer />`'s row, and pin 246b0f5's
		 * `.strip > :not(.fader-slot)` flex-shrink:0 rule means MORE mode's
		 * un-collapsed strip (30px EQs + FILTER, none of it optional here)
		 * needs its own real floor too, not just the deck's 497px. Round 1
		 * "fixed" this by GROWING the shared floor to 524px - but that
		 * violated two separate contracts at once (Sol round-3 BLOCKING
		 * findings, both on this file): at the standard 1280x800/1280x720
		 * viewports it left ~0px for the browser row, letting deck/stem
		 * chrome intercept clicks meant for track rows (the short-window
		 * contract below requires the shortfall to cost ROWS ONLY, never
		 * overlap); and at 969-995px windows it ate into LIBUX-01's 272px
		 * library budget, breaking the five-row guarantee the requirement
		 * promises for every window >= 969px tall. Round 3 fixes this the
		 * other way round: ChannelStrip.svelte's MORE-mode margins
		 * (trim-slot/filter-slot/cue-btn/fader-slot/stem-label) were
		 * tightened instead, so the strip's real, un-clipped content now
		 * fits back inside the ORIGINAL 497px two-deck-column floor -
		 * channel-strip-less-floor.test.mjs's "MORE floor" test derives and
		 * proves this from the real CSS (492.6px required, comfortably
		 * under 497). The deck-area floor is therefore back to a single
		 * number - 497px - because the mixer no longer needs more than the
		 * deck column already provides, not because either requirement was
		 * changed.
		 *
		 * LIBUX-01: reserve enough for the library panel (BrowserPanel) to
		 * always show >= 5 song rows, at the taller "cosy" row height (the
		 * floor must cover both densities, and cosy's 30px rows are the
		 * worse case) - 272px = bottom-bar 18 + pane-header 24 +
		 * SuggestNextStrip's own min-height floor 26 + TrackTable's thead
		 * 20 + 5 * 30px cosy rows 150 + a 17px classic-scrollbar-gutter
		 * allowance (table-wrap's default column widths can exceed a short
		 * window, so a horizontal scrollbar is real on platforms without
		 * overlay scrollbars - PR #1007 discussion r3921198996) + the 17px
		 * `.truncated-note` banner, which renders INSIDE `.tt-root` as a
		 * non-shrinking sibling of the scroll area whenever a
		 * whole-collection search hits its 200-row cap, and would otherwise
		 * spend a row's worth of the same budget (PR #1007 discussion
		 * r3923591731).
		 * SuggestNextStrip/RecommendedSection flex-shrink down to their own
		 * floors first, so the deck area gives up height ahead of them on a
		 * short screen - but only down to its own 497px floor.
		 *
		 * HONEST LIMIT, do not read this as "5 rows everywhere": both floors
		 * (497 deck/mixer + 272 library) plus the 200px topbar/wave add up
		 * to 969px, taller than the 800px standard Playwright viewport, so
		 * the two CANNOT both be satisfied there and no reservation value
		 * can make them. The grid track's 497px floor decides that conflict
		 * in the decks'/mixer's favor (protecting already-shipped, clip-prone
		 * controls over the newer, cosmetic library floor). The arithmetic
		 * at 1280x800 is 28 + 172 + 497 = 697, leaving the browser row 103px
		 * against the 272px it wants; the shortfall shows up as fewer
		 * visible rows, and `.list-panel` in BrowserPanel.svelte clips so
		 * that shortfall cannot paint over the bottom bar or off the window
		 * as it did before (PR #1007 discussion r3921443899). The full
		 * 5-row guarantee holds at any window >= 969px tall (this is
		 * exactly REQUIREMENTS.md's LIBUX-01 acceptance line's own 969px/
		 * 103px figures from when it shipped, issue #995 - round 1's 524px
		 * floor had silently moved that threshold to 996px without amending
		 * the requirement, which is what Sol's round-3 P2 finding caught;
		 * round 3 restores the documented number instead of amending it,
		 * because the mixer's real content does not require more than 497
		 * after the margin fix above). This comment is the current source
		 * of truth for the arithmetic. */
		/* Pin 862cd3 MORE mode (default, unchanged from before the pin):
		 * two full deck columns visible, so the wavestack reserves all 4
		 * waverows. The deck-area floor is the deck's own two-deck-column
		 * height (497px) - see the Sol P1/round-3 paragraph above - which,
		 * after round 3's ChannelStrip.svelte margin fix, also comfortably
		 * covers the mixer's own un-collapsed MORE-mode content.
		 * library-min-5-rows.test.mjs pins deckFloorPx >= columnPx (497)
		 * and channel-strip-less-floor.test.mjs's MORE test pins
		 * deckFloorPx >= the real mixer requirement; both must hold against
		 * whichever number is actually larger. */
		--rb-wavestack-row: calc(4 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)) * var(--rb-wavestack-shown, 1));
		grid-template-rows:
			var(--rb-topbar-h)
			var(--rb-wavestack-row)
			minmax(
				497px,
				min(
					/* Pin a00900579b7b: 0px until the library can fit more than 20 songs. */
					calc(500px + var(--mixer-col-art-extra, 0px)),
					calc(
						100vh - var(--rb-topbar-h) -
							4 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)) -
							272px
					)
				)
			)
			minmax(0, 1fr);
		/* MIXUX-09 / DECKUX-5917: the deck hover link is one static 3px accent
		 * tick on each linked panel's leading edge (left of the deck, waveform
		 * row and library row; top of the mixer column). No fill, ring or motion. */
		--rb-deck-link-tick: inset 3px 0 0 var(--rb-accent, #49c8ff);
		--rb-deck-link-tick-top: inset 0 3px 0 var(--rb-accent, #49c8ff);
		/* clip, not hidden: a focused control past the bottom must not scroll
		 * the fixed root and slide the top bar out of the window. */
		overflow: clip;
	}

	/* Stem mini waveforms: one reserved row per stem the wave row draws
	 * (--rb-stem-rows is STEM_WAVE_ROW_MAX, set inline), and each stem row
	 * shrinks between 0 and 12px so the topbar, the stem-grown wavestack,
	 * the deck floor and the library's 1280x800 share (103px, LIBUX-01 note
	 * above) fit the window. The floor is 0, not a readable minimum: on a
	 * window too short for four decks with stems, the stems give way before
	 * the decks or mixer are clipped (LESS keeps them at 12px from 800px). The wave row reads the same
	 * --rb-stemwave-stack-extra, so the stack can never be taller than its
	 * track and paint over the decks and mixer (was a fixed 3 rows against 5
	 * drawn: 24px per loaded row over the deck row). */
	.perf-root.show-stem-waveforms {
		--rb-stemwave-h: clamp(
			0px,
			calc((100vh - var(--rb-topbar-h) - 497px - 4 * var(--rb-waverow-h) - 103px) / (4 * var(--rb-stem-rows))),
			12px
		);
		--rb-stemwave-stack-extra: calc(var(--rb-stem-rows) * var(--rb-stemwave-h));
	}
	.perf-root.deck-layout-less.show-stem-waveforms {
		--rb-stemwave-h: clamp(
			0px,
			calc((100vh - var(--rb-topbar-h) - 249px - 2 * var(--rb-waverow-h) - 103px) / (2 * var(--rb-stem-rows))),
			12px
		);
	}

	/* Pin 862cd3 LESS mode: decks 3/4 collapse to 0 height in place (both
	 * WaveformStack's own `.less` rows and the `.deck-col [data-deck='3'/'4']`
	 * max-height rules below), so the OUTER grid's wavestack/deckarea row
	 * floors must shrink to match - otherwise the freed component-level
	 * height stays trapped inside grid tracks sized for the collapsed
	 * content instead of reaching the library row (`minmax(0, 1fr)` below,
	 * unchanged in both modes), which was exactly the bug this fixes: LESS
	 * hid deck 3/4 chrome but the library gained no vertical space.
	 * Wavestack: 2 waverows instead of 4 (only decks 1/2 are ever shown).
	 *
	 * Deck area / mixer row - LESSV-01 (the maintainer, Tue 6 Oct 2026): "The deck
	 * heights should be the same as for MORE. Only the central mixer needs
	 * re-arranging to keep it all fitting vertically." So this row is sized
	 * from MORE's own deck-area expression rather than from the mixer: MORE
	 * stacks two decks in its row with a 1px gap, so one MORE deck is
	 * (MORE row - 1px) / 2, and a LESS row of (MORE row + 1px) / 2 leaves deck
	 * 1/2 (deck 3/4 collapsed to 0 above them, plus the same 1px gap) exactly
	 * that tall at every window height. The MORE expression is repeated
	 * verbatim below, including its 4-row wavestack term, on purpose: LESS's
	 * own wavestack is 2 rows, and using it would size the decks taller than
	 * MORE's on a tall window. Floor: (497 + 1) / 2 = 249px, which is the
	 * one-deck height (248) plus the gap.
	 *
	 * The mixer then has to fit inside that row, which the old four-row LESS
	 * strip (173px) could not. ChannelStrip.svelte's LESS grid now puts TRIM,
	 * CUE and FILTER right of the HI/MID/LOW stack and the STEM chips in one
	 * row underneath, and hides R|M (LESSV-02), so the requirement is
	 *
	 *   toggle 17 + strip 121 + lower 76 + chrome 12 = 226px
	 *
	 * under the 249px floor (240px with all five stems, whose chip row wraps
	 * onto a second line); the slack goes to the channel fader, which is
	 * the one control meant to absorb height. "strip" is one ChannelStrip's
	 * natural LESS content height and "chrome" is `.rb-mixer`'s
	 * `padding: 6px 6px 4px` (10px vertical) plus the 1px-per-edge border
	 * `.rb-panel` supplies (theme.css); both count because the app runs
	 * box-sizing: border-box (app.css). channel-strip-less-floor.test.mjs
	 * derives every term from source and asserts each against this comment.
	 *
	 * History worth keeping, because both were bugs a mixer floor exists to
	 * stop: an uncounted mixer chrome once clipped the fader and its
	 * ChannelLevelMeter (Sol P1, comment 3963232874), and `.strip-head`'s
	 * height is the TALLER of `.ch-num` and the R/M `.cal-controls` group
	 * (issue #1578). R|M is now hidden in LESS only, at the maintainer's request, so the
	 * head row in LESS is `.ch-num` alone.
	 *
	 * The rendered proof (fader and meter unclipped, FILTER visible, deck 1
	 * the same height in both modes at 800, 900 and 1080px tall) is
	 * performance-less-mode-mixer-levels.spec.ts and
	 * performance-less-view-tidy.spec.ts. */
	.perf-root.deck-layout-less {
		--rb-wavestack-row: calc(2 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)) * var(--rb-wavestack-shown, 1));
		grid-template-rows:
			var(--rb-topbar-h)
			var(--rb-wavestack-row)
			minmax(
				249px,
				calc(
					(
							min(
								500px,
								calc(
									100vh - var(--rb-topbar-h) -
										4 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)) -
										272px
								)
							) + 1px
						) / 2 + var(--mixer-col-art-extra, 0px)
				)
			)
			minmax(0, 1fr);
	}

	/* LESSV-15737 (?less=a|b|c): candidate LESS layouts for the owner to pick, none
	 * the default. Each only moves space; no control shrinks below its LESS size. */
	.perf-root.deck-layout-less[data-less-mock='a'] {
		--rb-waverow-h: 24px;
	}
	.perf-root.deck-layout-less[data-less-mock='b'] {
		grid-template-areas:
			'topbar'
			'browser'
			'wavestack'
			'deckarea';
		grid-template-rows:
			var(--rb-topbar-h)
			minmax(0, 1fr)
			var(--rb-wavestack-row)
			249px;
	}
	.perf-root.deck-layout-less[data-less-mock='c'] {
		--rb-wavestack-row: 0px;
	}
	.perf-root.deck-layout-less[data-less-mock='c'] :global(.rb-wavestack) {
		display: none;
	}

	/* Issue #9432: right Option's large library. The wavestack shows one row
	 * per visible deck pair and the deck row sits at the LESS floor, so the
	 * library row takes the rest of the window. Last so it wins over the
	 * MORE, LESS and compact rules. */
	.perf-root.perf-root.large-library {
		--rb-wavestack-row: calc(2 * var(--rb-waverow-h) * var(--rb-wavestack-shown, 1));
		grid-template-rows:
			var(--rb-topbar-h)
			var(--rb-wavestack-row)
			249px
			minmax(0, 1fr);
	}

	/* PERF-UI-01 (issue #2303): at 1280x720 the MORE-mode leftover after
	 * topbar 28 + 4 * 43 waverows 172 + deck floor 497 is ~23px, which
	 * collapses the browser panel so playlist-all-tracks and track-row sit
	 * outside the viewport. Compact the wavestack only (four decks stay
	 * mounted; LESS already has spare height) so leftover is
	 * 720 - 28 - 88 - 497 = 107px. Breakpoint 799px leaves the 1280x800
	 * LIBUX-01 tests on the 43px waverow. Selector
	 * `.perf-root:not(.deck-layout-less)` so library-min-5-rows.test.mjs's
	 * brace-scoped `.perf-root {` / `.perf-root.deck-layout-less {`
	 * regexes stay exact. Compact rows are below the 34px lyric-lane
	 * floor, so WordLane is hidden rather than painting over the next row.
	 * TopBar shows the paired "WF hidden" compact lyric-status chip at this
	 * breakpoint so LYR staying on does not look like lyrics vanished. */
	@media (max-height: 799px) {
		.perf-root:not(.deck-layout-less) {
			--rb-waverow-h: 22px;
		}
		.perf-root:not(.deck-layout-less) :global(.word-lane) {
			display: none;
		}
	}

	/* LIBUX-11716 Compact decks (4-deck view only). one compact deck needs 223px;
	 * compact two-deck column needs 447px (header art + strip + main-row 113 +
	 * stems 16 + padding/gaps 16, with art/strip from compact tokens). Deck-area
	 * floor F = 452px covers the column and the compact mixer requirement. */
	.perf-root.rb-compact-decks:not(.deck-layout-less) {
		grid-template-rows:
			var(--rb-topbar-h)
			var(--rb-wavestack-row)
			minmax(
				452px,
				min(
					calc(452px + var(--mixer-col-art-extra, 0px)),
					calc(
						100vh - var(--rb-topbar-h) -
							4 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)) -
							272px
					)
				)
			)
			minmax(0, 1fr);
	}
	.perf-root.rb-compact-decks:not(.deck-layout-less) :global(.word-lane) {
		display: none;
	}

	/* TOPVIEW-01 List view: no waveforms. Only the wavestack track is
	 * multiplied by --rb-wavestack-shown (MORE, LESS and the large library), so it collapses to
	 * 0px and the library's 1fr row takes the height. The deck-area track's
	 * own expression keeps reading the real --rb-waverow-h and stem extra, so
	 * the decks and mixer are the same height in every view at every window
	 * height (Sol P1 4287872592; zeroing the row variables instead let a short
	 * window's deck track grow toward its 500px ceiling).
	 * PerfViewArea mounts nothing in this view, so nothing paints the 0px row. */
	.perf-root.perf-view-list {
		--rb-wavestack-shown: 0;
	}

	/* PGMIX-7692b under TOPVIEW-01: as tall as the wavestack track the current
	 * view collapses (0 in waveform view), from the same row variables as
	 * that track, so the mixer art trigger counts library rows as in
	 * waveform view and a view switch cannot toggle the art or resize the
	 * deck row. Keyed on the List view class, so the wavestack track stays
	 * the only reader of the shown/hidden multiplier. Absolutely positioned,
	 * so it takes no grid cell. */
	.wavestack-hidden-sizer {
		position: absolute;
		top: 0;
		left: 0;
		width: 0;
		height: 0;
		visibility: hidden;
		pointer-events: none;
	}
	.perf-root.perf-view-list .wavestack-hidden-sizer {
		height: calc(4 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)));
	}
	.perf-root.perf-view-list.deck-layout-less .wavestack-hidden-sizer {
		height: calc(2 * (var(--rb-waverow-h) + var(--rb-stemwave-stack-extra, 0px)));
	}

	/* TOPVIEW-04: the top bar's PAD toggle hides every deck's 2x4 hot-cue pad
	 * bank. The bank's UNDO button and the deck lyric strip stay. */
	.perf-root.pads-hidden :global(.cue-area > .bank) {
		display: none;
	}

	/* !important: the inline style="--rb-deck-layout-duration: ...ms" above
	 * carries higher precedence than a plain author rule (inline style is
	 * author-normal at effectively 1,0,0,0 specificity), so only an
	 * author-!important declaration - this one - can still force 0ms here. */
	@media (prefers-reduced-motion: reduce) {
		.perf-root {
			--rb-deck-layout-duration: 0ms !important;
		}
	}

	/* deck1/deck3 stacked left, mixer center, deck2/deck4 stacked right. */
	.deck-area {
		grid-area: deckarea;
		display: grid;
		grid-template-areas: 'decks-left mixer decks-right';
		/* --rb-mixer-w is the mixer column, set inline from mixerColumnPx():
		 * the S button (uiPrefs.mixer_stems) widens it 20% for the stem dials. */
		grid-template-columns: minmax(0, 1fr) var(--rb-mixer-w) minmax(0, 1fr);
		min-height: 0;
		column-gap: 3px;
		background: #0a0c10;
	}
	.deck-col {
		/* SKINLAYOUT-10203 (PLAN.md 2.4): the deck column is the size container the
		 * deck's compact/narrow tiers query (@container deck, in Deck.svelte). */
		container-type: inline-size;
		container-name: deck;
		display: flex;
		flex-direction: column;
		gap: 1px;
		min-height: 0;
		background: #0a0c10;
	}
	.deck-col:first-child {
		grid-area: decks-left;
		border-right: 1px solid #3d4652;
		padding-right: 0;
	}
	.deck-col:last-child {
		grid-area: decks-right;
		border-left: 1px solid #3d4652;
		padding-left: 0;
	}

	/* Pin 862cd3: deck 3/4's own column slot collapses in LESS - chrome
	 * only. <Deck deckId={3}/> and <Deck deckId={4}/> above stay mounted
	 * unconditionally; this only clips their rendered box to 0 height via
	 * their own [data-deck] root (Deck.svelte already sets that attribute
	 * and already uses overflow: hidden - see technically-working-hotkeys.ts'
	 * EDGE_REGION_SELECTOR comment for the same convention). The always-on
	 * 600px ceiling (deck 1/2 never match this selector, so they are
	 * unaffected) is what gives max-height something finite to transition
	 * from - transitioning from an unconstrained natural height does not
	 * animate. 600px is comfortably above the deck's documented ~248px
	 * floor, so MORE mode's rendered height is unchanged. */
	.deck-col :global([data-deck='3']),
	.deck-col :global([data-deck='4']) {
		max-height: 600px;
		overflow: hidden;
		transition:
			max-height var(--rb-deck-layout-duration, 200ms) ease,
			opacity var(--rb-deck-layout-duration, 200ms) ease;
	}
	.perf-root.deck-layout-less .deck-col :global([data-deck='3']),
	.perf-root.deck-layout-less .deck-col :global([data-deck='4']) {
		max-height: 0;
		/* LESSV-01: `.rb-deck`'s 4px+4px block padding survives max-height: 0
		 * under border-box, which left deck 3/4 8px tall and deck 1/2 8px
		 * SHORTER than in MORE. Zeroing it makes the collapse exact. */
		padding-block: 0;
		opacity: 0;
		pointer-events: none;
	}

	/* LESSV-02 / LESSV-05 (the maintainer, Tue 6 Oct 2026): LESS hides the less
	 * important library controls, and the playlist Set name/Set bar lives
	 * behind MORE ("unclear how to use it, hide it somewhere for now").
	 * Hidden, never removed: the elements stay mounted, so MORE shows them
	 * unchanged and the find-replace, bulk-edit and playlist-sets API routes
	 * agents use are untouched (performance-less-view-tidy.spec.ts drives
	 * them while hidden). Done here, from the one place that owns the
	 * MORE/LESS class, so BrowserPanel and PlaylistSetTabs need no LESS prop.
	 * MyTags stays: the maintainer named Find & Replace and bulk edit only. Since LIBUX-49
	 * the three live in the library pencil menu, which marks the two it hides
	 * with data-less-hidden. */
	.perf-root.deck-layout-less :global(.edit-menu-list > [data-less-hidden]),
	.perf-root.deck-layout-less :global([data-testid='playlist-set-tabs']) {
		display: none;
	}

	/* LIBUX-05 "Technically-working mode": each region hides behind
	 * opacity + pointer-events (never a wrapper around a child component's
	 * own grid-area root - see technically-working.svelte.ts for why) until
	 * its edge is hovered, Opt is held for the "no obvious home" group, or a
	 * peek/inactive state forces everything back. Grid placement is
	 * untouched, so this never risks the deck/mixer/browser layout above.
	 *
	 * The grid CONTAINERS (.perf-root, .deck-area) paint their own opaque
	 * background regardless of which children are visible, so opacity alone
	 * on the children left a solid rectangle over the whole window even with
	 * every region hidden - the "can DJ whilst working" vibe needs the empty
	 * space to actually go transparent and click-through, not just its
	 * content. Revealed regions keep their own panel backgrounds (unchanged
	 * below) so they stay readable; only the gaps around them clear. */
	.perf-root.tw-active {
		background: transparent;
		pointer-events: none;
	}
	.perf-root.tw-active .deck-area,
	.perf-root.tw-active .deck-col {
		background: transparent;
	}
	/* LIBUX-30: a hidden region takes its separator rules with it. The deck
	 * columns' inner borders and the wave stack's bottom border belong to the
	 * containers, not to the [data-deck] children the opacity rules below
	 * hide, so they stayed painted and overlay mode showed a wireframe: one
	 * rule across the window and two down the mixer's sides. Each comes back
	 * with its own edge (hover or peek), never before. */
	.perf-root.tw-active:not(.tw-left-visible) .deck-col:first-child,
	.perf-root.tw-active:not(.tw-right-visible) .deck-col:last-child,
	.perf-root.tw-active:not(.tw-top-visible) :global(.rb-wavestack) {
		border-color: transparent;
	}
	.perf-root.tw-active :global(.rb-browser),
	.perf-root.tw-active :global(.rb-topbar),
	.perf-root.tw-active :global(.rb-mixer) {
		opacity: 0;
		pointer-events: none;
		transition: opacity 180ms ease-out;
	}
	.perf-root.tw-active.tw-no-animate :global(.rb-browser),
	.perf-root.tw-active.tw-no-animate :global(.rb-topbar),
	.perf-root.tw-active.tw-no-animate :global(.rb-mixer) {
		transition: none;
	}
	/* Per-deck, not per-edge (LIBUX-05: "only for the decks actually in
	 * use") - .deck-col/.rb-wavestack own no visibility of their own
	 * anymore, each [data-deck] child (Deck.svelte's own root, WaveRow's own
	 * root) hides or reveals independently so a hover only surfaces the
	 * deck(s) actually loaded, not its unloaded column-mate or an empty
	 * waveform row. */
	.perf-root.tw-active .deck-col :global([data-deck]),
	.perf-root.tw-active :global(.rb-wavestack [data-deck]) {
		opacity: 0;
		pointer-events: none;
		transition: opacity 180ms ease-out;
	}
	.perf-root.tw-active.tw-no-animate .deck-col :global([data-deck]),
	.perf-root.tw-active.tw-no-animate :global(.rb-wavestack [data-deck]) {
		transition: none;
	}
	.perf-root.tw-active.tw-deck1-visible .deck-col :global([data-deck='1']),
	.perf-root.tw-active.tw-deck2-visible .deck-col :global([data-deck='2']),
	.perf-root.tw-active.tw-deck3-visible .deck-col :global([data-deck='3']),
	.perf-root.tw-active.tw-deck4-visible .deck-col :global([data-deck='4']),
	.perf-root.tw-active.tw-wave1-visible :global(.rb-wavestack [data-deck='1']),
	.perf-root.tw-active.tw-wave2-visible :global(.rb-wavestack [data-deck='2']),
	.perf-root.tw-active.tw-wave3-visible :global(.rb-wavestack [data-deck='3']),
	.perf-root.tw-active.tw-wave4-visible :global(.rb-wavestack [data-deck='4']) {
		opacity: 1;
		pointer-events: auto;
	}
	/* TOPVIEW-02/03: a phase view stands in for the wave stack in the top
	 * region, so it hides and returns with the top edge as one region (Sol P1
	 * 4301008516 on #6824); it has no per-deck rows to reveal one by one. */
	.perf-root.tw-active :global(.rb-phase-view) {
		opacity: 0;
		pointer-events: none;
		transition: opacity 180ms ease-out;
	}
	.perf-root.tw-active.tw-no-animate :global(.rb-phase-view) {
		transition: none;
	}
	.perf-root.tw-active.tw-top-visible :global(.rb-phase-view) {
		opacity: 1;
		pointer-events: auto;
	}
	.perf-root.tw-active.tw-bottom-visible :global(.rb-browser) {
		opacity: 1;
		pointer-events: auto;
	}
	.perf-root.tw-active.tw-homeless-visible :global(.rb-topbar),
	.perf-root.tw-active.tw-homeless-visible :global(.rb-mixer) {
		opacity: 1;
		pointer-events: auto;
	}
	/* Opt-held reveal reads over a full translucent backdrop so the homeless
	 * group stays readable against whatever else is still hidden underneath.
	 * Gated on tw-opt-reveal specifically, never tw-homeless-visible: that
	 * class is ALSO true while peeking (Ctrl+R held), where every region is
	 * already fully visible (isDeckSlotVisible/isEdgeVisible both return true
	 * while peeking) - a backdrop there would dim the very content peek
	 * exists to bring back into full view. */
	.perf-root.tw-active.tw-opt-reveal::before {
		content: '';
		position: fixed;
		inset: 0;
		z-index: 30;
		background: rgba(0, 0, 0, 0.55);
		pointer-events: none;
	}
	.perf-root.tw-active :global(.rb-topbar),
	.perf-root.tw-active :global(.rb-mixer) {
		position: relative;
		z-index: 31;
	}
</style>
