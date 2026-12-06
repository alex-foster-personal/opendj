<script lang="ts">
	import {
		_pingBackend,
		_pingFrontend,
		appUiDot,
		coverageTimeoutDot,
		createLivenessTracker,
		isCoverageTimeout,
		lastEngineAnswerAtMs,
		publishHealthStatusDots,
		spotifySoftDetail
	} from '$lib/rb/browser-health-probes';
	// Build unit: browser (COMPONENT-MAP 1.5, SCREENSHOT-SPEC 5).
	// Layout: icon rail (inert) | playlist tree (real: /playlists + /health
	// counts - OUR numbers) | 4-pane track list. Rows arrive FULLY HYDRATED
	// from the listing payloads (shared contract 1/4 - no more 29x per-row
	// GET fan-out, no per-row /anlz for strips; /anlz is deck-load only).
	// Lazy per-visible-row fetch remains ONLY for rb-meta (artwork flag +
	// genre/streaming fallback on All Tracks rows). Editable ratings via
	// PATCH + If-Match; client-side search + sort; FR-1 broken-link
	// graying + 'Hide broken links' toggle persisted in prefs.svelte.ts.
	import { replaceState } from '$app/navigation';
	import { fetchHistoryDay } from '$lib/history/history-api';
	import { historyNightDate, historyNightNode, historyNightRows } from '$lib/history/history-night-pane';
	import * as tagList from '$lib/tag-list/tag-list-ops.svelte';
	import { fetchFolderTracks } from '$lib/explorer/explorer-api';
	import { explorerFolder, explorerFolderNode, explorerFolderRows } from '$lib/explorer/explorer-pane';
	import { onMount, tick, untrack } from 'svelte';
	import { viewportFloatingPopover } from '$lib/ui/clamp-to-viewport';
	import StemCacheHealthDot from './StemCacheHealthDot.svelte';
	import { isPageGoingAway } from '$lib/api/lifecycle-abort';
	import { getConnectionState, subscribeKind, subscribeResync } from '$lib/api/events-bus';
	import { subscribeTracksRefreshRequest } from '$lib/rb/tracks-refresh-request';
	import { shouldRunLibraryFallbackPoll } from '$lib/rb/app-posture';
	import { isTransientNetworkError } from '$lib/telemetry-network-noise';
	import {
		ConflictError,
		RbApiError,
		decodePreviewStrip,
		fetchRbMeta,
		fetchRelatedTracks,
		getHealth,
		getTrack,
		listPlaylistsHydrated,
		listTracksHydrated,
		patchTrack,
		searchCollection,
		vocalsOf
	} from '$lib/rb/api-rb';
	import { getSmartlistTracks, type SmartlistSummary } from '$lib/rb/api-smartlists';
	import {
		SMARTLIST_PREVIEW_CAP,
		smartlistMatchIsTruncated
	} from '$lib/rb/smartlist-preview';
	import { midiLoadRow, nextMidiSelection } from './browser/browser-midi-selection';
	import { browserGridColumns } from './browser/browser-layout';
	import { planSplitRight, splitDropRefusal, splitPanes } from './browser/split-column';
	import { TRACK_STABLE_MIME } from '$lib/rb/track-drag.svelte';
	import { builtTitle } from '$lib/rb/planned-explainers';
	import { removeMissingTracks } from '$lib/reconcile-api';
	import { instantDoubleCommand, locateDecision } from '$lib/rb/browser-navigation';
	import { getRecentDeck } from '$lib/rb/recent-deck';
	import { getIngestCoverage } from '$lib/rb/api-ingest';
	import { normalizeRating } from '$lib/rating';
	import { createReconcileSummaryRefresh } from '$lib/rb/reconcile-summary-refresh';
	import {
		coverageDot as _coverageDot,
		createCoverageRefresh,
		HEALTH_REFETCH_MS,
		libraryHealthDot as _computeLibraryHealthDot,
		unknownDot as _unknownDot,
		type LibraryHealthDot
	} from '$lib/rb/library-health-dots';
	import {
		refreshLoadedDeckVocalsIfNeeded,
		subscribeLoadedDeckVocalsRefresh
	} from '$lib/rb/loaded-deck-vocals-refresh';
	import { subscribeStemsAndVocalsLibraryRefresh } from '$lib/rb/library-row-assets-refresh';
	import { subscribeLibraryAnalysisRefresh } from '$lib/rb/library-analysis-refresh';
	import {
		fetchHistorySession,
		historySessionAddress,
		historySessionLabel,
		historySessionNode,
		plannedTitle,
		anyDeckPlaying,
		createPlayingGate,
		resolveRowMarkerAnlz,
		resolveRowPreviewStrip,
		resolveRowStripLoading,
		resolveRowVocals,
		isAppropriateNext,
		compatibleRowKeyShift,
		resolveSearchFilterFallback,
		selectSearchFilterFallback,
		libraryJobsStore,
		LibraryJobsChrome,
		type NextOnlyRef,
		completeLibraryUsable,
		recordOpenToLibraryRows,
		formatReplaceStateUrl,
		addToPlaylistToastMessage,
		appendTracksToPlaylist,
		removeFromLibrary,
		isCurrentBrowserSearch,
		reportBrowserSearchResult,
		subscribeBrowserSearch,
		type BrowserSearchRequest,
		isLibraryPanelsCollapsed,
		noteVisibleLibraryRowCount,
		setLibraryPanelsCollapsed,
		settledLibraryRowCount,
		createAutoPlayFeedSnapshot,
		getAutoPlayRankOf,
		setAutoPlayTrackFeed,
		stepAutoPlayBrowserFeed,
		getSpotifyPendingTracks,
		type SpotifyPendingTrack,
		fillAllTracksFromIndex,
		fillAllTracksPane,
		rowsForIndex,
		clearPlaylistRowCache,
		fillPlaylistPane,
		fillAutolistPane,
		autolistNode,
		isAutolistId,
		isInboxPlaylistId,
		AUTOLIST_ID,
		queryAutolists,
		emptyAutolistSelection,
		hasAutolistSelection,
		type AutolistSelection,
		ensureAudioPrefetch,
		clearSelection,
		pruneSelection,
		libraryAudioLoadRefusal,
		rowFromListWire as _rowFromListWire,
		rowFromIndexWire as _rowFromIndexWire,
		carryPaintedRowAssets,
		rowFromPlaylistWire as _rowFromPlaylistWire,
		applySettledAvailability,
		isTransientListingBusy,
		startPendingSettle,
		PlaylistSetTabs,
		loadComponentRouteList,
		setRoutesView,
		usbPaneSource,
		isRemovedStickRow,
		registerBrowseAdapter,
		createBrowserKeyboard,
		createLibraryEditKeys,
		openIoView,
		PairingIndex,
		PairingGraph,
		subscribePairingsChanged,
		pairingOutageToaster,
		loadCompatibleFilterPopover,
		loadLibraryKeyFilterPopover,
		loadTrackClipboard,
		selectAllRows,
		loadBrowserConfirmDialog,
		loadNamePromptDialog,
		paneLoadState,
		untilSelectionLands,
		LIBRARY_FILTER_LABELS
	} from './browser/browser-panel-support';
	import {
		openUsbPanel,
		usbDetectPulseActive,
		usbDetectPulseIds
	} from '$lib/rb/usb-tracker.svelte';
	import type {
		PlaylistSummaryHydrated,
		PlaylistTrackRowWire,
		SearchHitWire,
		Vocals
	} from '$lib/rb/api-rb';
	import type { DeckId, DeckLoadOptions } from '$lib/rb/deck-slots';
	import { deckLoadEditWindow } from '$lib/rb/deck-load-edit-window';
	import type { PlaylistNode, RbMeta } from '$lib/rb/library-types';
	// Deck state remains engine-owned; real load interactions route through
	// the same validated dispatcher exposed to browser agents.
	import { deckStates as decks, DECK_IDS, mixerState } from '$lib/rb/audio-engine.svelte';
	import {
		createFilterDebounce,
		recordCollectionSearchTiming,
		recordFilterDropped,
		recordFilterTimingOnPaint,
		recordLibraryLoadTiming,
		recordPlaylistSwitchFirstRowsMs,
		recordPlaylistTreeReadyMs,
		measurePlaylistTreeReadyMs
	} from '$lib/rb/library-perf';
	import type { FilterDebounce, FilterSettle } from '$lib/rb/library-perf';
	import {
		dispatchPerformanceCommand,
		performanceCommandStatus,
		recordDeckLoadRefusal,
		registerPerformanceBrowserAdapter,
		runPerformanceCommandFromUi, silencePreviewForUserLoad
	} from '$lib/rb/performance-ipc.svelte';
	import { DECK_LOAD_ERROR_TOAST_MS } from '$lib/rb/deck-load-context';
	import {
		captureSelectorRefreshSnapshot,
		restoreSelectorFocusAfterRefresh,
		type SelectorRefreshSnapshot
	} from '$lib/keyboard/selector-register';
	import { requestBrowserSearch } from '$lib/rb/browser-search';
	import SpinnerIcon from './browser/SpinnerIcon.svelte';
	import {
		BLANK_PLAYLIST_GRACE_MS,
		DEFAULT_PLAYLIST_NAME,
		clearPlaylistCreateGrace,
		collectBlankPlaylistDeletes,
		createPlaylist,
		deletePlaylist,
		duplicatePlaylist,
		getPlaylistTracksEtag,
		transferPlaylistTracks,
		isWithinCreateGrace,
		markPlaylistCreateGrace,
		PlaylistConflictError,
		patchPlaylist,
		putPlaylistTreeOrder,
		removePlaylistItems,
		renamePlaylist,
		replacePlaylistTracks
	} from '$lib/rb/playlist-write';
	import { reorderItemIdsViaMove } from '$lib/rb/playlist-shuffle';
	import { fetchOpenDjPlayCounts } from '$lib/plays/play-counter';
	import type { PlaylistShuffleDeps } from './browser/track-context-menu';
	import { wireHistoryBrowserMenu } from '$lib/history/history-browser-menu';
	import {
		removeRowsInPlace,
		restorableRemoval,
		restoreRowsInPlace,
		type RowRemoval
	} from './browser/pane-row-removal';
	import {
		registerPlaylistUndoRestorer,
		undoPlaylistFromChrome
	} from '$lib/rb/playlist-history-chrome.svelte';
	import {
		removedTracksToastMessage,
		TRACK_CRUD_TOAST_GROUP,
		type PendingHistoryRestore
	} from '$lib/rb/playlist-history-apply';
	import type { PlaylistHistoryEntry } from '$lib/rb/playlist-history';
	import { trackRowKey } from './browser/track-table-keyboard';
	import {
		compareTreeOrder,
		withFolderSeq,
		createLatestRead,
		createTreeOrderWriter,
		movePlaylistInOrder,
		nameSortedIds,
		treeOrderIds,
		type DropPlace
		// Through browser-panel-support so BrowserPanel's import fan-out stays
		// at main's figure (frontend.max_fan_out ratchet).
	} from './browser/browser-panel-support';
	import {
		bootPlaylistsPrefetch,
		bootTracksPrefetch,
		canBootAllTracksEarly,
		bootListingWalkSettled,
		fetchBootTracksFirstPage,
		heldAllTracksIndex,
		loadAllTracksIndex,
		invalidateLibraryIndex,
		onLibraryIndexReplaced,
		LIBRARY_BOOT_PAGE_SIZE,
	} from '$lib/rb/library-boot-hydration';
	// Re-exported by browser-panel-support so BrowserPanel's import fan-out
	// stays at main's figure (frontend.max_fan_out ratchet).
	import {
		fetchPlaylistFirstPage,
		prefetchPlaylistFirstPage,
		prefetchPlaylistTreeIntent,
		invalidatePlaylistFirstPage,
		invalidateAllPlaylistFirstPages,
		computeNextOnlyRef,
		nextOnlyReferenceDeck,
		energyIn,
		compatibleEnergyNote,
		bpmConfidenceIn,
		peekLibraryIndex,
		compatibleKeyChecked,
		openUsbExport,
		UsbExportScreenLoader
	} from './browser/browser-panel-support';
	import { bootScheduler } from '$lib/rb/boot-scheduler';
	import { noteLibraryViewport } from '$lib/rb/library-song-capacity.svelte';
	import {
		rememberSpotifyRecent,
		setConfirmPref,
		setHideBrokenLinks,
		setLastPlaylist,
		setLibraryDensity,
		setSectionCollapsed,
		setSortWithinSections,
		setPlaylistTreeWidth,
		setNextOnlyFilter,
		setAvailableOfflineFilter,
		setRemixesFilter,
		setVocalsFilter,
		setLibraryKeyFilter,
		uiPrefs,
		PLAYLIST_TREE_WIDTH_MAX,
		PLAYLIST_TREE_WIDTH_MIN
	} from '$lib/rb/prefs.svelte';
	import {
		formatHideBrokenCheckboxTooltip,
		hydrateRuntimePolicy,
		playlistMostlyBroken
	} from '$lib/rb/runtime-policy.svelte';
	import { PREVIEW_SUPERSEDED, previewCue, previewCueSeek, stopPreviewCue } from '$lib/player/preview-cue.svelte';
	import { pushToast, TOAST_DEFAULT_MS } from '$lib/stores.svelte';
	import type { UploadFileResult } from '$lib/rb/api-ingest';
	import {
		collectDroppedAudioFiles,
		collectDroppedFolderName
	} from '$lib/rb/ingest-drop-files';
	import {
		ingestFolderToNewPlaylist,
		type PossibleDupDecision
	} from '$lib/rb/playlist-folder-drop';
	import PlaylistFolderDupModal from './PlaylistFolderDupModal.svelte';
	import AddToPlaylistPicker from './browser/AddToPlaylistPicker.svelte';
	import { createPlaylistFromSelection, inboxFiledToastMessage, playlistDropPlan, writablePlaylistNodes } from '$lib/rb/add-to-playlist';
	import { requestTreeRename } from './browser/tree-playlist-rename.svelte';
	import {
		confirmRemoveFromLibrary,
		removeFromLibraryToastMessage
	} from '$lib/components/rb/browser/track-library-menu';
	import BuildIdentity from './BuildIdentity.svelte';
	import ConnDotsStrip from './ConnDotsStrip.svelte';
	import type { SoftDotState } from '$lib/rb/conn-dot-tips';
	import { detectRekordbox } from '$lib/setup/setup-api';
	import { getSpotifyConnectStatus } from '$lib/rb/spotify-account-api';
	import RecommendedSection from './RecommendedSection.svelte';
	import SuggestNextStrip from './SuggestNextStrip.svelte';
	import {
		beginPendingLoadPlay,
		clearPendingLoadPlay,
		consumePendingLoadPlay,
		markLoadSpanningPress,
		pickDoubleClickDeck,
		type DeckSlotState
	} from '$lib/rb/deck-slots';
	import TrackEditModals from './TrackEditModals.svelte';
	import LibraryHeaderTools from './browser/LibraryHeaderTools.svelte';
	import SetTargetReadout from './browser/SetTargetReadout.svelte';
	import PlaylistSummaryLine from './browser/PlaylistSummaryLine.svelte';
	import { setTargetState } from '$lib/rb/set-target-state.svelte';
	import { playlistSummaryState } from '$lib/rb/playlist-summary-state.svelte';
	import PerformanceRecorderRail from './browser/PerformanceRecorderRail.svelte';
	import PaneTabs from './browser/PaneTabs.svelte';
	import { paneTabInfo } from './browser/pane-tab-title';
	import InboxExplanation from './browser/InboxExplanation.svelte';
	import RelatedCriteriaPopover from './browser/RelatedCriteriaPopover.svelte';
	import RelatedTracksList from './browser/RelatedTracksList.svelte';
	import { createRelatedTracks } from './browser/related-tracks.svelte';
	import { createLibraryTabsController } from './browser/library-tabs-controller';
	import { serializeLibraryTabs } from '$lib/rb/library-tabs';
	import {
		applyDecodedStripAcrossPanes,
		canMutatePlaylist,
		createPaneStore,
		derivePlaylistDeckMembership,
		derivePlaylistPaneOpenCounts,
		filterRows,
		getHealthAtBoot,
		getHealthFreshWithRetry,
		installBrowserSortIpc,
		makeClientRowProvider,
		multiPanePlaylistIds,
		reconcileBootSnapshot,
		canAddPaneSlot,
		MAX_PANE_SLOTS,
		reorderPanesInPlace,
		parseLv1,
		resolveBootPlaylist,
		resolveNewTabIndex,
		shouldRetryBootPane,
		writeLv1,
		reorderBlockedReason,
		applyLibraryFilters,
		applyLibraryKeyFilter,
		selectedRowKeyIn,
		sortRows,
		updateRowAcrossPanes,
		visibleRowsOf,
		vocalsFilterCounts,
		vocalsFilterTitle,
		collectionSearchEmptyMessage
	} from './browser/pane-contract.svelte';
	import type {
		BrowserRow,
		PaneStore,
		PlaylistDragPayload,
		SortKey
	} from './browser/pane-contract.svelte';
	import {
		hasActiveLibrarySearchFilters,
		shouldOfferEmptySearchClearFilters
	} from './browser/library-search-empty-recovery';
	import { runLibraryRefreshPass } from './browser/library-refresh-pass';
	import LibraryNav from './browser/LibraryNav.svelte';
	import {
		fetchMissingTrackRows,
		isMissingTracksId,
		MISSING_TRACKS_ID,
		MISSING_TRACKS_RETENTION_EXPLANATION,
		missingTracksNode
	} from './browser/missing-tracks';
	import LibraryLoadIndicator from './browser/LibraryLoadIndicator.svelte';
	import SessionPlayedBanner from './browser/SessionPlayedBanner.svelte';
	import { recordSessionPlayed, sessionPlayed } from '$lib/rb/session-played.svelte';
	import SaveOrderButton from './browser/SaveOrderButton.svelte';
	import { orderDiffers, saveOrderItemIds, savePlaylistOrder } from '$lib/library/save-order';
	import {
		arrangeSections,
		loadSections,
		SectionSortBar,
		sectionActions,
		sectionsOf,
		sectionsVisible,
		sectionWriteMessage,
		watchSections
	} from '$lib/library/section-table';
	import SelectionPlayedLength from './browser/SelectionPlayedLength.svelte';
	import { applyOptimisticEntriesMove } from '$lib/library/entries-move-local';
	import { showSectionsLocally } from '$lib/library/playlist-sections-store.svelte';
	import LyricSearchResults from './browser/LyricSearchResults.svelte';
	import SearchBox from './browser/SearchBox.svelte';
	import TrackTable from './browser/TrackTable.svelte';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { libraryPaneSelectorId, libraryPaneSelectorKind } from './waveform-library-selector-ids';
	import MyTagPane from './browser/MyTagPane.svelte';
	import { myTagPaneGroups, myTagToggleWrite, type MyTagPaneTag } from './browser/mytag-pane-state';
	import { applyTagChange, ensureTagsLoaded, tagState } from '$lib/rb/library-tags.svelte';
	import OffloadProgress from '$lib/offload/OffloadProgress.svelte';
	import { rowIsOffloaded } from './browser/browser-row-wire';
	import { offloadOps } from '$lib/offload/offload-ops.svelte';
	import {
		ensureAnlzPrefetch,
		getAnlzEntry,
		isAnlzEntryUsable,
		registerAnlzConsumer,
		resolveDisplayedAnlz,
		unregisterAnlzConsumer
	} from './wave/anlz-cache.svelte';
	import { requestGenreInferOnAttention } from '$lib/rb/genre-infer-on-attention';
	/** The Spotify source panel, lazy: the account listing and the side player
	 * stay off the library first paint until the Spotify source is first shown.
	 * A failed load is shown in the panel's place and retried on the next visit. */
	let SpotifySourcePanel = $state<typeof import('./browser/SpotifySourcePanel.svelte').default | null>(null);
	let spotifyPanelLoad: Promise<void> | null = null;
	let spotifyPanelError = $state<string | null>(null);
	/** Issue #11466: popover shells stay off /performance first paint until after boot. */
	let CompatibleFilterPopover = $state<
		Awaited<ReturnType<typeof loadCompatibleFilterPopover>>['default'] | null
	>(null);
	let LibraryKeyFilterPopover = $state<
		Awaited<ReturnType<typeof loadLibraryKeyFilterPopover>>['default'] | null
	>(null);
	/** PLAYS-9745: the History source (rail stopwatch) holds the tree slot while
	 * open; lazy like the Spotify panel so it stays off the first paint. */
	let historyOpen = $state(false);
	let HistorySourcePanel = $state<typeof import('./browser/HistorySourcePanel.svelte').default | null>(null);
	let historyPanelError = $state<string | null>(null);
	/** Issue #9747: the Explorer source (rail folder) holds the tree slot while
	 * open; lazy like the History panel so it stays off the first paint. */
	let explorerOpen = $state(false);
	let ExplorerSourcePanel = $state<typeof import('./browser/ExplorerSourcePanel.svelte').default | null>(null);
	let explorerPanelError = $state<string | null>(null);
	/** SC-16800: the SoundCloud source (rail cloud) holds the tree slot while open; lazy. */
	let soundcloudOpen = $state(false);
	let SoundcloudSourcePanel = $state<typeof import('./browser/SoundcloudSourcePanel.svelte').default | null>(null);
	let soundcloudPanelError = $state<string | null>(null);
	/**
	 * LIBWS-01/04/06: set only by the Library workspace (CrateDesk): selection
	 * goes out via `publish`, deck loads go to Gig via `loadToDeck`, strip
	 * clicks and double-clicks play via its engine-free `preview`. A prop
	 * keeps the browser off the workspace module (frontend.max_fan_out). */
	interface BrowserLibraryHost {
		publish(ids: readonly string[], rows: readonly BrowserRow[], paneTitle: string): void;
		loadToDeck(row: LoadableRow, deck: DeckId | null): void;
		preview(row: LoadableRow, ratio: number): void;
	}
	let { library = null }: { library?: BrowserLibraryHost | null } = $props();
	// track-list-virtualization: TrackTable now DOM-virtualizes its render,
	// so panes no longer cap fetches at 500 rows - All Tracks walks every
	// cursor page (PAGE_SIZE is a per-request page size, not a result cap);
	// playlists were never fetch-capped (getPlaylistHydrated already
	// returns the full membership in one call), only client-sliced - that
	// slice is gone too (see _fetchPlaylistRows).
	const PAGE_SIZE = LIBRARY_BOOT_PAGE_SIZE;
	// Whole-collection FTS5 search stays hard-capped (unrelated to the
	// fetch-cap removal above): a global text query over the whole library
	// is a separate, ranked result set, not a browsable pane listing.
	const MAX_SEARCH_ROWS = 200;
	function playlistBrokenCount(p: PlaylistSummaryHydrated): number {
		if (p.available_count < 0) return 0;
		return p.track_count - p.available_count;
	}

	// Pane state lives in the typed contract (pane-contract.svelte.ts):
	// 4 independent PaneStore instances - selection, search, sort, and
	// scroll cursor per pane survive tab switches. Only the active pane
	// is mounted (one TrackTable) - a deliberate perf choice, kept.
	// $state so opening/closing a tab (push/splice) re-renders the strip.
	const panes: PaneStore[] = $state([createPaneStore()]);
	let activePane = $state(0);
	/** IOPIN-01: ownership is application state, not incidental DOM focus
	 * (focus zone, deck target and double-Enter live in browser-keyboard). */
	const browserKeys = createBrowserKeyboard({
		selectedId: () => panes[activePane].selected_id,
		activePane: () => activePane,
		moveTrackSelection: (delta) => _moveMidiSelection(delta),
		searchFocused: () => searchFocused,
		searchMode: () => searchMode,
		openSearchMode: (mode) => openSearchMode(mode),
		loadSelectedToDeck: (deck) => _loadSelectedToDeck(deck),
		instantDouble: (from, to) => _instantDouble(from, to),
		locateRecentDeckTrack: () => _locateRecentDeckTrack()
	});
	// LIBUX tabs: close / Cmd+T/W/Shift+[ ] / persist to ui-prefs / agent replay.
	const libraryTabs = createLibraryTabsController({
		panes,
		activePane: () => activePane,
		setActivePane: (index) => (activePane = index),
		newPane: createPaneStore,
		isKnownPlaylist: (id) => id === 'all' || treeNodes.some((n) => n.playlist_id === id),
		nodeFor: (id, name) =>
			_nodeForNav({ playlist_id: id, playlist_name: name, search: '', selected_id: null, scroll_top: 0 }),
		loadPane: _loadPane,
		report: (message) => pushToast(message, 'error'),
		warn: (message) => pushToast(message, 'warn')
	});
	$effect(() => libraryTabs.persistSoon(serializeLibraryTabs(panes, activePane)));
	let browseScrollRevision = 0;
	let browseScroll = $state<{ order: number; direction: -1 | 1; revision: number } | null>(null);
	let openModal = $state<'bulk-edit' | 'find-replace' | 'mytag' | null>(null);
	let modalEtags = $state<Record<string, string>>({});
	let playlists = $state<PlaylistSummaryHydrated[]>([]);
	let allTracksCount = $state<number | null>(null);
	// Bumped every time something OTHER than _init() writes allTracksCount or
	// playlists respectively, so _init()'s boot Promise.all can tell whether
	// its own snapshot of EACH field is still the freshest once it resolves.
	// Two separate counters, not one shared epoch: _refreshLibraryRowsOnce
	// writes these two fields at different times within the same call (
	// _refreshPlaylists() first, the health re-read after), so a single
	// shared epoch bumped by either write made a playlists-only write during
	// _init()'s boot read discard _init()'s own, still-uncontested health
	// snapshot - the boot pane then read a stale/null allTracksCount and
	// _restoreBootPane() treated a non-empty library as empty (PR #1656
	// review round 11, P2 BLOCKING). See reconcileBootSnapshot's doc comment
	// for the race this guards.
	let _healthWriteEpoch = 0;
	let _playlistsWriteEpoch = 0;
	let allTracksNonBrokenCount = $state<number | null>(null);
	// A failed pairing lookup is unknown, not empty: say so instead of
	// silently dropping the purple underlines (Sol P1, PR #4014).
	// One outage, one toast (Sol P1, #6062): either store can fail on its own, so
	// the outage is the graph's error or the index's, whichever is set. The toast
	// fires when an outage starts and not again while it lasts.
	const pairingIndex = new PairingIndex();
	// PAIR-09: every pairing, for the zigzag edge on each paired row.
	const pairingGraph = new PairingGraph();
	const pairingOutage = pairingOutageToaster((message) => untrack(() => pushToast(message, 'error')));
	$effect(() => pairingOutage(pairingGraph, pairingIndex));
	let browserConfirmOpen = $state(false);
	// PLNAME-16491: one pending name request; a new one cancels the old.
	let namePrompt = $state<{ title: string; initial: string; resolve: (name: string | null) => void } | null>(null);
	let NamePromptDialog = $state<Awaited<ReturnType<typeof loadNamePromptDialog>>['default'] | null>(null);
	function askPlaylistName(title: string, initial: string): Promise<string | null> {
		namePrompt?.resolve(null);
		return new Promise((resolve) => {
			namePrompt = { title, initial, resolve };
			if (NamePromptDialog !== null) return;
			loadNamePromptDialog().then(
				(module) => (NamePromptDialog = module.default),
				(exc: unknown) => {
					namePrompt = null;
					resolve(null);
					pushToast(`The name dialog failed to load: ${String(exc)}. Reload to retry.`, 'error');
				}
			);
		});
	}
	function settleNamePrompt(name: string | null): void {
		const pending = namePrompt;
		namePrompt = null;
		pending?.resolve(name);
	}
	// The confirm dialog renders only after a delete or drop asks, so it loads on
	// first use instead of riding the /performance route's eager bundle budget.
	let BrowserConfirmDialog = $state<
		Awaited<ReturnType<typeof loadBrowserConfirmDialog>>['default'] | null
	>(null);
	/** `cancelled`: superseded by a newer confirm before the user answered. */
	type BrowserConfirmChoice = { ok: boolean; remember: boolean; setDefault: boolean; cancelled?: true };
	let browserConfirmPending = $state<{
		title: string;
		message: string;
		primaryLabel: string;
		secondaryLabel: string;
		showDefault: boolean;
		resolve: (value: BrowserConfirmChoice) => void;
	} | null>(null);
	let allTracksBrokenCount = $state<number | null>(null);
	let allTracksReconcileError = $state<string | null>(null);
	/** The reconcile summary's per-machine breakdown; 'unknown' when the
	 * engine answered without one, null until the first answer lands. */
	let libraryAvailability = $state<unknown>(null);
	let playlistsLoading = $state(true);
	let playlistsError = $state<string | null>(null);
	let source = $state<'collection' | 'spotify'>('collection');
	let spotifySelectedId = $state<string | null>(null);
	let urlPlaylistId: string | null = null;
	let spotifyPendingTracks = $state<SpotifyPendingTrack[] | null>(null);
	let spotifyPendingLoading = $state(false);
	let spotifyPendingError = $state<string | null>(null);
	let spotifyPendingSequence = 0;
	let autolistSelection = $state<AutolistSelection>(emptyAutolistSelection());
	let autolistTitle = $state('Autolists');
	const _inflight = new Set<string>();
	/** Brief unload affordance after a load blocked by an active deck. */
	let unloadOffer = $state<{ deck: DeckId; until: number } | null>(null);
	let unloadOfferTimer: ReturnType<typeof setTimeout> | null = null;
	// Restored by pin a66ee132a14e. #1339/#1352 replaced the old three-dot
	// `conn-dots` strip (fe / be / lib) with this coverage row and carried
	// only the `lib` signal across as `libraryHealth`, so the two liveness
	// dots vanished with no replacement anywhere in the UI. They are the
	// only thing that distinguishes "the library really is empty" from "the
	// engine is not answering", which is exactly the confusion that made
	// this pin worth filing.
	let backendOnline = $state<LibraryHealthDot>({
		label: 'Backend',
		state: 'loading',
		detail: 'checking backend'
	});
	// HEALTH-8304b: a packaged app (any production build) is served by the
	// engine itself, so there is no dev server to ping: the page row reads
	// "App UI" and mirrors the Backend dot. Only `vite dev` has a separate
	// dev server worth its own probe.
	const pageServedByEngine = !import.meta.env.DEV;
	let devServerOnline = $state<LibraryHealthDot>({
		label: 'Frontend',
		state: 'loading',
		detail: 'checking dev server'
	});
	const frontendOnline = $derived<LibraryHealthDot>(
		pageServedByEngine ? appUiDot(backendOnline) : devServerOnline
	);
	let libraryHealthError = $state<string | null>(null);
	/**
	 * Derived, not assigned: computed from whatever has landed rather than
	 * frozen at init. The verdict comes from the reconcile summary's
	 * per-machine `availability` breakdown (HEALTH-01), never the raw row
	 * count: green means every track expected on THIS machine resolves.
	 * The source tree retains its non-broken library navigation count.
	 */
	const libraryHealth = $derived<LibraryHealthDot>(
		_computeLibraryHealthDot(
			libraryHealthError,
			allTracksCount,
			playlists.length,
			libraryAvailability,
			allTracksReconcileError,
			panes[0].load_progress
		)
	);
	let vocalsCompletion = $state<LibraryHealthDot>({
		label: 'Vocals completion',
		state: 'loading',
		detail: 'checking vocals coverage'
	});
	let stemsCompletion = $state<LibraryHealthDot>({
		label: 'Stems completion',
		state: 'loading',
		detail: 'checking stems coverage'
	});
	let lyricsCompletion = $state<LibraryHealthDot>({
		label: 'Lyrics completion',
		state: 'loading',
		detail: 'checking lyrics coverage'
	});
	// HEALTH-16486: the ui-mirror publishes the coverage row as painted.
	$effect(() =>
		publishHealthStatusDots([
			frontendOnline,
			backendOnline,
			libraryHealth,
			vocalsCompletion,
			stemsCompletion,
			lyricsCompletion
		])
	);
	let softConnDots = $state<SoftDotState[]>([
		{ id: 'spotify', label: 'Spotify', up: false, detail: 'checking' },
		{ id: 'rekordbox', label: 'Rekordbox', up: false, detail: 'checking' },
		{ id: 'djay', label: 'djay', up: false, detail: 'checking' }
	]);
	/** Suggest-next hover → temporary table scroll/highlight. */
	let suggestHoverId = $state<string | null>(null);
	/** Candidates for Recommended (outside-playlist) grouping. */
	let suggestCandidates = $state<
		Array<{
			stable_id: string;
			title: string | null;
			artist: string | null;
			bpm: number | null;
			key_camelot: string | null;
			energy: number | null;
			rating: number | null;
			rationale_tags: string[];
			explain_text: string | null;
		}>
	>([]);

	/** Library back stack: playlist + selection + scroll + search. */
	type NavSnap = {
		playlist_id: string | null;
		playlist_name: string;
		selected_id: string | null;
		scroll_top: number;
		search: string;
	};
	let navHistory = $state<NavSnap[]>([]);
	let navEpoch = $state(0);
	let _navRestoring = false;
	/** Genre filter undo + 20s library gesture window. */
	let genreFilterPrior = $state('');
	let genreFilterUntil = $state(0);
	const GENRE_WINDOW_MS = 20_000;

	/** Cmd+F filter / Cmd+FF find / Cmd+Shift+F collection. */
	type SearchMode = 'filter' | 'find' | 'collection';
	let searchMode = $state<SearchMode>('filter');
	let searchFocusToken = $state(0);
	let searchFocused = $state(false);
	/** Snapshot before search so Esc/X returns to prior place. */
	let searchReturnSnap = $state<NavSnap | null>(null);

	let trackTable = $state<TrackTable | undefined>();

	const pane = $derived(panes[activePane]);
	/** Issue #10026: the My Tag pane's checkboxes for the active pane's selection. */
	const myTagGroups = $derived(
		uiPrefs.library_mytag_pane
			? myTagPaneGroups(tagState.catalog, tagState.types, tagState.assignments, pane.selected_ids)
			: []
	);
	let myTagBusy = $state(false);
	$effect(() => {
		if (uiPrefs.library_mytag_pane) ensureTagsLoaded();
	});

	/** Issue #10026: one checkbox click writes the tag on (or off) every selected track. */
	async function toggleMyTagUi(tag: MyTagPaneTag): Promise<void> {
		myTagBusy = true;
		try {
			await applyTagChange(myTagToggleWrite(tag, pane.selected_ids));
		} catch (exc) {
			pushToast(`My Tag ${tag.name} not saved: ${exc instanceof Error ? exc.message : String(exc)}`, 'error');
		} finally {
			myTagBusy = false;
		}
	}
	// PERF-RB-03 (pin cba7bf1dbb05): rows that loaded with disk truth pending
	// settle on screen, so hide-broken and the tree count agree.
	$effect(() => {
		const p = pane;
		const id = p.playlist_id;
		void p.rows;
		if (p.loading || id === null || (p.kind !== 'playlist' && p.kind !== 'smartlist')) return;
		if (isMissingTracksId(id) || isAutolistId(id)) return;
		const fetchRows = p.kind === 'smartlist' ? _fetchSmartlistRows : _fetchPlaylistRows;
		return untrack(() =>
			startPendingSettle({
				rows: () => (p.playlist_id === id ? p.rows : []),
				publishRows: (rows) => {
					if (p.playlist_id === id) p.rows = rows as BrowserRow[];
				},
				fetchRows: async () => (await fetchRows(id)).rows,
				onError: (exc) => {
					const line = `[pending-settle] ${id}: ${String(exc)}`;
					if (isTransientListingBusy(exc)) console.debug(line);
					else console.error(line);
				}
			})
		);
	});
	// LIBWS-01: the Library workspace's inspector follows this pane's selection.
	$effect(() => {
		if (library === null) return;
		// A whole-collection search shows its own result rows, not the playlist's.
		library.publish(pane.selected_ids, wholeCollectionActive ? pane.search_results : pane.rows, pane.title);
	});
	const spotifyPlaylists = $derived(playlists.filter((playlist) => playlist.vendor === 'spotify'));
	const loadedIds = $derived(
		new Set(DECK_IDS.map((d) => decks[d].stable_id).filter((v): v is string => v !== null))
	);
	// SESSION-PLAYED-01: every deck load joins the session played set (green
	// titles), which the engine keeps on disk across crashes and relaunches.
	// Key by sorted stable_ids: loadedIds is a fresh Set each derivation even
	// when deck ids are unchanged (transport ticks), and re-posting would churn
	// sessionPlayed and the library (RESCUE-13701).
	let _lastRecordedDeckKey = '';
	$effect(() => {
		const key = [...loadedIds].sort().join('\0');
		if (key === _lastRecordedDeckKey) return;
		_lastRecordedDeckKey = key;
		recordSessionPlayed(loadedIds);
	});
	$effect(() => {
		const doc = sessionPlayed.doc;
		untrack(() => {
			if (doc === null) return;
			// Refresh the panes already displaying the acknowledged tracker without navigating.
			for (const target of panes) {
				if (target.playlist_id === 'history-session:current') {
					void _loadPane(target, historySessionNode({ source: 'current' }));
				}
			}
		});
	});
	const playedIds = $derived(new Set([...loadedIds, ...sessionPlayed.visible]));
	const deckLoadBusy = $derived(DECK_IDS.some((d) => performanceCommandStatus.deck_pending[d] > 0));
	// Pin 2ac3a0: playlist deck-membership + multi-pane tints for PlaylistTree,
	// derived from panes' ALREADY HYDRATED rows only - never a fetch of an
	// unopened playlist just to colour it in.
	const deckLoadedPlaylistIds = $derived(derivePlaylistDeckMembership(panes, loadedIds));
	const multiPanePlaylistIds_ = $derived(multiPanePlaylistIds(derivePlaylistPaneOpenCounts(panes)));
	// Vocals for PreviewStrip blue bars: listing hydrate (row.vocals) is
	// the base; loaded-deck / client anlz overwrite only when analyzed.
	// Strips never fan-out /anlz themselves.
	const vocalsById = $derived.by((): Record<string, Vocals> =>
		resolveRowVocals({
			rows: pane.rows,
			deckVocals: DECK_IDS.flatMap((d) => {
				const st = decks[d];
				if (st.stable_id === null || st.anlz === null) return [];
				return [{ stable_id: st.stable_id, vocals: vocalsOf(st.anlz) }];
			}),
			// getAnlzEntry is a PURE read - swapping it for ensureAnlz here is the
			// per-row fan-out this contract exists to prevent.
			cachedVocals: (stable_id: string): Vocals | undefined => {
				const entry = getAnlzEntry(stable_id);
				return entry !== undefined && entry.status === 'ready' ? vocalsOf(entry.data) : undefined;
			}
		})
	);
	// Strip cue/phrase markers (LIBUX-12), resolved here for the same reason as
	// vocalsById: TrackTable renders per row and must render from props alone.
	const markerAnlzById = $derived.by(() =>
		resolveRowMarkerAnlz({
			rows: pane.rows,
			decks: DECK_IDS.flatMap((d) => {
				const st = decks[d];
				if (st.stable_id === null) return [];
				return [{ stable_id: st.stable_id, playing: st.playing, anlz: resolveDisplayedAnlz(st.anlz, st.stable_id) }];
			}),
			// Pure read, same contract as cachedVocals above.
			cachedAnlz: (stable_id: string) => {
				const entry = getAnlzEntry(stable_id);
				return entry !== undefined && entry.status === 'ready' ? entry.data : undefined;
			}
		})
	);
	const previewStripById = $derived.by(() =>
		resolveRowPreviewStrip({
			rows: pane.rows,
			cachedAnlzEntry: (stable_id: string) => getAnlzEntry(stable_id)
		})
	);
	const stripLoadingById = $derived.by(() =>
		resolveRowStripLoading({
			rows: pane.rows,
			cachedAnlzEntry: (stable_id: string) => getAnlzEntry(stable_id)
		})
	);
	/** Copies a decoded local waveform strip onto every selected row in every
	 * pane from the shared anlz cache, including a later ambient retry
	 * (issue #735). Watches `selected_ids`, not only `selected_id`. */
	$effect(() => {
		const selectedIds = new Set<string>();
		for (const p of panes) {
			for (const sid of p.selected_ids) selectedIds.add(sid);
			if (p.selected_id !== null) selectedIds.add(p.selected_id);
		}
		for (const sid of selectedIds) {
			const entry = getAnlzEntry(sid);
			if (!isAnlzEntryUsable(entry) || entry.data.local_waveform?.status !== 'decoded') continue;
			applyDecodedStripAcrossPanes(
				panes,
				sid,
				decodePreviewStrip(
					entry.data.local_waveform.preview_b64,
					entry.data.local_waveform.preview_max
				)
			);
		}
	});
	/** Keeps anlz-cache's ambient retry alive only while a track is actually
	 * being looked at here - selected in some pane, or loaded on some deck -
	 * and releases it the moment neither is true. Without this, arrow-key
	 * navigation across many uncached rows leaves every one of them retrying
	 * every cooldown forever, each still holding a decoder slot the user's
	 * ACTUAL selection needs (Codex finding, issue #735 follow-up,
	 * discussion_r3908644098). Diffed against the previous run rather than
	 * unregister-all-then-reregister-all, so a selection that merely moves
	 * within the same set of ids (e.g. two panes both still pointing at
	 * loaded decks) does not thrash tokens on every unrelated rerun. */
	let _heldAnlzConsumers = new Map<string, symbol>();
	$effect(() => {
		const active = new Set<string>(loadedIds);
		for (const p of panes) {
			if (p.selected_id !== null) active.add(p.selected_id);
		}
		for (const [sid, token] of _heldAnlzConsumers) {
			if (!active.has(sid)) {
				unregisterAnlzConsumer(sid, token);
				_heldAnlzConsumers.delete(sid);
			}
		}
		for (const sid of active) {
			if (!_heldAnlzConsumers.has(sid)) {
				_heldAnlzConsumers.set(sid, registerAnlzConsumer(sid));
			}
		}
		return () => {
			for (const [sid, token] of _heldAnlzConsumers) unregisterAnlzConsumer(sid, token);
			_heldAnlzConsumers.clear();
		};
	});
	/** GENRE on-load (issue #11310): infer when a track is selected or on a deck
	 * and the listing row has no chosen genre yet. */
	$effect(() => {
		if (library !== null) return;
		const active = new Set<string>(loadedIds);
		for (const p of panes) {
			if (p.selected_id !== null) active.add(p.selected_id);
			for (const sid of p.selected_ids) active.add(sid);
		}
		if (active.size === 0) return;
		requestGenreInferOnAttention([...active]);
	});
	/** When a loaded deck's hydrated row reports a newer vocal status than the
	 * shared ANLZ cache, bypass-fetch and republish without blocking playback
	 * (issue #1031). Only loaded stable_ids are observed - never a per-row
	 * fan-out for tracks that are not on a deck. A new deck load re-runs this
	 * effect through `decks`, so _loadOntoDeck needs no call of its own.
	 * Ingest completion and resync use `subscribeLoadedDeckVocalsRefresh`
	 * instead of waiting on the playing gate. */
	$effect(() => {
		const seen = new Set<string>();
		for (const deck of DECK_IDS) {
			const stableId = decks[deck].stable_id;
			if (stableId === null || seen.has(stableId)) continue;
			seen.add(stableId);
			for (const p of panes) {
				const row = p.rows.find((r) => r.stable_id === stableId);
				if (row === undefined) continue;
				refreshLoadedDeckVocalsIfNeeded(stableId, row.vocals.status);
				break;
			}
		}
	});
	const treeNodes = $derived(
		// LIBORG-16489: a folder made in the app has no seq; it takes its lists' place.
		withFolderSeq(playlists)
			// With Broken unchecked, playlists below the server min playable-track
			// count (hide_broken_playlist_min_available_tracks), including empty
			// entries, vanish from the tree.
			// A playlist still inside its create grace stays: the '+' flow needs
			// the brand-new blank reachable so PlaylistTree can focus its rename.
			.filter(
				(p) =>
					!uiPrefs.hide_broken_links ||
					isWithinCreateGrace(p.playlist_id) ||
					isInboxPlaylistId(p.playlist_id) ||
					!playlistMostlyBroken(p)
			)
			// The user's tree order (LIBTREE-01), else the rekordbox Seq walk
			// (SCREENSHOT-SPEC 5b) - NOT alphabetical. Playlists with neither
			// sink below the ordered ones, name-sorted among themselves.
			.sort(compareTreeOrder)
			.map(
				(p): PlaylistNode => ({
					playlist_id: p.playlist_id,
					name: p.name,
					track_count: p.track_count,
					broken_count: playlistBrokenCount(p),
					kind: 'playlist',
					mostly_broken: playlistMostlyBroken(p),
					forbid_duplicates: p.forbid_duplicates === true,
					updated_at: p.updated_at,
					children: []
				})
			)
	);
	const hiddenBrokenPlaylistCount = $derived(
		uiPrefs.hide_broken_links
			? playlists.filter(
					(p) =>
						!isWithinCreateGrace(p.playlist_id) &&
						!isInboxPlaylistId(p.playlist_id) &&
						playlistMostlyBroken(p)
				).length
			: 0
	);
	const tabs = $derived(panes.map((p) => paneTabInfo(p, playlists)));
	const wholeCollectionActive = $derived(
		searchMode === 'collection' &&
			pane.whole_collection &&
			pane.search.trim() !== '' &&
			!/^genre:/i.test(pane.search.trim())
	);
	const vocalsSourceRows = $derived(wholeCollectionActive ? pane.search_results : pane.rows);
	const vocalsCounts = $derived(vocalsFilterCounts(vocalsSourceRows));
	const vocalsTitle = $derived(vocalsFilterTitle(vocalsCounts));
	const findHighlightQuery = $derived(
		searchMode === 'find' && pane.search.trim().length >= 3 ? pane.search.trim() : ''
	);

	/** Reference for next-only: master, else playing loaded, else any loaded with key+BPM. */
	const referenceMasterStableId = $derived.by((): string | null => {
		const states = DECK_IDS.map((d) => decks[d]);
		const ordered = [
			...states.filter((s) => s.is_master && s.stable_id !== null),
			...states.filter((s) => s.playing && s.stable_id !== null),
			...states.filter((s) => s.stable_id !== null)
		];
		for (const s of ordered) {
			if (s.stable_id !== null) return s.stable_id;
		}
		return null;
	});

	// LIBUX-10046: the Related tab scores the collection against the selected
	// row, else the master/playing/loaded deck; a criteria change refetches.
	let relatedActive = $state(false);
	/** LIBUX-10046: the only writer of relatedActive; the tab click and the
	 * `browser_related` IPC command both land here. */
	function setRelatedActive(active: boolean): void {
		relatedActive = active;
	}
	const related = createRelatedTracks({ fetch: fetchRelatedTracks });
	$effect(() => {
		if (!relatedActive) return;
		const seed = pane.selected_id ?? referenceMasterStableId;
		const seedRow = seed === null ? undefined : pane.rows.find((r) => r.stable_id === seed);
		const criteria = { ...uiPrefs.library_related_criteria };
		void related.refresh(seed, seedRow?.title ?? 'this track', criteria).then((message) => {
			if (message !== null) pushToast(message, 'error');
		});
	});
	/** The ELECTED master only, with no fallback: the PAIR arrow and the master's
	 * partner ring are master-relative (PAIR-09), so a playing or loaded deck that
	 * is not MASTER must not point the arrow at its partners. */
	const electedMasterStableId = $derived.by((): string | null => {
		const master = DECK_IDS.map((d) => decks[d]).find((s) => s.is_master && s.stable_id !== null);
		return master?.stable_id ?? null;
	});

	$effect(() => {
		void pairingIndex.refresh(() => electedMasterStableId);
	});

	function askBrowserConfirm(cfg: {
		title: string;
		message: string;
		primaryLabel: string;
		secondaryLabel: string;
		showDefault?: boolean;
	}): Promise<BrowserConfirmChoice> {
		const loaded =
			BrowserConfirmDialog === null
				? loadBrowserConfirmDialog().then((mod) => {
						BrowserConfirmDialog = mod.default;
					})
				: Promise.resolve();
		return loaded.then(() => new Promise((resolve) => {
			// The dialog is not modal over the browser, so a second delete or
			// drop can arrive while one is open: settle the first as cancelled
			// rather than drop its resolver and leave it awaiting forever
			// (Sol P2, PR #4014). Not ok:false - for a drop that means Move.
			browserConfirmPending?.resolve({ ok: false, remember: false, setDefault: false, cancelled: true });
			browserConfirmPending = {
				...cfg,
				showDefault: cfg.showDefault ?? false,
				resolve
			};
			browserConfirmOpen = true;
		}));
	}

	const nextOnlyRef = $derived.by((): NextOnlyRef | null => {
		const slices = DECK_IDS.map((d) => {
			const s = decks[d];
			return {
				is_master: s.is_master,
				playing: s.playing,
				stable_id: s.stable_id,
				key: s.key,
				bpm: s.bpm,
				// COMPATBPM-01: compare against the tempo the deck is heard at.
				pitch: s.pitch,
				// COMPATBPM-03: a placeholder-grid deck (confidence 0) is no BPM reference.
				bpm_confidence: bpmConfidenceIn(s.stable_id, peekLibraryIndex()?.items ?? pane.rows),
				key_shift_semitones: s.key_shift_semitones
			};
		});
		const ref = computeNextOnlyRef(slices, compatibleKeyChecked(uiPrefs.compatible_filter));
		if (ref === null) return null;
		// SETPREP-11947: the reference track's MIK energy, for the energy rule.
		const deck = nextOnlyReferenceDeck(slices, compatibleKeyChecked(uiPrefs.compatible_filter));
		return { ...ref, energy: energyIn(deck?.stable_id ?? null, peekLibraryIndex()?.items ?? pane.rows) };
	});
	const compatibleEnergyNoteText = $derived(
		uiPrefs.next_only_filter
			? compatibleEnergyNote(applyLibraryFilters(pane.rows, uiPrefs), nextOnlyRef, uiPrefs.compatible_filter)
			: null
	);

	const selectedRowKey = $derived(selectedRowKeyIn(pane.selected_id, [pane.search_results, pane.rows])); // #7599 key wheel Compatible reference
	const _applyKeyFilterFinal = (rows: BrowserRow[]) => applyLibraryKeyFilter(rows, uiPrefs.library_key_filter); // #7599 hard veto, search fallbacks too

	function _applyNextOnly(rows: BrowserRow[]): BrowserRow[] {
		if (!uiPrefs.next_only_filter) return rows;
		const ref = nextOnlyRef;
		if (ref === null) return rows;
		return rows.filter((r) => isAppropriateNext(r, ref, uiPrefs.compatible_filter));
	}

	/** KEYSHIFT-03: a row the compatible filter matched only after a key shift
	 * (its superscript) loads shifted by that much. 0 with the filter off. */
	function _compatibleLoadKeyShift(row: LoadableRow): number {
		if (!uiPrefs.next_only_filter || nextOnlyRef === null) return 0;
		// A LoadableRow from a non-library surface may carry no key: no shift.
		const key = 'key' in row && typeof row.key === 'string' ? row.key : null;
		return compatibleRowKeyShift(key, nextOnlyRef.key, uiPrefs.compatible_filter)?.shift ?? 0;
	}

	function _applyPaneFilters(rows: BrowserRow[]): BrowserRow[] {
		return _applyNextOnly(applyLibraryFilters(rows, uiPrefs));
	}

	interface VisibleSearchResult {
		rows: BrowserRow[];
		ignoredFilters: string[];
	}

	const hideBrokenForActivePane = $derived(
		uiPrefs.hide_broken_links && !isMissingTracksId(pane.playlist_id)
	);

	function _searchFilterNames(includeBrokenFilter: boolean): string[] {
		const names: string[] = [];
		if (includeBrokenFilter && hideBrokenForActivePane) names.push('Hide broken links');
		if (uiPrefs.next_only_filter && nextOnlyRef !== null) names.push('next-only');
		return names;
	}

	function _computeVisibleSearchResult(): VisibleSearchResult {
		const autoPlayRankOf = pane.sort_key === 'autoplay' ? getAutoPlayRankOf() : undefined;
		// Find mode: keep full list (no filter); TrackTable highlights matches.
		if (searchMode === 'find') {
			return {
				rows: _applyPaneFilters(
					sortRows(
						filterRows(pane.rows, '', hideBrokenForActivePane),
						pane.sort_key,
						pane.sort_dir,
						autoPlayRankOf
					)
				),
				ignoredFilters: []
			};
		}
		if (wholeCollectionActive) {
			const unfilteredRows = sortRows(
				pane.search_results,
				pane.sort_key,
				pane.sort_dir,
				autoPlayRankOf
			);
			const fallback = resolveSearchFilterFallback(
				_applyPaneFilters(unfilteredRows),
				unfilteredRows,
				_searchFilterNames(false)
			);
			return { ...fallback, rows: _applyKeyFilterFinal(fallback.rows) };
		}
		const unfilteredRows = visibleRowsOf(pane, false, autoPlayRankOf);
		const fallback = resolveSearchFilterFallback(
			_applyPaneFilters(visibleRowsOf(pane, hideBrokenForActivePane, autoPlayRankOf)),
			unfilteredRows,
			pane.search.trim() === '' ? [] : _searchFilterNames(true)
		);
		return { ...fallback, rows: _applyKeyFilterFinal(fallback.rows) };
	}

	/** Wall time of the LAST filter+sort pass (PERF-R5 Q9).
	 * Deliberately a plain `let`, not $state: it is written from inside the
	 * $derived below, and a rune write there would re-dirty the very derived
	 * that produced it. */
	let _lastVisibleComputeMs = 0;

	const visibleSearchResult = $derived.by(() => {
		// This pass is filterRows + sortRows over the WHOLE pane array - up to
		// ~8k rows on All Tracks, plus an O(n log n) sort when a column sort is
		// active. Timing it is the only way the filter debounce below can be
		// shown to be worth having.
		const startedAt = performance.now();
		const result = _computeVisibleSearchResult();
		_lastVisibleComputeMs = performance.now() - startedAt;
		return result;
	});
	let renderedLibraryRowCapacity = $state(0);
	let libraryBootSettled = $state(false);

	function noteRenderedLibraryRowCapacity(count: number): void {
		renderedLibraryRowCapacity = count;
	}

	$effect(() => {
		const count = settledLibraryRowCount(pane, libraryBootSettled, renderedLibraryRowCapacity);
		if (count === null) return;
		noteVisibleLibraryRowCount(count, pane.playlist_id);
	});

	$effect(() => {
		if (isLibraryPanelsCollapsed()) suggestHoverId = null;
	});
	const visibleRows = $derived(visibleSearchResult.rows);
	const ignoredSearchFilters = $derived(visibleSearchResult.ignoredFilters);
	const filterFallbackNote = $derived.by(() => {
		if (ignoredSearchFilters.length === 0) return null;
		const filterLabel = ignoredSearchFilters.join(' and ');
		const suffix = ignoredSearchFilters.length === 1 ? '' : 's';
		const trackLabel = visibleRows.length === 1 ? 'track' : 'tracks';
		return `${visibleRows.length} ${trackLabel} fetched by ignoring the active ${filterLabel} filter${suffix}.`;
	});
	const searchFilterFallback = $derived.by(() => {
		// Find highlights rather than filters. Recovery needs complete, settled
		// results for the current query, never a capped page or prior FTS response.
		if (
			pane.search.trim() === '' ||
			visibleRows.length !== 0 ||
			pane.loading ||
			pane.searching ||
			searchMode === 'find' ||
			!uiPrefs.next_only_filter
		)
			return null;
		const complete = wholeCollectionActive
			? pane.search_result_query === pane.search.trim() &&
				pane.search_total === pane.search_results.length
			: !pane.truncated;
		// Only the compatible filter is bypassed. The user-selected Broken filter stays intact.
		const raw = selectSearchFilterFallback(
			pane.search,
			visibleRows,
			wholeCollectionActive
				? sortRows(
						filterRows(pane.search_results, '', hideBrokenForActivePane),
						pane.sort_key,
						pane.sort_dir
					)
				: visibleRowsOf(pane, hideBrokenForActivePane),
			complete
		);
		return raw === null ? null : _applyKeyFilterFinal(raw);
	});
	const renderedRows = $derived(searchFilterFallback ?? visibleRows);
	// Sections are drawn from the server's list, over whichever rows the pane
	// settled on. AutoPlay and the rest keep reading renderedRows: a divider or a
	// collapsed section changes what the table shows, never what plays next (D6).
	const openSections = $derived(pane.kind === 'playlist' ? sectionsOf(pane.playlist_id) : []);
	const tableView = $derived(
		sectionsVisible({
			count: openSections.length,
			sorted: pane.sort_key !== null,
			sortWithinSections: uiPrefs.sort_within_sections,
			searching: pane.search.trim() !== ''
		})
			? arrangeSections(renderedRows, openSections, new Set(uiPrefs.collapsed_sections))
			: { rows: renderedRows, headers: [] }
	);
	const tableRows = $derived(tableView.rows);
	const filterBypassNote = $derived(
		searchFilterFallback === null
			? null
			: `Showing ${searchFilterFallback.length} search match${searchFilterFallback.length === 1 ? '' : 'es'} with the compatible filter bypassed.`
	);
	// Read contract handed to TrackTable (getters stay reactive through
	// renderedRows/pane). The virtualization lane replaces THIS provider,
	// not TrackTable's props.
	const provider = makeClientRowProvider(
		() => tableRows,
		() => pane.truncated || (wholeCollectionActive && pane.search_total > MAX_SEARCH_ROWS),
		() =>
			pane.match_total === null
				? null
				: { loaded: pane.rows.length, total: pane.match_total }
	);
	// LIBM-175: list and whole-collection modes pass no placeholder, so
	// SearchBox's SEARCH_PLACEHOLDER ('Search...') shows; the
	// whole-collection toggle beside the box already shows the scope. Find
	// keeps its own text because it highlights rather than filters.
	const searchPlaceholder = $derived(
		searchMode === 'find' ? 'Find in list (highlight, 3+ chars)' : undefined
	);
	const emptyMessage = $derived.by((): string | null => {
		if (searchFilterFallback !== null) return null;
		// Overlay (LibraryLoadIndicator) is the only in-flight surface: load
		// and whole-collection search both paint there (pin 02717d4ea496,
		// follow-up #1688). Empty-state is settled-only, so a concurrent
		// search+load cannot stack two status strings on the same pixels.
		if (pane.loading || pane.searching) return null;
		const vocalsEmptyMessage =
			uiPrefs.vocals_filter &&
			visibleRows.length === 0 &&
			vocalsSourceRows.length > 0 &&
			vocalsCounts.matching === 0 &&
			filterRows(
				vocalsSourceRows,
				searchMode === 'find' || wholeCollectionActive ? '' : pane.search,
				hideBrokenForActivePane
			).length > 0
				? 'No tracks with known vocals in this list. Vocals requires vocal regions, a vocal lyric verdict, or at least 6 lines of lyrics. Tracks with unknown vocal status are excluded.'
				: null;
		if (searchMode === 'find') {
			if (pane.error !== null) return `load failed: ${pane.error}`;
			else if (pane.playlist_id === null) return 'blank list - choose a playlist in the tree';
			else if (isMissingTracksId(pane.playlist_id) && visibleRows.length === 0) return 'no missing tracks';
			else if (isAutolistId(pane.playlist_id) && !hasAutolistSelection(autolistSelection))
				return 'select an autolist';
			else if (isAutolistId(pane.playlist_id) && visibleRows.length === 0)
				return 'no tracks in stacked autolists';
			else if (vocalsEmptyMessage !== null) return vocalsEmptyMessage;
			else if (visibleRows.length === 0) return 'empty playlist';
			else return null;
		}
		if (wholeCollectionActive) {
			if (pane.search_error === null && vocalsEmptyMessage !== null) return vocalsEmptyMessage;
			return collectionSearchEmptyMessage(pane.search_error, visibleRows.length);
		} else if (pane.error !== null) return `load failed: ${pane.error}`;
		else if (pane.playlist_id === null) return 'blank list - choose a playlist in the tree';
		else if (visibleRows.length === 0 && pane.search.trim() !== '')
			return vocalsEmptyMessage ?? 'no tracks match the search';
		else if (isMissingTracksId(pane.playlist_id) && visibleRows.length === 0) return 'no missing tracks';
		else if (isAutolistId(pane.playlist_id) && !hasAutolistSelection(autolistSelection))
			return 'select an autolist';
		else if (isAutolistId(pane.playlist_id) && visibleRows.length === 0)
			return 'no tracks in stacked autolists';
		else if (vocalsEmptyMessage !== null) return vocalsEmptyMessage;
		else if (
			visibleRows.length === 0 &&
			pane.rows.length > 0 &&
			hideBrokenForActivePane &&
			filterRows(pane.rows, '', true).length === 0
		)
			return 'all tracks in this list are broken links (hidden by Broken filter)';
		else if (
			visibleRows.length === 0 &&
			pane.rows.length > 0 &&
			uiPrefs.next_only_filter
		) {
			return nextOnlyRef === null
				? 'next-only: load a track with key+BPM (master preferred) to filter'
				: 'no appropriate next tracks in this list (Camelot + BPM ±6% or half/double ≤15)';
		} else if (visibleRows.length === 0 && pane.rows.length > 0 && uiPrefs.library_key_filter.length > 0) {
			return 'no tracks match the selected keys';
		} else if (visibleRows.length === 0 && pane.rows.length > 0 && uiPrefs.remixes_filter) {
			return 'no remixes in this list (title markers: remix/bootleg/rework/VIP/edit)';
		} 		else if (visibleRows.length === 0) return 'empty playlist';
		else return null;
	});

	const emptySearchClearOffer = $derived(
		shouldOfferEmptySearchClearFilters({
			searchMode,
			loading: pane.loading,
			searching: pane.searching,
			searchFilterFallbackActive: searchFilterFallback !== null,
			visibleCount: visibleRows.length,
			searchError: wholeCollectionActive ? pane.search_error : null,
			searchText: pane.search,
			hasActiveFilters: hasActiveLibrarySearchFilters(uiPrefs, hideBrokenForActivePane),
			emptyMessage
		})
	);

	onMount(() => {
		bootScheduler.defer('browser:filter-popovers', () => {
			void loadCompatibleFilterPopover().then((mod) => {
				CompatibleFilterPopover = mod.default;
			});
			void loadLibraryKeyFilterPopover().then((mod) => {
				LibraryKeyFilterPopover = mod.default;
			});
		});
		void tagList.refreshTagListCount();
		pairingIndex.start(() => electedMasterStableId);
		pairingGraph.start();
		const onPairingsChanged = (): void => {
			pairingGraph.requestRefresh();
			void pairingIndex.refresh(() => electedMasterStableId);
		};
		const unsubscribePairingsChanged = subscribePairingsChanged(onPairingsChanged);
		const uninstallBrowserSortIpc = installBrowserSortIpc({
			sort: sortBy,
			restoreOrder: restorePlaylistOrder,
			query: () => ({
				sort_key: pane.sort_key,
				sort_dir: pane.sort_dir,
				visible_ids: visibleRows.map((row) => row.stable_id),
				reorder_blocked: reorderBlocked
			})
		});
		const unregisterPerformanceBrowser = registerPerformanceBrowserAdapter({
			selectPlaylist: _selectPlaylistForOrder,
			deselectPlaylist: _deselectPlaylistForOrder,
			setRelatedActive,
			// Issue #9744: the pane tab stepper; same move, clamp and scroll as the browse wheel.
			stepSelection: _moveMidiSelection,
			readSnapshot: () => {
				const p = panes[activePane];
				const trimmedSearch = p.search.trim();
				return {
					search: trimmedSearch === '' ? null : p.search,
					sort:
						p.sort_key === null
							? null
							: { key: p.sort_key, direction: p.sort_dir === 1 ? 'asc' : 'desc' },
					selected_row: p.selected_id,
					load: paneLoadState(p),
					related_active: relatedActive
				};
			}
		});
		const unregisterUndoRestorer = registerPlaylistUndoRestorer(_restoreUndoneRemoval);
		// Practice route mounts this panel too (PRACTICE-15080): one adapter per tab.
		const unregisterMidiBrowser = registerBrowseAdapter({
			moveSelection: _moveMidiSelection,
			loadSelected: _loadMidiSelection
		});
		const url = new URL(window.location.href);
		const lv1 = parseLv1(url.searchParams);
		if (lv1.source === 'spotify') {
			source = 'spotify';
			spotifySelectedId = lv1.playlist_id;
		} else {
			urlPlaylistId = lv1.playlist_id;
		}
		const unsubscribeSearch = subscribeBrowserSearch((request) => {
			// Programmatic, so it must beat (and cancel) any keystroke burst
			// still waiting to settle.
			if (request.revision > 0) _setSearchNow(request.query, request);
		});
		(
			window as unknown as {
				__odjRequestBrowserSearch?: typeof requestBrowserSearch;
			}
		).__odjRequestBrowserSearch = requestBrowserSearch;
		const onKey = browserKeys.onKey;
		window.addEventListener('keydown', onKey);
		window.addEventListener('keydown', onLibraryEditKey);
		window.addEventListener('keydown', libraryTabs.onKeydown);
		const unsubscribeLibraryTabs = subscribeKind('ui_prefs', () => {
			libraryTabs.onRemoteChange().catch((e: unknown) => pushToast(`library tabs: ${String(e)}`, 'error'));
		});
		// PERF-UI-01: first crossing into a short viewport collapses
		// Next/Recommended so thead + one track row fit in the leftover
		// library row. Edge-triggered so a manual chevron re-expand is
		// not fought closed on every resize tick.
		const shortViewportMq = window.matchMedia('(max-height: 800px)');
		let wasShortViewport = false;
		const applyShortViewport = (): void => {
			const matches = shortViewportMq.matches;
			if (matches && !wasShortViewport) setLibraryPanelsCollapsed(true);
			wasShortViewport = matches;
		};
		applyShortViewport();
		shortViewportMq.addEventListener('change', applyShortViewport);
		// HEALTH-14: the cached coverage read answers in milliseconds, so it
		// leaves at mount instead of queueing behind the whole paged listing.
		void _loadIngestCoverage();
		void _init();
		const blankSweepTimer = setInterval(
			() => void _sweepBlankPlaylists(),
			BLANK_PLAYLIST_GRACE_MS
		);
		// Liveness ping restored with pin a66ee132a14e's dots. Kept at the
		// original 2.5s cadence and 2s timeout: this is the only signal that
		// goes red while the rest of the pane simply shows stale data, so a
		// slower poll would make it lie for longer than it is useful.
		// HEALTH-8304: a timeout while the engine boots is amber "starting up",
		// and any failure is amber "retrying" until it repeats; only then red.
		let connAlive = true;
		const mountedAt = Date.now();
		const backendLiveness = createLivenessTracker('Backend', 'engine', mountedAt);
		const devServerLiveness = createLivenessTracker('Frontend', 'dev server', mountedAt);
		// HEALTH-16486: one ping at a time. Its 5 s cap is longer than the 2.5 s
		// cadence, and overlapping pings would take more of the six sockets.
		let pingInFlight = false;
		const pingConn = async (): Promise<void> => {
			if (pingInFlight) return;
			pingInFlight = true;
			try {
				const [be, fe] = await Promise.all([
					_pingBackend(),
					pageServedByEngine ? null : _pingFrontend()
				]);
				if (!connAlive) return;
				const now = Date.now();
				backendOnline = backendLiveness.observe(be, now, lastEngineAnswerAtMs());
				if (fe !== null) devServerOnline = devServerLiveness.observe(fe, now, null);
			} finally {
				pingInFlight = false;
			}
		};
		void pingConn();
		const connTimer = setInterval(() => void pingConn(), CONN_PING_MS);
		void _refreshSoftConnDots();
		const softConnTimer = setInterval(() => void _refreshSoftConnDots(), 60_000);

		// ---- library listing freshness -------------------------------------
		// FAST PATH: the engine tells us the moment a track changes, from any
		// writer (this tab, another tab, the CLI, an agent). One targeted
		// refetch, no idle polling.
		// Pane-row refetches go through `_libraryRefreshGate`, never through
		// `_refreshLibraryRowsOnce` directly: the gate decides WHEN a background
		// refetch is allowed to run, and its coalescer guarantees it is only
		// ever one refetch. Playlist TREE names refresh immediately on
		// `playlists` / resync (see the handlers below); that is cheap and is
		// user-visible undo/redo state.
		const unsubscribeLoadedDeckVocals = subscribeLoadedDeckVocalsRefresh();
		const unsubscribeStemsVocalsRows = subscribeStemsAndVocalsLibraryRefresh();
		wireHistoryBrowserMenu({
			ask: askBrowserConfirm,
			refresh: _requestLibraryRefresh,
			toast: pushToast
		});
		const unsubscribeTracks = subscribeKind('tracks', () => _requestLibraryRefresh());
		// BPM, key and loudness land through `analysis.changed`, not a library kind.
		const unsubscribeAnalysisRows = subscribeLibraryAnalysisRefresh(() => _requestLibraryRefresh());
		const unsubscribePlays = subscribeKind('plays', () => _requestLibraryRefresh());
		const unsubscribeTracksRequest = subscribeTracksRefreshRequest(() => _requestLibraryRefresh());
		// Tree names are user-visible undo/redo state (v1). The playing-gated
		// full library refetch can be in flight, deferred, or throw after its
		// GET /playlists snapshot, which left the history panel enabled while
		// the renamed row never appeared (#1888). Refresh names immediately;
		// the gate still refreshes pane membership and the health-dot total.
		const unsubscribePlaylists = subscribeKind('playlists', () => {
			invalidateAllPlaylistFirstPages();
			void _refreshPlaylists();
			_requestLibraryRefresh();
		});
		const unsubscribeSmartlists = subscribeKind('smartlists', () => _requestLibraryRefresh());
		// A resync means the bus knows it missed events but not which, so the
		// only sound response is to refetch as if everything changed.
		const unsubscribeResync = subscribeResync(() => {
			invalidateAllPlaylistFirstPages();
			void _refreshPlaylists();
			_requestLibraryRefresh();
		});
		// DEGRADED PATH: the poll is deliberately kept, not deleted. When the
		// WS is down it is the only thing keeping this pane honest. Poll follows
		// Gig/Prep posture and stands down while the bus is open.
		let lastLibraryFallbackAt = 0;
		const libraryFallbackTimer = setInterval(() => {
			const now = Date.now();
			if (!shouldRunLibraryFallbackPoll(now, lastLibraryFallbackAt, getConnectionState() === 'open')) return;
			lastLibraryFallbackAt = now;
			_requestLibraryRefresh();
		}, 60_000);

		// The dots re-ask on their own clock, independent of the playing-gated
		// row refetch above: coverage moves while the drain works, with no
		// library row changing. Coverage only; the reconcile scan is heavier
		// and rides the `tracks` event a sync pull publishes.
		const healthRefetchTimer = setInterval(() => void _loadIngestCoverage(), HEALTH_REFETCH_MS);

		return () => {
			unsubscribePairingsChanged();
			pairingIndex.stop();
			pairingGraph.stop();
			uninstallBrowserSortIpc();
			unregisterMidiBrowser();
			unregisterPerformanceBrowser();
			unregisterUndoRestorer();
			connAlive = false;
			clearInterval(connTimer);
			clearInterval(softConnTimer);
			clearInterval(blankSweepTimer);
			clearInterval(libraryFallbackTimer);
			unsubscribeLoadedDeckVocals();
			unsubscribeStemsVocalsRows();
			clearInterval(healthRefetchTimer);
			_coverageRefresh.dispose();
			_reconcileRefresh.dispose();
			unsubscribeTracks();
			unsubscribeAnalysisRows();
			unsubscribePlays();
			unsubscribeTracksRequest();
			unsubscribePlaylists();
			unsubscribeSmartlists();
			unsubscribeResync();
			unsubscribeSearch();
			delete (window as unknown as { __odjRequestBrowserSearch?: typeof requestBrowserSearch })
				.__odjRequestBrowserSearch;
			window.removeEventListener('keydown', onKey);
			window.removeEventListener('keydown', onLibraryEditKey);
			window.removeEventListener('keydown', libraryTabs.onKeydown);
			unsubscribeLibraryTabs();
			libraryTabs.dispose();
			shortViewportMq.removeEventListener('change', applyShortViewport);
		};
	});
	/** Liveness poll cadence, restored with the dots. The probe timeout lives with the probes. */
	const CONN_PING_MS = 2500;

	// HEALTH-12: paint the engine's last measurement at once and re-ask soon
	// while a newer one is in flight. The backoff lives in library-health-dots.
	const _coverageRefresh = createCoverageRefresh(async () => {
		try {
			const coverage = await getIngestCoverage({ cached: true });
			vocalsCompletion = _coverageDot('Vocals completion', coverage, 'vocals');
			stemsCompletion = _coverageDot('Stems completion', coverage, 'stems');
			lyricsCompletion = _coverageDot('Lyrics completion', coverage, 'lyrics');
			return { ok: true, refreshing: coverage.refreshing, refresh_error: coverage.refresh_error };
		} catch (error: unknown) {
			const why = error instanceof Error ? error.message : String(error);
			if (isCoverageTimeout(error)) {
				// HEALTH-8304c: a timeout is the engine busy counting, amber and
				// re-asked by the schedule, never a scary verdict.
				vocalsCompletion = coverageTimeoutDot(vocalsCompletion, 'Vocals completion', why);
				stemsCompletion = coverageTimeoutDot(stemsCompletion, 'Stems completion', why);
				lyricsCompletion = coverageTimeoutDot(lyricsCompletion, 'Lyrics completion', why);
				return { ok: false };
			}
			// An endpoint that cannot answer is grey "unknown", never a verdict.
			vocalsCompletion = _unknownDot('Vocals completion', why);
			stemsCompletion = _unknownDot('Stems completion', why);
			lyricsCompletion = _unknownDot('Lyrics completion', why);
			return { ok: false };
		}
	});

	function _loadIngestCoverage(): Promise<void> {
		return _coverageRefresh.load();
	}

	function _prefetchPlaylistTreeIntent(
		nodes: Array<{ playlist_id: string; kind?: string }>
	): void {
		const ids = nodes.filter((n) => n.kind !== 'folder' && n.kind !== 'taglist').map((n) => n.playlist_id);
		// LIBM-172: speculative pages wait for the boot library index.
		bootScheduler.defer('browser-panel:playlist-tree-intent', () => prefetchPlaylistTreeIntent(ids));
	}

	// HEALTH-15: the engine's last library scan, one read in flight at a time.
	const _reconcileRefresh = createReconcileSummaryRefresh((read) => {
		if (read.counts !== null) {
			allTracksNonBrokenCount = read.counts.nonBroken;
			allTracksBrokenCount = read.counts.broken;
			libraryAvailability = read.counts.availability;
		}
		allTracksReconcileError = read.error;
	});

	function _loadReconcileSummary(): Promise<void> {
		return _reconcileRefresh.load();
	}

	async function _refreshSoftConnDots(): Promise<void> {
		const next: SoftDotState[] = [];
		try {
			const rb = await detectRekordbox();
			const up = Boolean(rb.installed && rb.key_available);
			next.push({
				id: 'rekordbox',
				label: 'Rekordbox',
				up,
				detail: up
					? 'rekordbox install and decrypt key available'
					: (rb.blockers ?? []).join('; ') || 'rekordbox not ready'
			});
		} catch (error: unknown) {
			const why = error instanceof Error ? error.message : String(error);
			next.push({ id: 'rekordbox', label: 'Rekordbox', up: false, detail: why });
		}
		try {
			const sp = await getSpotifyConnectStatus();
			const up = sp.phase === 'connected';
			next.push({
				id: 'spotify',
				label: 'Spotify',
				up,
				detail: up ? 'spotify account connected' : spotifySoftDetail(sp.phase, sp.detail ?? null)
			});
		} catch (error: unknown) {
			const why = error instanceof Error ? error.message : String(error);
			next.push({ id: 'spotify', label: 'Spotify', up: false, detail: why });
		}
		const djayPlaylists = playlists.some((playlist) => playlist.vendor === 'djay');
		next.push({
			id: 'djay',
			label: 'djay',
			up: djayPlaylists,
			detail: djayPlaylists
				? 'djay playlists present in library index'
				: 'no djay playlists imported yet'
		});
		softConnDots = next;
	}

	async function _init(): Promise<void> {
		playlistsLoading = true;
		playlistsError = null;
		const bootHealthEpoch = _healthWriteEpoch;
		const bootPlaylistsEpoch = _playlistsWriteEpoch;
		const bootAllTracksEarly = canBootAllTracksEarly({
			remembered: uiPrefs.last_playlist,
			url_playlist_id: urlPlaylistId,
			source,
			spotify_selected_id: spotifySelectedId
		});
		let bootPaneRestored = false;
		// LIBM-138: a boot that opens another pane never walks All Tracks.
		if (!bootAllTracksEarly) bootListingWalkSettled();
		let bootPaneDone: Promise<void> | null = null;
		const healthPromise = getHealthAtBoot(getHealth);
		const playlistsPromise = bootPlaylistsPrefetch();
		try {
			await hydrateRuntimePolicy();
			if (bootAllTracksEarly) {
				// A ui-prefs contract failure (PR #7483) is shown AND fails the boot, never swallowed.
				await bootTracksPrefetch().prefsPromise.catch((exc: unknown) => {
					pushToast(`Settings did not load: ${String(exc)}`, 'error');
					throw exc;
				});
				const healthRes = await healthPromise;
				libraryHealthError = null;
				allTracksCount = reconcileBootSnapshot({
					bootEpoch: bootHealthEpoch,
					currentEpoch: _healthWriteEpoch,
					bootValue: healthRes.health.state_db.tracks,
					currentValue: allTracksCount
				});
				if (!(source === 'spotify' && spotifySelectedId !== null)) {
					// Start the pane but do not wait for it: the tree used to sit on
					// "Loading playlists..." until the whole All Tracks walk had paged
					// through the library, 25 s at 10k tracks (#3985). The first-page
					// fetch is already in flight, so painting the tree beside it does
					// not delay first rows.
					bootPaneDone = _restoreBootPane();
					bootPaneDone.catch(() => {}); // surfaced by the await below
					bootPaneRestored = true;
				}
			}
			const lists = await playlistsPromise;
			if (!bootAllTracksEarly) {
				const healthRes = await healthPromise;
				libraryHealthError = null;
				allTracksCount = reconcileBootSnapshot({
					bootEpoch: bootHealthEpoch,
					currentEpoch: _healthWriteEpoch,
					bootValue: healthRes.health.state_db.tracks,
					currentValue: allTracksCount
				});
			}
			playlists = reconcileBootSnapshot({
				bootEpoch: bootPlaylistsEpoch,
				currentEpoch: _playlistsWriteEpoch,
				bootValue: lists,
				currentValue: playlists
			});
			_prefetchPlaylistTreeIntent(lists);
			const rememberedPlaylist = uiPrefs.last_playlist;
			if (rememberedPlaylist !== null && rememberedPlaylist.kind === 'playlist') {
				prefetchPlaylistFirstPage(rememberedPlaylist.playlist_id);
			}
			// Playlist navigation is ready even while the initial track pane loads.
			playlistsLoading = false;
			// Open-to-tree: performance.now() already counts from navigation start.
			// The old `now() - startedAt` subtracted an epoch (timeOrigin) from a
			// relative clock and clamped to 0, so the PERF-UI-05 gate read 0 ms on
			// every run whatever the tree actually took (#3985).
			recordPlaylistTreeReadyMs(measurePlaylistTreeReadyMs());
			bootScheduler.defer('browser-panel:refresh-playlist-availability', () => {
				void _refreshPlaylists();
			});
			if (_playlistsWriteEpoch === bootPlaylistsEpoch) {
				await _sweepBlankPlaylists(lists);
			}
			if (source === 'spotify' && spotifySelectedId !== null) {
				const selected = playlists.find(
					(playlist) =>
						playlist.vendor === 'spotify' && playlist.playlist_id === spotifySelectedId
				);
				if (selected === undefined) {
					spotifyPendingError = `Spotify playlist ${spotifySelectedId} is not imported`;
				} else {
					_selectSpotifyPlaylist(selected, false);
				}
			} else if (!bootPaneRestored) {
				await _restoreBootPane();
			}
			if (bootPaneDone !== null) await bootPaneDone;
		} catch (exc) {
			if (isPageGoingAway()) return;
			libraryHealthError = exc instanceof Error ? exc.message : String(exc);
			playlistsError = String(exc);
			pushToast(`browser init failed: ${String(exc)}`, 'error');
			throw exc;
		} finally {
			playlistsLoading = false;
			libraryBootSettled = true;
			void _refreshSoftConnDots();
			// Reconcile runs in finally so it never races the boot tree/pane but still
			// resolves when playlist boot throws (#3750).
			void _loadReconcileSummary();
		}
	}

	/**
	 * Open the first pane on boot instead of leaving it blank.
	 *
	 * /performance used to launch with playlist_id=null on every pane, so the
	 * track table was empty until a human clicked a playlist - indistinguishable
	 * from a load that failed. This restores the pane the user last had, falling
	 * back to All Tracks, and deliberately does NOTHING when the library is empty:
	 * an empty table there is the honest state, not a default worth faking.
	 *
	 * _navRestoring suppresses the back-stack entry, matching goBack(): booting
	 * into a pane is not a navigation the user can go "back" from.
	 */
	async function _restoreBootPane(): Promise<void> {
		const target = panes[0];
		const deepLinked = target.playlist_id !== null; // a deep link already claimed it
		// A list opened while the saved tabs were being read (a tree click once
		// the playlists painted) claims the pane too: boot never loads over it.
		const unclaimed = (): boolean => !deepLinked && target.playlist_id === null;
		if (await libraryTabs.restore(unclaimed)) return;
		if (!unclaimed()) return;
		const choice = resolveBootPlaylist({
			remembered: uiPrefs.last_playlist,
			known_playlist_ids: treeNodes.map((n) => n.playlist_id),
			all_tracks_count: allTracksCount ?? 0,
			url_playlist_id: urlPlaylistId
		});
		if (choice === null) return; // empty library - keep the explicit empty state
		const node = _nodeForNav({
			playlist_id: choice.playlist_id,
			playlist_name: choice.name,
			selected_id: null,
			scroll_top: 0,
			search: ''
		});
		if (node === null) return;
		_navRestoring = true;
		try {
			await _loadPane(target, {
				playlist_id: node.playlist_id,
				name: node.name,
				track_count: choice.kind === 'all_tracks' ? (allTracksCount ?? 0) : node.track_count,
				broken_count: choice.kind === 'all_tracks' ? (allTracksBrokenCount ?? 0) : node.broken_count,
				kind: node.kind,
				children: node.children
			});
		} finally {
			_navRestoring = false;
		}
	}

	// -------------------------------------------------------- source modes

	function _loadSpotifyPanel(): void {
		spotifyPanelError = null;
		spotifyPanelLoad ??= import('./browser/SpotifySourcePanel.svelte').then(
			(mod) => {
				SpotifySourcePanel = mod.default;
			},
			(exc: unknown) => {
				spotifyPanelLoad = null;
				spotifyPanelError = exc instanceof Error ? exc.message : String(exc);
				console.error('[spotify] Spotify panel failed to load:', exc);
			}
		);
	}

	$effect(() => {
		if (source === 'spotify' && SpotifySourcePanel === null) _loadSpotifyPanel();
	});

	function selectSpotifySource(): void {
		historyOpen = false;
		explorerOpen = false;
		soundcloudOpen = false;
		source = 'spotify';
		_writeSpotifyQuery(spotifySelectedId);
	}

	function selectCollectionSource(): void {
		historyOpen = false;
		explorerOpen = false;
		soundcloudOpen = false;
		source = 'collection';
		_syncCollectionPlaylistQuery();
	}

	function selectHistorySource(): void {
		if (source !== 'collection') selectCollectionSource();
		explorerOpen = false;
		soundcloudOpen = false;
		historyOpen = true;
		if (HistorySourcePanel !== null) return;
		historyPanelError = null;
		import('./browser/HistorySourcePanel.svelte').then(
			(mod) => {
				HistorySourcePanel = mod.default;
			},
			(exc: unknown) => {
				historyPanelError = exc instanceof Error ? exc.message : String(exc);
				console.error('[history] History panel failed to load:', exc);
			}
		);
	}

	function selectExplorerSource(): void {
		if (source !== 'collection') selectCollectionSource();
		historyOpen = false;
		soundcloudOpen = false;
		explorerOpen = true;
		if (ExplorerSourcePanel !== null) return;
		explorerPanelError = null;
		import('./browser/ExplorerSourcePanel.svelte').then(
			(mod) => {
				ExplorerSourcePanel = mod.default;
			},
			(exc: unknown) => {
				explorerPanelError = exc instanceof Error ? exc.message : String(exc);
				console.error('[explorer] Explorer panel failed to load:', exc);
			}
		);
	}

	function selectSoundcloudSource(): void {
		if (source !== 'collection') selectCollectionSource();
		historyOpen = false;
		explorerOpen = false;
		soundcloudOpen = true;
		if (SoundcloudSourcePanel !== null) return;
		soundcloudPanelError = null;
		import('./browser/SoundcloudSourcePanel.svelte').then(
			(mod) => {
				SoundcloudSourcePanel = mod.default;
			},
			(exc: unknown) => {
				soundcloudPanelError = exc instanceof Error ? exc.message : String(exc);
				console.error('[soundcloud] SoundCloud panel failed to load:', exc);
			}
		);
	}

	/** Issue #9747: an Explorer folder goes through the same bus command agents use. */
	function openExplorerFolderUi(path: string, recursive: boolean): void {
		void runPerformanceCommandFromUi({
			type: 'browser_select_playlist',
			playlist_id: explorerFolderNode({ path, recursive }).playlist_id
		});
	}

	/** A History night saved as a playlist: back to the tree with the new playlist open. */
	async function openSavedHistoryPlaylist(playlistId: string): Promise<void> {
		await _refreshPlaylists();
		selectCollectionSource();
		await runPerformanceCommandFromUi({ type: 'browser_select_playlist', playlist_id: playlistId });
	}

	function selectSpotifyPlaylist(playlist: PlaylistSummaryHydrated): void {
		_selectSpotifyPlaylist(playlist, true);
	}

	function _selectSpotifyPlaylist(playlist: PlaylistSummaryHydrated, writeQuery: boolean): void {
		spotifySelectedId = playlist.playlist_id;
		rememberSpotifyRecent(playlist.playlist_id);
		if (writeQuery) _writeSpotifyQuery(playlist.playlist_id);
		const node: PlaylistNode = {
			playlist_id: playlist.playlist_id,
			name: playlist.name,
			track_count: playlist.track_count,
			broken_count: playlistBrokenCount(playlist),
			kind: 'playlist',
			children: []
		};
		void _loadPane(panes[activePane], node);
		void _loadSpotifyPendingTracks(playlist.playlist_id);
	}

	async function _loadSpotifyPendingTracks(playlistId: string): Promise<void> {
		const sequence = ++spotifyPendingSequence;
		spotifyPendingTracks = null;
		spotifyPendingLoading = true;
		spotifyPendingError = null;
		try {
			const pending = await getSpotifyPendingTracks(playlistId);
			if (sequence !== spotifyPendingSequence) return;
			spotifyPendingTracks = pending;
		} catch (exc) {
			if (sequence !== spotifyPendingSequence) return;
			spotifyPendingError = String(exc);
		} finally {
			if (sequence === spotifyPendingSequence) spotifyPendingLoading = false;
		}
	}

	function _replaceQueryParams(params: URLSearchParams): void {
		const url = new URL(window.location.href);
		url.search = params.toString();
		replaceState(formatReplaceStateUrl(url), {});
	}

	function _writeSpotifyQuery(playlistId: string | null): void {
		const url = new URL(window.location.href);
		_replaceQueryParams(
			writeLv1(url.searchParams, { source: 'spotify', playlist_id: playlistId })
		);
	}

	function _writeCollectionQuery(playlistId: string | null): void {
		const url = new URL(window.location.href);
		_replaceQueryParams(
			writeLv1(url.searchParams, { source: 'collection', playlist_id: playlistId })
		);
	}

	function _syncCollectionPlaylistQuery(): void {
		const pane = panes[0];
		if (pane.playlist_id === null || isMissingTracksId(pane.playlist_id)) {
			_writeCollectionQuery(null);
			return;
		}
		_writeCollectionQuery(pane.playlist_id);
	}

	// ------------------------------------------------- pane playlist loading

	function _navSnap(): NavSnap {
		const p = panes[activePane];
		return {
			playlist_id: p.playlist_id,
			playlist_name: p.title,
			selected_id: p.selected_id,
			scroll_top: p.scroll_top,
			search: p.search
		};
	}

	function _pushNav(): void {
		if (_navRestoring) return;
		const snap = _navSnap();
		const last = navHistory.length > 0 ? navHistory[navHistory.length - 1] : null;
		if (
			last !== null &&
			last.playlist_id === snap.playlist_id &&
			last.selected_id === snap.selected_id &&
			last.search === snap.search &&
			Math.abs(last.scroll_top - snap.scroll_top) < 8
		) {
			return;
		}
		navHistory = [...navHistory.slice(-39), snap];
	}

	function _nodeForNav(snap: NavSnap): PlaylistNode | null {
		if (snap.playlist_id === null) return null;
		if (snap.playlist_id === 'all') {
			return {
				playlist_id: 'all',
				name: 'All Tracks',
				track_count: allTracksCount ?? 0,
				broken_count: allTracksBrokenCount ?? 0,
				kind: 'all_tracks',
				children: []
			};
		}
		if (snap.playlist_id === MISSING_TRACKS_ID) {
			return missingTracksNode(allTracksBrokenCount ?? 0);
		}
		if (isAutolistId(snap.playlist_id)) {
			return autolistNode(autolistTitle, 0);
		}
		const session = historySessionAddress(snap.playlist_id);
		if (session !== null) return historySessionNode(session);
		if (snap.playlist_id.startsWith('history-session:')) throw new Error('history: invalid session pane id');
		const night = historyNightDate(snap.playlist_id);
		if (night !== null) return historyNightNode(night);
		if (tagList.isTagListId(snap.playlist_id)) return tagList.tagListNode(tagList.tagListCount.value ?? 0);
		const navFolder = explorerFolder(snap.playlist_id);
		if (navFolder !== null) return explorerFolderNode(navFolder);
		// Prefix-addressed panes (taglists, Play from USB sticks) are not in
		// the library tree; their names come from their own sources on load.
		const prefixKind = snap.playlist_id.startsWith('taglist:')
			? 'taglist'
			: snap.playlist_id.startsWith('usbpl:')
				? 'usb'
				: null;
		if (prefixKind !== null) {
			return {
				playlist_id: snap.playlist_id,
				name: snap.playlist_name,
				track_count: 0,
				broken_count: 0,
				kind: prefixKind,
				children: []
			};
		}
		const found = treeNodes.find((n) => n.playlist_id === snap.playlist_id);
		if (found !== undefined) return found;
		return {
			playlist_id: snap.playlist_id,
			name: snap.playlist_name,
			track_count: 0,
			broken_count: 0,
			kind: 'playlist',
			children: []
		};
	}

	async function goBack(): Promise<void> {
		if (navHistory.length === 0) return;
		const snap = navHistory[navHistory.length - 1];
		navHistory = navHistory.slice(0, -1);
		_navRestoring = true;
		try {
			const p = panes[activePane];
			if (snap.playlist_id !== p.playlist_id) {
				const node = _nodeForNav(snap);
				if (node !== null) await _loadPane(p, node);
			}
			_setSearchNow(snap.search);
			if (snap.selected_id !== null) p.select(snap.selected_id, false);
			else clearSelection(p);
			p.rememberScroll(snap.scroll_top);
			navEpoch += 1;
			genreFilterUntil = /^genre:/i.test(snap.search) ? Date.now() + GENRE_WINDOW_MS : 0;
		} finally {
			_navRestoring = false;
		}
	}

	function selectPlaylist(node: PlaylistNode, opts?: { newTab?: boolean }): void {
		if (opts?.newTab === true) {
			_openPlaylistInNewTab(node);
			return;
		}
		void runPerformanceCommandFromUi({ type: 'browser_select_playlist', playlist_id: node.playlist_id });
	}

	function selectSmartlist(smartlist: SmartlistSummary): void {
		const node: PlaylistNode = {
			playlist_id: smartlist.id,
			name: smartlist.name,
			track_count: smartlist.count ?? 0,
			broken_count: 0,
			kind: 'smartlist',
			children: []
		};
		void _loadPane(panes[activePane], node);
	}

	async function _selectPlaylistFromCommand(playlistId: string): Promise<void> {
		const node = _nodeForNav({
			playlist_id: playlistId,
			playlist_name: playlistId,
			search: '',
			selected_id: null,
			scroll_top: 0
		});
		if (node === null) throw new Error(`browser_select_playlist: unknown playlist ${playlistId}`);
		if (node.kind === 'history') selectHistorySource();
		const samePane = panes[activePane].playlist_id === node.playlist_id;
		if (samePane && node.kind !== 'history') return;
		if (!samePane) _pushNav();
		const pane = panes[activePane];
		// Answer when the selection lands (first rows or its error), not when a
		// whole-library fill finishes: agents timed out on a visible switch.
		await untilSelectionLands(_loadPane(pane, node), (landed) =>
			$effect.root(() => {
				$effect(() => {
					if (!pane.loading) landed();
				});
			})
		);
	}

	/** The order path: a pane that landed on its error fails the order. */
	async function _selectPlaylistForOrder(playlistId: string, stableId?: string): Promise<void> {
		await _selectPlaylistFromCommand(playlistId);
		const error = panes[activePane].error;
		if (error !== null) throw new Error(`browser_select_playlist: ${error}`);
		// A row the pane does not render (filtered out, or a missing file hidden by the view)
		// cannot be selected; say so instead of answering success with nothing selected.
		if (stableId !== undefined && !_revealTrack(stableId))
			throw new Error(
				`browser_select_playlist: track ${stableId} is not shown in ${playlistId} (hidden by the current filter or view), nothing selected`
			);
	}

	/** PARITY: the order path back to a blank pane (no playlist), the state the browser starts in. */
	function _deselectPlaylistForOrder(): void {
		const pane = panes[activePane];
		if (pane.sticky) throw new Error('browser_deselect_playlist: the active tab is locked');
		if (pane.playlist_id === null) return;
		_pushNav();
		panes[activePane] = createPaneStore();
	}

	function _openPlaylistInNewTab(node: PlaylistNode): void {
		const existing = panes.findIndex((p) => p.playlist_id === node.playlist_id);
		if (existing >= 0) {
			activePane = existing;
			return;
		}
		// A free slot gets a real new tab; a full strip reuses the first unlocked one.
		let target: number | null;
		if (canAddPaneSlot(panes.length)) {
			panes.push(createPaneStore());
			target = panes.length - 1;
		} else target = resolveNewTabIndex(panes);
		if (target === null) {
			pushToast(
				`ALL ${MAX_PANE_SLOTS} LIBRARY TABS ARE LOCKED - unlock one (or free a non-sticky tab) before opening another playlist`,
				'error'
			);
			return;
		}
		if (panes[target].playlist_id === node.playlist_id) {
			activePane = target;
			return;
		}
		activePane = target;
		void _loadPane(panes[target], node);
	}

	function dropPlaylistOnTabBar(payload: PlaylistDragPayload): void {
		const node: PlaylistNode = {
			playlist_id: payload.playlist_id,
			name: payload.name,
			track_count: payload.track_count,
			broken_count: 0,
			kind: payload.kind,
			children: []
		};
		_openPlaylistInNewTab(node);
	}

	function togglePaneSticky(index: number): void {
		if (index < 0 || index >= panes.length) return;
		panes[index].sticky = !panes[index].sticky;
	}

	function addBlankPaneSlot(): void {
		if (!canAddPaneSlot(panes.length)) return;
		panes.push(createPaneStore());
		activePane = panes.length - 1;
	}

	function reorderPaneTabs(from: number, to: number): void {
		activePane = reorderPanesInPlace(panes, from, to, activePane);
	}

	async function saveAsPlaylistUi(index: number): Promise<void> {
		const p = panes[index];
		if (p.playlist_id !== null) return;
		const name = await askPlaylistName('Save blank list as playlist', '');
		if (name === null) return;
		try {
			const created = await createPlaylist(name.trim());
			await _refreshPlaylists();
			const stableIds = p.rows.map((r) => r.stable_id);
			if (stableIds.length > 0) {
				const { etag } = await getPlaylistTracksEtag(created.playlist_id);
				await replacePlaylistTracks(created.playlist_id, etag, stableIds);
			}
			activePane = index;
			await _loadPane(p, {
				playlist_id: created.playlist_id,
				name: created.name,
				track_count: stableIds.length,
				broken_count: 0,
				kind: 'playlist',
				children: []
			});
			pushToast(`Saved as playlist "${created.name}"`, 'info');
		} catch (exc) {
			pushToast(`save as playlist failed: ${String(exc)}`, 'error');
		}
	}

	// LIBTREE-01/02: only the newest playlist re-read repaints, so a slow GET
	// from an earlier tree-order event cannot put an older order back.
	// Every direct playlist read goes through it (refresh, blank sweep, create).
	const _readPlaylists = createLatestRead(listPlaylistsHydrated);

	async function _refreshPlaylists(): Promise<void> {
		try {
			await _readPlaylists(async (rows) => {
				// Codex P2 on #6186 (r4265141178, r4266059809): rows read while a
				// tree order write is busy can predate it; every reader keeps the
				// newest optimistic order over them. The writer refreshes once idle.
				playlists = _writePlaylistTreeOrder.overlay(rows);
				_playlistsWriteEpoch += 1;
				await _sweepBlankPlaylists(playlists);
			});
		} catch (exc) {
			if (isPageGoingAway()) return;
			console.error(`[playlists] refresh failed: ${String(exc)}`);
		}
	}

	/**
	 * Re-read the library listing WITHOUT disturbing the user: the all-tracks
	 * count plus every loaded pane's rows, replaced in place so selection and
	 * scroll survive.
	 *
	 * Deliberately NOT routed through _loadPane: beginLoad() clears
	 * selected_id, selected_ids and scroll_top, which is correct for a
	 * user-initiated playlist switch and destructive for a background
	 * invalidation. Editing one track's rating must not scroll the pane back
	 * to the top and drop a 40-row multi-selection.
	 *
	 * Failures log rather than toast: this runs unattended (WS events and a
	 * 60s timer), so a toast per failure during a daemon restart would bury
	 * the UI in noise. The stale rows stay on screen and the next event or
	 * tick retries.
	 *
	 * Never call this directly: go through `_libraryRefreshGate.request()`,
	 * which decides when a background refetch may run and coalesces overlapping
	 * triggers. See the comment on that binding.
	 */
	async function _refreshLibraryRowsOnce(): Promise<void> {
		await runLibraryRefreshPass({
			sideLoads: [_loadIngestCoverage, _loadReconcileSummary, _refreshPlaylists],
			refreshCountAndPanes: _refreshCountAndPanes,
			retryBootPane: _retryStrandedBootPane,
			onSideLoadError: (exc) => {
				if (isPageGoingAway()) return;
				if (!isTransientNetworkError(String(exc))) {
					console.error(`[library-refresh] side read failed: ${String(exc)}`);
				}
			}
		});
	}

	async function _refreshCountAndPanes(): Promise<boolean> {
		try {
			// `fresh` because this runs OFF a library-change event: a body
			// shared from before that change would paint a stale count and
			// leave it there until the next event. The mount-time read in
			// `_init` above has no such constraint and shares one.
			const healthRes = await getHealthFreshWithRetry(getHealth);
			// RAW state_db row total, the same population `_init` writes: it
			// only says whether the library has rows, and All Tracks nodes
			// pair it with `allTracksBrokenCount` like any playlist's
			// track_count. Every NON-BROKEN total reads
			// `allTracksNonBrokenCount` and shows unknown while it is null;
			// never substitute this for it, nor it for this (Sol P1, #4014).
			allTracksCount = healthRes.health.state_db.tracks;
			_healthWriteEpoch += 1;
		} catch (exc) {
			if (isPageGoingAway()) return false;
			if (!isTransientNetworkError(String(exc))) {
				console.error(`[library-refresh] track count refresh failed: ${String(exc)}`);
			}
		}
		for (const p of panes) {
			// A blank pane has nothing to refresh. Skip blocking loads
			// (`loading`) and All Tracks background fills (`load_progress`).
			if (p.playlist_id === null || p.loading || p.load_progress !== null) continue;
			// Snapshotted BEFORE the await, then rechecked after it: the user
			// can switch this pane to another playlist while the fetch is in
			// flight, and writing the response then would paint pane B with
			// pane A's rows. The ETag design means the next WRITE 412s rather
			// than corrupting anything, so this is a display-level fix, but a
			// pane showing another playlist's tracks is still wrong on screen.
			const requestedPlaylistId = p.playlist_id;
			try {
				if (p.kind === 'usb') {
					await (await usbPaneSource()).refreshUsbPane(p);
					continue;
				}
				const result =
					requestedPlaylistId === 'all'
						? await _fetchAllRows()
						: isMissingTracksId(requestedPlaylistId)
							? await fetchMissingTrackRows()
							: isAutolistId(requestedPlaylistId)
								? await _fetchAutolistRows(autolistSelection)
								: p.kind === 'smartlist'
								? await _fetchSmartlistRows(requestedPlaylistId)
								: await _fetchPlaylistRows(requestedPlaylistId);
				if (p.playlist_id !== requestedPlaylistId) continue;
				p.rows = result.rows;
				p.truncated = result.truncated;
				p.etag = result.etag;
				p.match_total = result.match_total;
				// A search-hit selection names search rows; the playlist refresh
				// must not rebuild it from playlist rows.
				if (!(p === pane && wholeCollectionActive)) pruneSelection(p, result.rows);
			} catch (exc) {
				if (isPageGoingAway()) return false;
				if (!isTransientNetworkError(String(exc))) {
					console.error(
						`[library-refresh] pane ${requestedPlaylistId} refresh failed: ${String(exc)}`
					);
				}
			}
		}
		return true;
	}

	async function _retryStrandedBootPane(): Promise<void> {
		// A boot health read that joined an in-flight coalesced entry can settle
		// with a snapshot from BEFORE a change this same trigger exists to react
		// to (request-coalescer.ts's `forceInFlight: false` on the
		// 'initial-connect' resync deliberately leaves such an entry untouched -
		// see its docstring). _restoreBootPane() then saw a falsely-empty
		// library and left panes[0] unclaimed on purpose, and nothing above this
		// point ever retries it (blank panes are explicitly skipped). The fresh
		// count just read above may have corrected that, so retry now rather
		// than stranding the pane blank until a manual reload - see
		// `shouldRetryBootPane`'s own doc comment for the decision and why it
		// is a separate, pure, real-module-tested function.
		if (
			shouldRetryBootPane({
				boot_pane_playlist_id: panes[0].playlist_id,
				source,
				spotify_selected_id: spotifySelectedId
			})
		) {
			await _restoreBootPane();
		}
	}

	/**
	 * The only entry point for a background library refresh: WHEN it may run,
	 * and how many times.
	 *
	 * Six triggers feed it (`subscribeKind('tracks')`, `subscribeKind('plays')`,
	 * `subscribeKind('playlists')`, `subscribeKind('smartlists')`, `subscribeResync`
	 * and the 60s degraded-path poll)
	 * and a single gap-revealing
	 * `library.changed` frame fires two of them for ONE event. Unguarded that is
	 * concurrent full library reads racing to write the same panes; the gate's
	 * coalescer makes it one run plus one trailing run (`$lib/rb/coalesce`).
	 *
	 * PERFMODE-04 on top of that: no background refetch AT ALL while a deck is
	 * playing. A refresh is a full library read per open pane followed by a
	 * `p.rows` reassignment that re-renders the whole list, and every trigger
	 * above fires from something the DJ did NOT ask for right now - someone
	 * else's rating PATCH, a bulk edit, a find/replace, a WS reconnect. Mid-mix
	 * that is main-thread time competing with the audio graph for no benefit the
	 * DJ can see, because they are looking at the decks.
	 *
	 * Deferred, never dropped: the gate owes the run and pays it the moment
	 * playback stops, or sooner if the user touches the pane (see
	 * `_noteLibraryInteraction`).
	 */
	const _libraryRefreshGate = createPlayingGate({
		kind: 'library-refresh-deferred',
		isPlaying: anyDeckPlaying,
		run: _refreshLibraryRowsOnce
	});

	/** A library change: held lists go stale NOW, even while the refetch waits (LIBM-171). */
	function _requestLibraryRefresh(): void {
		invalidateLibraryIndex();
		clearPlaylistRowCache();
		_libraryRefreshGate.request();
	}

	// PERF-MON16 round 10: the launch painted the browser's cached index and the engine's answer
	// differed; refresh the panes the same deferred way as any other library change.
	$effect(() => onLibraryIndexReplaced(() => _libraryRefreshGate.request()));

	// The reactive read IS the drain trigger: `anyDeckPlaying` touches every
	// deck's transport state, so this effect re-runs the instant the last deck
	// stops and the owed refresh lands with no polling anywhere.
	//
	// untrack around the drain for the same reason PerfMeters untracks its
	// sampler: the refresh it starts reads and writes pane state, and anything
	// it touches synchronously would otherwise become a dependency of the effect
	// that started it. The transport read is the only dependency this may have.
	$effect(() => {
		if (!anyDeckPlaying()) untrack(() => _libraryRefreshGate.drain());
	});

	/**
	 * Scrolling, selecting or searching the library is an explicit request for
	 * fresh rows, so a deferred refresh is released even though audio is live -
	 * yielded to an idle slot rather than run on the gesture path. A no-op (one
	 * boolean read) when nothing is owed, which is the common case.
	 */
	function _noteLibraryInteraction(): void {
		_libraryRefreshGate.flushOnInteraction();
	}

	/** Auto-delete blank untitled empties (never renamed / non-empty). */
	async function _sweepBlankPlaylists(
		lists: typeof playlists = playlists
	): Promise<void> {
		const toDelete = collectBlankPlaylistDeletes(lists);
		if (toDelete.length === 0) return;
		let deletedAny = false;
		for (const playlistId of toDelete) {
			const row = lists.find((p) => p.playlist_id === playlistId);
			if (row === undefined) continue;
			try {
				const { etag } = await getPlaylistTracksEtag(playlistId);
				await deletePlaylist(playlistId, etag);
				clearPlaylistCreateGrace(playlistId);
				deletedAny = true;
			} catch (exc) {
				console.info(
					`[playlist-blank] delete failed ${playlistId}: ${String(exc)}`
				);
			}
		}
		if (deletedAny) {
			await _readPlaylists((rows) => {
				playlists = _writePlaylistTreeOrder.overlay(rows);
			});
		}
	}

	/** '+' create: default name + grace, return id for in-place rename focus. */
	async function createPlaylistUi(): Promise<string | null> {
		try {
			const created = await createPlaylist(DEFAULT_PLAYLIST_NAME);
			markPlaylistCreateGrace(created.playlist_id);
			// Refresh without sweeping away the brand-new blank (still in grace).
			await _readPlaylists((rows) => {
				playlists = _writePlaylistTreeOrder.overlay(rows);
			});
			return created.playlist_id;
		} catch (exc) {
			pushToast(`create playlist failed: ${String(exc)}`, 'error');
			return null;
		}
	}

	/** LIBM-16518: rekordbox Create playlist from selection (mimicked). */
	async function newPlaylistFromSelectionUi(ids: string[]): Promise<void> {
		try {
			await createPlaylistFromSelection(ids, renderedRows, {
				create: async (name) => {
					const created = await createPlaylist(name);
					markPlaylistCreateGrace(created.playlist_id);
					return created.playlist_id;
				},
				add: appendTracksToPlaylist,
				reveal: async (playlistId) => {
					await _readPlaylists((rows) => {
						playlists = _writePlaylistTreeOrder.overlay(rows);
					});
					requestTreeRename(playlistId);
					await runPerformanceCommandFromUi({ type: 'browser_select_playlist', playlist_id: playlistId });
				}
			});
			pushToast(addToPlaylistToastMessage(ids.length, DEFAULT_PLAYLIST_NAME), 'info');
		} catch (exc) {
			pushToast(`new playlist from selection failed: ${exc instanceof Error ? exc.message : String(exc)}`, 'error');
		}
	}

	async function toggleForbidDuplicates(node: PlaylistNode): Promise<void> {
		if (
			node.kind !== 'playlist' ||
			node.playlist_id === 'all' ||
			isMissingTracksId(node.playlist_id) ||
			isAutolistId(node.playlist_id) ||
			isInboxPlaylistId(node.playlist_id)
		)
			return;
		try {
			const { etag } = await getPlaylistTracksEtag(node.playlist_id);
			await patchPlaylist(node.playlist_id, etag, {
				forbid_duplicates: !node.forbid_duplicates
			});
			node.forbid_duplicates = !node.forbid_duplicates;
			await _refreshPlaylists();
			pushToast(
				node.forbid_duplicates
					? 'Forbid duplicates enabled'
					: 'Forbid duplicates disabled',
				'info'
			);
		} catch (exc) {
			pushToast(`forbid duplicates failed: ${String(exc)}`, 'error');
		}
	}

	/** LIBTREE-01/02: store a new tree order. Repaints at once, then writes one
	 * PUT at a time so the newest drag is the last order stored; a failed write
	 * puts the pre-write ORDER back on the current rows even if the server cannot be re-read. */
	const _writePlaylistTreeOrder = createTreeOrderWriter({
		read: () => playlists,
		write: (rows) => {
			playlists = rows;
		},
		put: putPlaylistTreeOrder,
		refresh: _refreshPlaylists,
		notify: pushToast
	});

	function movePlaylistUi(movedId: string, targetId: string, place: DropPlace): void {
		const order = treeOrderIds(playlists).filter((id) => !isInboxPlaylistId(id));
		const next = movePlaylistInOrder(order, movedId, targetId, place);
		// The row moving under the pointer is the confirmation; no toast.
		if (next !== null) void _writePlaylistTreeOrder(next);
	}

	function sortPlaylistsByNameUi(): void {
		void _writePlaylistTreeOrder(
			nameSortedIds(playlists).filter((id) => !isInboxPlaylistId(id)),
			'Playlists sorted A-Z'
		);
	}

	async function renamePlaylistUi(node: PlaylistNode, name: string): Promise<void> {
		if (
			node.kind === 'all_tracks' ||
			node.playlist_id === 'all' ||
			isMissingTracksId(node.playlist_id) ||
			isAutolistId(node.playlist_id) ||
			isInboxPlaylistId(node.playlist_id)
		)
			return;
		const next = name.trim();
		if (next === '' || next === node.name) return;
		try {
			const { etag } = await getPlaylistTracksEtag(node.playlist_id);
			await renamePlaylist(node.playlist_id, etag, next);
			clearPlaylistCreateGrace(node.playlist_id);
			await _refreshPlaylists();
			pushToast(`Renamed to "${next}"`, 'info');
		} catch (exc) {
			pushToast(`rename failed: ${String(exc)}`, 'error');
		}
	}

	async function deletePlaylistUi(node: PlaylistNode): Promise<void> {
		if (
			node.kind === 'all_tracks' ||
			node.playlist_id === 'all' ||
			isMissingTracksId(node.playlist_id) ||
			isAutolistId(node.playlist_id) ||
			isInboxPlaylistId(node.playlist_id)
		)
			return;
		const skip = uiPrefs.confirm.delete_playlist === false;
		if (!skip) {
			const choice = await askBrowserConfirm({
				title: 'Delete playlist',
				message: `Delete playlist "${node.name}"?`,
				primaryLabel: 'Delete',
				secondaryLabel: 'Cancel'
			});
			if (!choice.ok) return;
			if (choice.remember) setConfirmPref('delete_playlist', false);
		}
		try {
			const { etag } = await getPlaylistTracksEtag(node.playlist_id);
			await deletePlaylist(node.playlist_id, etag);
			await _refreshPlaylists();
			pushToast(`Deleted playlist "${node.name}"`, 'info');
		} catch (exc) {
			pushToast(`delete failed: ${String(exc)}`, 'error');
		}
	}

	async function duplicatePlaylistUi(node: PlaylistNode): Promise<void> {
		if (node.kind === 'all_tracks' || node.playlist_id === 'all') return;
		try {
			const { etag } = await getPlaylistTracksEtag(node.playlist_id);
			const copy = await duplicatePlaylist(node.playlist_id, etag);
			await _refreshPlaylists();
			pushToast(`Duplicated as "${copy.name}"`, 'info');
		} catch (exc) {
			pushToast(`duplicate failed: ${String(exc)}`, 'error');
		}
	}

	let folderDupPrompt = $state<{
		rows: UploadFileResult[];
		resolve: (decisions: Map<string, PossibleDupDecision> | null) => void;
	} | null>(null);

	function askPossibleDups(
		rows: UploadFileResult[]
	): Promise<Map<string, PossibleDupDecision> | null> {
		return new Promise((resolve) => {
			folderDupPrompt = { rows, resolve };
		});
	}

	async function folderDropOnPlaylistTree(event: DragEvent): Promise<void> {
		const dt = event.dataTransfer;
		if (dt === null) return;
		// Read the folder name BEFORE the first await: the drag data store is
		// only readable while the drop event is being dispatched.
		const droppedFolder = collectDroppedFolderName(dt);
		const files = await collectDroppedAudioFiles(dt);
		if (files.length === 0) {
			pushToast('No audio files in that drop', 'error');
			return;
		}
		const folderName =
			droppedFolder ?? files[0]?.name.split('/')[0]?.trim() ?? 'New playlist';
		try {
			const result = await ingestFolderToNewPlaylist({
				files,
				folderName,
				onPossibleDups: (rows) => askPossibleDups(rows),
				onQueuedRefreshError: (err) =>
					pushToast(`analysis for "${folderName.trim()}" not started: ${String(err)}`, 'error')
			});
			await _refreshPlaylists();
			await _selectPlaylistFromCommand(result.playlistId);
			pushToast(
				`Created "${folderName.trim()}" with ${result.added} track(s) (${result.staged} new, ${result.skippedDup} linked duplicate(s))`,
				'info'
			);
		} catch (exc) {
			pushToast(`folder drop failed: ${String(exc)}`, 'error');
		}
	}

	async function dropTracksOnPlaylist(playlistId: string, stableIds: string[]): Promise<void> {
		if (playlistDropPlan(panes[activePane].playlist_id) === 'file-from-inbox') {
			try {
				await appendTracksToPlaylist(playlistId, stableIds);
				invalidatePlaylistFirstPage(playlistId);
				await _refreshPlaylists();
				_trackCrudToast(inboxFiledToastMessage(stableIds.length));
			} catch (exc) {
				pushToast(`playlist drop failed: ${String(exc)}`, 'error');
			}
			return;
		}
		const remembered = uiPrefs.confirm.playlist_drop_mode;
		let mode: 'add' | 'move' | null = remembered ?? null;
		if (mode === null) {
			const choice = await askBrowserConfirm({
				title: 'Drop onto playlist',
				message: `Drop ${stableIds.length} track(s).\n\nAdd keeps them on the source playlist; Move transfers membership.`,
				primaryLabel: 'Add',
				secondaryLabel: 'Move',
				showDefault: true
			});
			if (choice.cancelled) return;
			mode = choice.ok ? 'add' : 'move';
			if (choice.remember || choice.setDefault) {
				setConfirmPref('playlist_drop_mode', mode);
			}
		}
		try {
			let effectiveMode: 'add' | 'move' = 'add';
			if (mode === 'move') {
				const srcId = panes[activePane].playlist_id;
				if (srcId !== null && srcId !== 'all' && srcId !== playlistId) {
					const dest = await getPlaylistTracksEtag(playlistId);
					const src = await getPlaylistTracksEtag(srcId);
					await transferPlaylistTracks(playlistId, dest.etag, {
						stable_ids: stableIds,
						mode: 'move',
						source_playlist_id: srcId,
						source_etag: src.etag
					});
					invalidatePlaylistFirstPage(srcId);
					effectiveMode = 'move';
				} else {
					await appendTracksToPlaylist(playlistId, stableIds);
				}
			} else {
				await appendTracksToPlaylist(playlistId, stableIds);
			}
			invalidatePlaylistFirstPage(playlistId);
			if (effectiveMode === 'move') {
				const node = _currentNode(panes[activePane]);
				if (node !== null) await _loadPane(panes[activePane], node);
			}
			await _refreshPlaylists();
			const target = playlists.find((row) => row.playlist_id === playlistId)?.name ?? 'playlist';
			_trackCrudToast(
				effectiveMode === 'add'
					? addToPlaylistToastMessage(stableIds.length, target)
					: `Moved ${stableIds.length} ${stableIds.length === 1 ? 'track' : 'tracks'} to "${target}"`
			);
		} catch (exc) {
			pushToast(`playlist drop failed: ${String(exc)}`, 'error');
		}
	}

	function loadAutolistUi(selection: AutolistSelection, title: string): void {
		autolistSelection = selection;
		autolistTitle = title;
		const node = autolistNode(title, 0);
		if (pane.playlist_id !== AUTOLIST_ID) _pushNav();
		void _loadPane(panes[activePane], node);
	}

	async function _fetchAutolistRows(
		selection: AutolistSelection
	): Promise<{
		rows: BrowserRow[];
		truncated: boolean;
		etag: string;
		match_total: null;
	}> {
		if (!hasAutolistSelection(selection)) {
			return { rows: [], truncated: false, etag: '', match_total: null };
		}
		const page = await queryAutolists(selection, 0, PAGE_SIZE);
		const rows = page.tracks.map((wire, i) =>
			_rowFromPlaylistWire(wire as PlaylistTrackRowWire, i + 1)
		);
		return { rows, truncated: page.total > rows.length, etag: '', match_total: null };
	}

	function _pushPaneLoadError(
		p: PaneStore,
		node: PlaylistNode,
		label: string,
		error: string
	): void {
		if (isPageGoingAway()) return;
		const paneKey = p.playlist_id ?? node.playlist_id ?? 'pane';
		pushToast(
			`${label}: ${error}`,
			'error',
			TOAST_DEFAULT_MS,
			new Error(error),
			{
				source: 'browser-pane-load',
				playlist_id: node.playlist_id,
				playlist_name: node.name,
				pane_kind: node.kind
			},
			`browser-pane-load:${paneKey}`,
			undefined,
			{ feature: 'Library selection' }
		);
	}

	async function _loadPane(p: PaneStore, node: PlaylistNode): Promise<void> {
		// Every route into a pane funnels through here (tree click, new tab,
		// back-stack, post-mutation refresh), so this is the one place that
		// needs to remember the selection for the next boot. Folders are not
		// loadable panes, so only the two real kinds are recorded.
		if (
			p === panes[0] &&
			node.kind !== 'folder' &&
			node.kind !== 'missing_tracks' &&
			node.kind !== 'taglist' &&
			node.kind !== 'smartlist' &&
			node.kind !== 'autolist' &&
			node.kind !== 'usb' &&
			node.kind !== 'history' &&
			node.kind !== 'tag_list' &&
			node.kind !== 'explorer'
		) {
			setLastPlaylist({
				playlist_id: node.playlist_id,
				name: node.name,
				kind: node.kind
			});
			if (source === 'collection' && (node.kind === 'playlist' || node.kind === 'all_tracks')) {
				_writeCollectionQuery(node.playlist_id);
			}
		}
		// A reload of the playlist this pane already shows (post-mutation
		// refresh, undo, conflict recovery) must read the route: a prefetch
		// taken before the write would repaint the old rows with the old etag.
		// Only a switch from another playlist may join a prefetch.
		if (p.playlist_id === node.playlist_id) invalidatePlaylistFirstPage(node.playlist_id);
		// beginLoad returns the stale-response token for rapid re-selection;
		// completeLoad/failLoad no-op when a newer load superseded this one.
		const seq = p.beginLoad(node.playlist_id, node.name, node.kind);
		try {
			if (node.kind === 'usb') {
				// Play from USB (USBPLAY-05): rows come from the stick's export,
				// read only; the store also grays and restores them on unplug.
				const failure = await (await usbPaneSource()).loadUsbPane(p, seq, () => panes);
				if (failure !== null) pushToast(`playlist load failed: ${failure}`, 'error');
				return;
			}
			if (node.kind === 'history') {
				const session = historySessionAddress(node.playlist_id);
				if (session !== null) {
					const [detail, index] = await Promise.all([fetchHistorySession(session), loadAllTracksIndex()]);
					if (p.completeLoad(seq, historyNightRows(detail.plays, index, _rowFromIndexWire), false)) {
						p.title = historySessionLabel(detail.summary);
					}
					return;
				}
				// PLAYS-9745: one History night, read only, in play order with Played at.
				const date = historyNightDate(node.playlist_id);
				if (date === null) throw new Error(`history: ${node.playlist_id} is not a night id`);
				const [day, index] = await Promise.all([fetchHistoryDay(date), loadAllTracksIndex()]);
				p.completeLoad(seq, historyNightRows(day.plays, index, _rowFromIndexWire), false);
				return;
			}
			if (node.kind === 'tag_list') {
				// Issue #10028: the Tag List in its own order, read only; rows load to decks like any list.
				const [listed, index] = await Promise.all([tagList.fetchTagList(), loadAllTracksIndex()]);
				tagList.tagListCount.value = listed.count;
				p.completeLoad(seq, tagList.tagListRows(listed.items, index, _rowFromIndexWire), false);
				return;
			}
			if (node.kind === 'explorer') {
				// Issue #9747: one folder's tracks in file-name order, read only; rows load to decks like any list.
				const folder = explorerFolder(node.playlist_id);
				if (folder === null) throw new Error(`explorer: ${node.playlist_id} is not a folder id`);
				const [listed, index] = await Promise.all([
					fetchFolderTracks(folder.path, folder.recursive),
					loadAllTracksIndex()
				]);
				p.completeLoad(seq, explorerFolderRows(listed.items, index, _rowFromIndexWire), false);
				return;
			}
			if (node.kind === 'autolist') {
				await fillAutolistPane({
					pane: p,
					seq,
					selection: autolistSelection,
					pageSize: PAGE_SIZE,
					fetchPage: (offset, limit) => queryAutolists(autolistSelection, offset, limit),
					mapRow: (wire, order) =>
						_rowFromPlaylistWire(wire as PlaylistTrackRowWire, order),
					onFillError: (error) => {
						if (p.failLoad(seq, error)) {
							_pushPaneLoadError(p, node, 'autolist load failed', error);
						}
					}
				});
				return;
			}
			if (node.kind === 'all_tracks') {
				_prefetchPlaylistTreeIntent(treeNodes);
				const switchStartedAt = performance.now();
				await fillAllTracksFromIndex({
					pane: p,
					seq,
					held: heldAllTracksIndex(),
					loadIndex: loadAllTracksIndex,
					firstPage: () => fetchBootTracksFirstPage(undefined),
					mapRow: (t, order) => _rowFromIndexWire(t, order),
					carryAssets: carryPaintedRowAssets,
					progressTotal: allTracksNonBrokenCount,
					onFirstPaint: () => {
						recordPlaylistSwitchFirstRowsMs(
							'all-tracks',
							performance.now() - switchStartedAt
						);
						recordOpenToLibraryRows({ source: 'all-tracks' });
						completeLibraryUsable({ source: 'all-tracks' });
					},
					onComplete: (info) => recordLibraryLoadTiming('all-tracks', info),
					onFillError: (error) => {
						if (p.failLoad(seq, error)) {
							_pushPaneLoadError(p, node, 'playlist load failed', error);
						}
					}
				});
				return;
			}
			if (node.kind === 'taglist') {
				await fillAllTracksPane({
					pane: p,
					seq,
					fetchPage: (cursor) =>
						listTracksHydrated({ limit: PAGE_SIZE, cursor, tag: node.name }),
					mapRow: (t, order) => _rowFromListWire(t, order),
					progressTotal: node.track_count,
					onFirstPaint: () => {
						recordOpenToLibraryRows({ source: 'all-tracks' });
						completeLibraryUsable({ source: 'all-tracks' });
					},
					onComplete: (info) => recordLibraryLoadTiming('all-tracks', info),
					onFillError: (error) => {
						if (p.failLoad(seq, error)) {
							_pushPaneLoadError(p, node, 'taglist load failed', error);
						}
					}
				});
				return;
			}
			if (node.kind === 'playlist') {
				const switchStartedAt = performance.now();
				await fillPlaylistPane({
					pane: p,
					seq,
					fetchPage: (offset, limit) =>
						fetchPlaylistFirstPage(node.playlist_id, offset, limit),
					mapRow: (wire, order) => _rowFromPlaylistWire(wire, order),
					progressTotal: node.track_count,
					cacheKey: node.playlist_id,
					onFirstPaint: (decomposition) => {
						recordPlaylistSwitchFirstRowsMs(
							'playlist',
							performance.now() - switchStartedAt,
							decomposition
						);
						recordOpenToLibraryRows({ source: 'playlist' });
						completeLibraryUsable({ source: 'playlist' });
					},
					onComplete: (info) => recordLibraryLoadTiming('playlist', info),
					onFillError: (error) => {
						if (p.failLoad(seq, error)) {
							_pushPaneLoadError(p, node, 'playlist load failed', error);
						}
					}
				});
				return;
			}
			const result =
				node.kind === 'missing_tracks'
					? await fetchMissingTrackRows()
					: await _fetchSmartlistRows(node.playlist_id);
			p.completeLoad(
				seq,
				result.rows,
				result.truncated,
				result.etag,
				result.match_total
			);
			if (node.kind === 'smartlist') {
				recordOpenToLibraryRows({ source: 'playlist' });
				completeLibraryUsable({ source: 'playlist' });
			}
		} catch (exc) {
			if (p.failLoad(seq, String(exc))) {
				_pushPaneLoadError(p, node, 'playlist load failed', String(exc));
			}
		}
	}

	/** Reconstructs the minimal PlaylistNode _loadPane needs to refresh the
	 * currently-selected pane after a mutation (add-remove-reorder-tracks). */
	function _currentNode(p: PaneStore): PlaylistNode | null {
		if (p.playlist_id === null || p.playlist_id === 'all' || isMissingTracksId(p.playlist_id)) return null;
		if (isAutolistId(p.playlist_id) || p.kind === 'autolist') {
			return autolistNode(p.title, p.rows.length);
		}
		const session = historySessionAddress(p.playlist_id);
		if (session !== null) return historySessionNode(session, p.rows.length, p.title);
		const night = historyNightDate(p.playlist_id);
		if (night !== null) return historyNightNode(night, p.rows.length);
		if (tagList.isTagListId(p.playlist_id)) return tagList.tagListNode(p.rows.length);
		const paneFolder = explorerFolder(p.playlist_id);
		if (paneFolder !== null) return explorerFolderNode(paneFolder, p.rows.length);
		if (p.kind === 'smartlist') {
			return {
				playlist_id: p.playlist_id,
				name: p.title,
				track_count: p.rows.length,
				broken_count: 0,
				kind: 'smartlist',
				children: []
			};
		}
		if (p.playlist_id.startsWith('taglist:') || p.kind === 'usb') {
			return {
				playlist_id: p.playlist_id,
				name: p.title,
				track_count: p.rows.length,
				broken_count: 0,
				kind: p.kind === 'usb' ? 'usb' : 'taglist',
				children: []
			};
		}
		return {
			playlist_id: p.playlist_id,
			name: p.title,
			track_count: p.rows.length,
			broken_count: 0,
			kind: 'playlist',
			children: []
		};
	}

	function _rowFromSearchHit(wire: SearchHitWire, order: number): BrowserRow {
		return { ..._rowFromPlaylistWire(wire, order), match_context: wire.match_context };
	}

	async function _fetchAllRows(): Promise<{
		rows: BrowserRow[];
		truncated: boolean;
		etag: string;
		match_total: null;
	}> {
		// All Tracks from the library index (LIBM-171): one request when the
		// library changed, none otherwise. ?available stays 'all': FR-1 hiding is
		// client-side so the toggle flips instantly. One ring row per refresh
		// (PERF-R5 Q9). All Tracks has no membership etag.
		const startedAt = performance.now();
		const rows = rowsForIndex(await loadAllTracksIndex(), _rowFromIndexWire);
		recordLibraryLoadTiming('all-tracks', { fetchMs: performance.now() - startedAt, rows: rows.length });
		return { rows, truncated: false, etag: '', match_total: null };
	}

	async function _fetchSmartlistRows(
		id: string
	): Promise<{
		rows: BrowserRow[];
		truncated: boolean;
		etag: string;
		match_total: number;
	}> {
		const startedAt = performance.now();
		const detail = await getSmartlistTracks(id, SMARTLIST_PREVIEW_CAP);
		const rows = detail.tracks.map((wire, i) =>
			_rowFromPlaylistWire(
				{
					...wire,
					has_remote_copy: wire.has_remote_copy ?? false,
					remote_stem_status: wire.remote_stem_status ?? 'unknown',
					cloud_transfer: wire.cloud_transfer ?? null
				},
				i + 1
			)
		);
		const match_total = detail.total;
		const truncated = smartlistMatchIsTruncated(rows.length, match_total);
		recordLibraryLoadTiming('smartlist', {
			fetchMs: performance.now() - startedAt,
			rows: rows.length
		});
		return { rows, truncated, etag: '', match_total };
	}

	async function _fetchPlaylistRows(
		id: string
	): Promise<{
		rows: BrowserRow[];
		truncated: boolean;
		etag: string;
		match_total: null;
	}> {
		// Hydrated detail (contract 4) + the playlist's membership ETag
		// (add-remove-reorder-tracks: required If-Match for the write side's
		// PUT .../tracks) in one request. Never client-slice membership:
		// TrackTable's DOM virtualization keeps rendering cheap instead.
		const startedAt = performance.now();
		const { detail, etag } = await getPlaylistTracksEtag(id);
		const rows = detail.tracks.map((wire, i) => _rowFromPlaylistWire(wire, i + 1));
		recordLibraryLoadTiming('playlist', {
			fetchMs: performance.now() - startedAt,
			rows: rows.length
		});
		return { rows, truncated: false, etag, match_total: null };
	}

	// -------------------------------------------- lazy per-row hydration
	// rb-meta remains lazy for genre/streaming and analysis fallbacks. Artwork,
	// strips, and file_exists arrive inline; the
	// observer also flips row.revealed for the one-time canvas draw.

	function rowVisible(row: BrowserRow): void {
		// Already revealed: keep the object, or the row observer re-arms on the new
		// one and reveals it again every frame.
		updateRowAcrossPanes(panes, row.stable_id, (held) =>
			held.revealed === true ? held : { ...held, revealed: true }
		);
		void _hydrateRowMeta(row.stable_id);
	}

	async function _hydrateRowMeta(stable_id: string): Promise<void> {
		// Pre-#737 a track with no rekordbox mapping had every rb-meta field
		// pinned to a known constant (artwork/analysis always false), so the
		// round-trip could only confirm what the row already knew and was
		// skipped outright. #737 made artwork_available a real embedded-tag
		// read for these rows (see _local_rb_meta), so skipping the fetch
		// left the main browser permanently blind to it -- the artwork cell
		// stayed empty even when /artwork could serve real bytes. Unmapped
		// rows now pay the same one-fetch-per-visible-row cost mapped rows
		// already pay via this same IntersectionObserver-gated path.
		// Stick rows (usb- ids) have no library row: rb-meta would only 404.
		const seed =
			panes.flatMap((pane) => pane.rows).find((row) => row.stable_id === stable_id) ??
			panes.flatMap((pane) => pane.search_results).find((row) => row.stable_id === stable_id);
		if (
			seed === undefined ||
			seed.rb_meta !== null ||
			stable_id.startsWith('usb-') ||
			_inflight.has(stable_id)
		)
			return;
		_inflight.add(stable_id);
		try {
			const rb_meta = await _fetchRbMetaWithRetry(stable_id);
			updateRowAcrossPanes(panes, stable_id, (row) =>
				applySettledAvailability({ ...row, rb_meta })
			);
		} catch (exc) {
			// A track with no rekordbox vendor mapping is NOT an error any more:
			// rb-meta answers 200 with the local-vendor payload. A 404 here now
			// means an unknown stable_id, which is a real fault worth logging.
			// Loud but non-modal: a toast per row would spam during scrolling.
			// Transient fails leave rb_meta null; rowVisible can retry later
			// when the row re-enters the observer (inflight cleared).
			console.error(`rb-meta hydration failed for ${stable_id}:`, exc);
		} finally {
			_inflight.delete(stable_id);
		}
	}

	/** One retry on non-404 failure so a blip does not leave the row art-dead.
	 * A 404 (unknown stable_id) is terminal - retrying it just doubles the noise. */
	async function _fetchRbMetaWithRetry(stable_id: string): Promise<RbMeta> {
		try {
			return await fetchRbMeta(stable_id);
		} catch (exc) {
			if (exc instanceof RbApiError && exc.status === 404) throw exc;
			await new Promise((r) => setTimeout(r, 250));
			return await fetchRbMeta(stable_id);
		}
	}

	// ------------------------------------------------------- rating edits

	function rateRow(row: BrowserRow, next: number): void {
		if (row.stable_id.startsWith('usb-')) {
			pushToast('stick tracks are read only: the rating was not saved', 'error');
			return;
		}
		void _patchRating(row, next);
	}

	async function _patchRating(row: BrowserRow, next: number): Promise<void> {
		try {
			let etag = row.etag;
			if (etag === '') {
				// All Tracks rows arrive without an ETag - fetch one first.
				etag = (await getTrack(row.stable_id)).etag;
			}
			const { track, etag: fresh } = await patchTrack(row.stable_id, etag, { rating: next });
			const rating = normalizeRating(track.rating ?? null);
			updateRowAcrossPanes(panes, row.stable_id, (held) => ({ ...held, rating, etag: fresh }));
		} catch (exc) {
			if (exc instanceof ConflictError) {
				const rating = normalizeRating(exc.current.rating ?? null);
				updateRowAcrossPanes(panes, row.stable_id, (held) => ({
					...held,
					rating,
					etag: exc.etag
				}));
				pushToast('rating conflict: track changed elsewhere - showing current value', 'error');
				return;
			}
			pushToast(`rating update failed: ${String(exc)}`, 'error');
		}
	}

	// ------------------------------------------------------ comment edits

	/** LIBUX-56: the Comment cell editor's save. Same PATCH and conflict rule as a rating. */
	async function commentRow(row: BrowserRow, next: string): Promise<void> {
		if (row.stable_id.startsWith('usb-')) {
			const message = 'stick tracks are read only: the comment was not saved';
			pushToast(message, 'error');
			throw new Error(message);
		}
		try {
			const etag = row.etag === '' ? (await getTrack(row.stable_id)).etag : row.etag;
			const { etag: fresh } = await patchTrack(row.stable_id, etag, { comments: next });
			updateRowAcrossPanes(panes, row.stable_id, (held) => ({
				...held,
				comments: next,
				etag: fresh
			}));
		} catch (exc) {
			if (exc instanceof ConflictError) {
				updateRowAcrossPanes(panes, row.stable_id, (held) => ({ ...held, etag: exc.etag }));
				const message = 'comment conflict: track changed elsewhere - the comment was not saved';
				pushToast(message, 'error');
				throw new Error(message);
			}
			const message = `comment update failed: ${String(exc)}`;
			pushToast(message, 'error');
			throw new Error(message);
		}
	}

	// -------------------------------------------------------- deck loading
	// Narrowed to exactly the fields deck-load needs (not the full
	// BrowserRow) so the column-view lane's lighter ColumnTrackRow can
	// reuse this same dispatcher without depending on table-only fields
	// (strip/rb_meta/revealed) it never has.

	type LoadableRow = Pick<
		BrowserRow,
		'stable_id' | 'file_exists' | 'is_streaming' | 'edit_id' | 'in_ms' | 'out_ms' | 'is_edit' | 'valid'
	> & {
		rb_meta?: BrowserRow['rb_meta'];
		file_availability?: BrowserRow['file_availability'];
		file_path?: string | null;
		/** OFFLOAD: an offloaded row downloads before it loads. */
		offload?: BrowserRow['offload'];
	};

	function loadRow(
		row: LoadableRow,
		deck: DeckId | null,
		opts: { play?: boolean; reservation?: number; pressT0Ms?: number } = {}
	): void {
		void _loadOntoDeck(row, deck, opts);
	}

	function loadSuggest(sid: string, opts: { play?: boolean; pressT0Ms?: number } = {}): void {
		const row = { stable_id: sid, file_exists: true, is_streaming: false };
		if (opts.play) {
			const picked = pickDoubleDeck(row);
			if (picked === null) return;
			// pickDoubleDeck already reserved this deck - see _loadOntoDeck's
			// reservation gate.
			loadRow(row, picked.deck, {
				play: true,
				reservation: picked.reservation,
				...(opts.pressT0Ms === undefined ? {} : { pressT0Ms: opts.pressT0Ms })
			});
			return;
		}
		loadRow(row, null);
	}

	const playlistMemberIds = $derived(new Set(pane.rows.map((r) => r.stable_id)));
	const suggestTargetDeck = $derived(_lowestFreeDeck());
	const suggestPlayTargetDeck = $derived(suggestTargetDeck === null ? null : _pickDoubleDeckTarget().deck);
	const masterRef = $derived(
		DECK_IDS.map((d) => decks[d]).find((d) => d.is_master) ?? null
	);
	/** Filters change AutoPlay's candidate set. Sort state is intentionally absent. */
	const autoPlayFilterKey = $derived(
		[
			searchMode === 'find' ? '' : pane.search.trim(),
			searchMode,
			wholeCollectionActive ? 'collection' : 'playlist',
			uiPrefs.hide_broken_links ? 'hide-broken' : 'show-broken',
			uiPrefs.library_key_filter.join(','),
			uiPrefs.next_only_filter ? 'next-only' : 'all-next',
			nextOnlyRef?.key ?? '',
			nextOnlyRef?.bpm ?? '',
			nextOnlyRef?.energy ?? '',
			uiPrefs.compatible_filter.energy_mode ?? 'off'
		].join('|')
	);

	/** Holds the order AutoPlay walks, frozen at activation except for active
	 * filter changes (see createAutoPlayFeedSnapshot in auto-play.ts). */
	const autoPlayFeed = createAutoPlayFeedSnapshot();
	let autoPlaySnapshotActive = $state(false);
	let autoPlaySnapshotMatchesView = $state(false);

	// The AutoPlay column is hidden while disabled. Clear its active sort through
	// each pane's own owner before that happens, so the visible and published feed
	// return to that pane's natural order rather than a stale rank map. Every pane
	// is checked, not just the active one: switching tabs never mounts the other
	// three, so a sort left on an inactive pane would otherwise resurface silently
	// the next time the user tabs back to it.
	$effect(() => {
		if (uiPrefs.auto_play_enabled) return;
		for (const p of panes) {
			if (p.sort_key === 'autoplay') p.toggleSort('autoplay');
		}
	});

	// Feed AutoPlay from the SORTED, filtered view the user is actually looking
	// at - not pane.rows, which is raw stored membership and ignored the sort
	// outright.
	//
	// This means the view's own filters govern what AutoPlay can reach, which
	// is the point: with 'Hide broken links' ON, broken rows are not on screen
	// and are not candidates either. With it OFF they are fed through carrying
	// file_exists: false, and pick skips them and still reports the
	// missing-audio case. file_exists is never invented in either direction.
	//
	// The snapshot decides WHEN this may change: on activation it takes the
	// current view, and while AutoPlay runs it publishes nothing, so re-sorting
	// mid-set cannot re-order a set in flight.
	$effect(() => {
		const decision = stepAutoPlayBrowserFeed(autoPlayFeed, {
			enabled: uiPrefs.auto_play_enabled,
			playlistId: pane.playlist_id,
			renderedRows,
			filterKey: autoPlayFilterKey,
			membershipHydrating: pane.load_progress !== null
		});
		autoPlaySnapshotActive = autoPlayFeed.active;
		autoPlaySnapshotMatchesView = autoPlayFeed.matches(visibleRows);
		if (decision.publish !== null) setAutoPlayTrackFeed(pane.playlist_id, decision.publish);
	});

	/** Monotonic load counter - double-click prefers least-recent in the pair. */
	let deckLoadSeq = $state({ 1: 0, 2: 0, 3: 0, 4: 0 });
	let deckLoadTick = 0;
	/** Last deck a plain (non-replace) double-click targeted; cmd/ctrl+dblclick reuses it. */
	let lastDoubleClickDeck = $state<DeckId | null>(null);
	/**
	 * True from the instant a deck is reserved until its load/unload settles
	 * or the confirm-before-load dialog is dismissed without loading.
	 * loadSeq alone cannot tell a still-in-flight reservation apart from one
	 * that settled long ago and is now legitimately idle again - both just
	 * read as "touched more recently than 0". A picker call that lands
	 * mid-flight needs the sharper signal to exclude that deck outright
	 * rather than merely rank it lower within its tier.
	 */
	let deckReservationPending = $state<Record<DeckId, boolean>>({
		1: false,
		2: false,
		3: false,
		4: false
	});
	/**
	 * Reservation identity, deliberately separate from deckLoadSeq: a
	 * successful load bumps deckLoadSeq itself (recency for the picker), and
	 * gating release on THAT counter meant every successful load bumped it
	 * out from under its own reservation's finally, so the equality check in
	 * _releaseDeckReservation always failed and deckReservationPending never
	 * cleared after a successful load (r3920224748). This counter changes
	 * only at reservation time, never at load-settle time, so it stays
	 * stable across the reservation's own load.
	 */
	let deckReservationTick = 0;
	let deckReservationGen = $state<Record<DeckId, number>>({ 1: 0, 2: 0, 3: 0, 4: 0 });

	/**
	 * Reserve a deck slot the instant it is chosen, synchronously, before
	 * the (async) load command even starts. Regression Mon 17 Aug 2026: the
	 * old code bumped deckLoadSeq only after the load command resolved, so
	 * double-clicking two tracks in quick succession (before the first
	 * load's await settled) had both clicks read the same stale deckLoadSeq
	 * and pick the SAME deck - the second track silently replaced the first
	 * instead of landing on the other deck.
	 */
	// Returns the reservation's generation (deckReservationTick at the moment
	// of reservation) so the caller can release EXACTLY this reservation
	// later, not whichever one happens to be live on the deck by then - see
	// _releaseDeckReservation.
	function _reserveDeckSlot(deck: DeckId): number {
		deckLoadTick += 1;
		deckLoadSeq = { ...deckLoadSeq, [deck]: deckLoadTick };
		deckReservationPending = { ...deckReservationPending, [deck]: true };
		deckReservationTick += 1;
		deckReservationGen = { ...deckReservationGen, [deck]: deckReservationTick };
		return deckReservationTick;
	}

	/**
	 * Releases a reservation once its load/unload settles (_loadOntoDeck's
	 * finally) or its confirm-before-load dialog is dismissed without
	 * loading (onloadconfirmcancelled) - the two ways a reservation can end
	 * without ever changing stable_id/playing/fader.
	 *
	 * Gated on `generation` matching the deck's CURRENT deckReservationGen,
	 * not just "this deck has a pending flag" - deck-slots.ts's all-pending
	 * fallback deliberately lets a later double-click re-reserve an
	 * already-reserved deck (refusing every gesture once all 4 decks are
	 * mid-load would be worse), which creates two in-flight owners of one
	 * deck. Without this check, the EARLIER owner's finally clears the flag
	 * while the LATER owner is still loading, exposing the deck to a third
	 * gesture that collides with the still-in-flight load (r3919940011).
	 * Checked against deckReservationGen, NOT deckLoadSeq: deckLoadSeq is
	 * also bumped on load SUCCESS (recency for the picker), so gating on it
	 * meant a reservation's own successful load invalidated its own release
	 * (r3920224748).
	 */
	function _releaseDeckReservation(deck: DeckId, generation: number): void {
		if (deckReservationGen[deck] !== generation) return;
		deckReservationPending = { ...deckReservationPending, [deck]: false };
	}

	/** Shared read-only decision for the play label and the click reservation. */
	function _pickDoubleDeckTarget(
		opts: { shift?: boolean; replace?: boolean } = {}
	): ReturnType<typeof pickDoubleClickDeck> {
		// The picker needs master, playing and fader now, not just a load
		// counter: it used to be able to take the live master (pin
		// d2c156a503bb) precisely because those were invisible to it.
		const slots = {} as Record<DeckId, DeckSlotState>;
		for (const d of DECK_IDS) {
			slots[d] = {
				stable_id: decks[d].stable_id,
				playing: decks[d].playing,
				is_master: decks[d].is_master,
				fader: mixerState.channels[d].fader,
				loadSeq: deckLoadSeq[d],
				reservationPending: deckReservationPending[d]
			};
		}
		return pickDoubleClickDeck({
			shift: opts.shift === true,
			replace: opts.replace === true,
			decks: slots,
			lastDoubleClickDeck
		});
	}

	/** Reserve the published picker decision synchronously before loading. */
	function pickDoubleDeck(
		_row: LoadableRow,
		opts: { shift?: boolean; replace?: boolean } = {}
	): { deck: DeckId; reservation: number } | null {
		const result = _pickDoubleDeckTarget(opts);
		if (result.deck === null) {
			if (result.error !== null) pushToast(result.error, 'error');
			return null;
		}
		const reservation = _reserveDeckSlot(result.deck);
		if (opts.replace !== true) lastDoubleClickDeck = result.deck;
		return { deck: result.deck, reservation };
	}

	/**
	 * CUEOUT-15: a click on a library mini-waveform means "play it in my ears
	 * from here", always, whether or not the track is also on a deck.
	 *
	 * It used to seek EVERY deck holding that stable_id, with no check on
	 * `playing` and none on `is_master`, so a click while browsing could jump
	 * a deck that was live on air. `_loadOntoDeck` guards the master three
	 * separate ways for exactly that reason; this path guarded nothing. The
	 * browser is now a monitoring surface and never a transport control:
	 * moving a deck is what the deck's own waveform and CUE are for.
	 *
	 * `previewCueSeek` owns every refusal, because only it can tell a missing
	 * engine from a dead sink from a MIX knob at the master end.
	 */
	function previewSeek(row: LoadableRow & { bpm?: number | null }, ratio: number): void {
		// Same refusal the deck load gives (FR-1), and for the same reason: a
		// broken link has no audio to preview, and finding that out as an
		// opaque decoder error several hundred milliseconds later teaches the
		// operator nothing. `is_streaming` has no local file at all.
		if (isRemovedStickRow(row)) {
			pushToast('preview: Stick removed', 'error');
			return;
		}
		const previewRefusal = libraryAudioLoadRefusal(row);
		if (previewRefusal !== null) {
			const detail = /streaming track/i.test(previewRefusal)
				? previewRefusal
				: previewRefusal.replace(/^cannot load: /, '');
			pushToast(`preview: ${detail}`, 'error');
			return;
		}
		// The row already carries the analyzed BPM, so the tempo match (CUEOUT-15
		// R6) costs no request on the click path.
		void previewCueSeek(row.stable_id, Math.max(0, Math.min(1, ratio)), {
			trackBpm: row.bpm ?? null
		}).then((outcome) => {
			if (!outcome.ok) {
				if (outcome.reason !== PREVIEW_SUPERSEDED) pushToast(outcome.reason, 'error');
			} else if (outcome.warning !== null) {
				pushToast(outcome.warning, 'warn');
			}
		});
	}

	async function _loadOntoDeck(
		row: LoadableRow,
		deck: DeckId | null,
		opts: DeckLoadOptions = {}
	): Promise<void> {
		// A picker-chosen `deck` carries a reservation (_reserveDeckSlot) that
		// must be released on EVERY exit path here - refusal, error, or
		// success - or that slot stays wrongly excluded from every future
		// pick (see deck-slots.ts's reservationPending). Releasing is gated on
		// `opts.reservation`, not merely on `deck !== null`: the "Load onto
		// deck N" button also passes a non-null deck it never reserved, and an
		// unconditional release would clear a DIFFERENT, still-open
		// reservation on that same deck (e.g. a pending double-click confirm
		// dialog) out from under it. See _releaseDeckReservation for why a
		// generation number, not a boolean, is what makes that safe.
		let loadIntent: ReturnType<typeof beginPendingLoadPlay> | null = null;
		try {
			if (isRemovedStickRow(row)) {
				const stickMsg = 'cannot load: Stick removed';
				if (deck !== null) recordDeckLoadRefusal(deck, stickMsg);
				else pushToast(stickMsg, 'error', DECK_LOAD_ERROR_TOAST_MS);
				return;
			}
			if (row.is_edit === true && row.valid === false) {
				const message = 'cannot load: virtual edit out point exceeds the source duration';
				if (deck !== null) recordDeckLoadRefusal(deck, message);
				else pushToast(message, 'error', DECK_LOAD_ERROR_TOAST_MS);
				return;
			}
			// OFFLOAD: an offloaded track is downloaded first by the shared load hook
			// (ensureLocalBeforeLoad in dispatchPerformanceCommand), never refused as missing.
			const offloaded = rowIsOffloaded(row);
			const loadRefusal = offloaded ? null : libraryAudioLoadRefusal(row);
			if (loadRefusal !== null) {
				// Refuse before dispatchPerformanceCommand.
				if (deck !== null) recordDeckLoadRefusal(deck, loadRefusal);
				else pushToast(loadRefusal, 'error', DECK_LOAD_ERROR_TOAST_MS);
				return;
			}
			// LIBWS-06: Library mode has no decks; building one here would wake
			// the engine the mode switch tore down, so the load goes to Gig.
			// Inside the try so the finally still releases a picker reservation.
			if (library !== null) {
				library.loadToDeck(row, deck);
				return;
			}
			const target = deck ?? _lowestFreeDeck();
			if (target === null) {
				pushToast('no free deck: all 4 decks are loaded', 'error', DECK_LOAD_ERROR_TOAST_MS);
				return;
			}
			// The master is never a victim (pin d2c156a503bb) - pickDoubleClickDeck
			// enforces this at PICK time, but an explicit target can point at a
			// deck that has since become master (a confirm dialog can sit open
			// for any length of time - r3919940009), or that was always master
			// (the "Load onto deck N" button never consults the picker at all).
			// Revalidate at the load boundary, where every path converges, not at the pick.
			if (decks[target].is_master) {
				recordDeckLoadRefusal(
					target,
					`cannot load: CH${target} is the live master - unload or reassign it first`
				);
				return;
			}
			silencePreviewForUserLoad(target); // same turn as the click, before the load is queued (pin 104cf3b626fd)
			// KEYSHIFT-03: snapshot the shift the row shows now. Replacing the
			// deck that supplies the compatible reference unloads it first, which
			// clears that reference before the load is dispatched. A surface that
			// shows no shift (Cmd-K) loads unshifted.
			const keyShift = opts.noKeyShift === true ? 0 : _compatibleLoadKeyShift(row);
			try {
				loadIntent = beginPendingLoadPlay(target, opts.play === true);
				await dispatchPerformanceCommand(
					{
						type: 'load_play_intent',
						deck: target,
						generation: loadIntent.generation,
						desired_play: loadIntent.desiredPlay
					},
					opts.pressT0Ms
				);
				// Explicit CH load (incl. confirmed double-click): replace if occupied.
				// refuseIfMaster: true on both - this is a destructive REPLACE, not
				// a standalone eject, so it must stay refused if `target` raced to
				// master between the check above and here (r3920224754). A
				// standalone unload (Deck.svelte's Unload button, Quick Draw) does
				// NOT set this: it must still be able to eject the live master with
				// no other deck to reassign to (r3920297846).
				// CMDK-16: loads and unloads this call dispatched itself, for `stillNewest`.
				let own = 0;
				// Before the replacement unload too: a load that landed while the intent above was
				// dispatched is newer than this pick, and must not be the track the unload removes
				// (Codex r4276791443).
				if (opts.stillNewest !== undefined && !opts.stillNewest(own)) {
					console.info(`[cmdk] deck ${target}: a newer load arrived before the replacement; the pick stands down`);
					return;
				}
				if (deck !== null && decks[target].stable_id !== null) {
					own += 1;
					await dispatchPerformanceCommand({ type: 'unload', deck: target, refuseIfMaster: true });
				}
				// A Cmd K pick re-checks at the last moment: a load an agent or MIDI sent while the
				// replacement unload ran is newer than this pick, and keeps the deck.
				if (opts.stillNewest !== undefined && !opts.stillNewest(own)) {
					console.info(`[cmdk] deck ${target}: a newer load arrived during the replacement; the pick stands down`);
					return;
				}
				await dispatchPerformanceCommand({
					type: 'load',
					deck: target,
					stable_id: row.stable_id,
					refuseIfMaster: true,
					...(keyShift !== 0 ? { key_shift: keyShift } : {}),
					...deckLoadEditWindow(row)
				});
				deckLoadTick += 1;
				deckLoadSeq = { ...deckLoadSeq, [target]: deckLoadTick };
				const pendingPlay = consumePendingLoadPlay(target, loadIntent.generation);
				if (pendingPlay?.desiredPlay === true) {
					// Q1: timed from the operator's ORIGINAL keydown, which is
					// what they felt, not from this dispatch downstream of the
					// load they were waiting on.
					// This dispatch only ever fires after `load` above has
					// resolved, so a stamp reaching it always spans this
					// deck's load - mark it before it is spent (r3974057968).
					if (pendingPlay.pressT0Ms !== undefined) {
						markLoadSpanningPress(pendingPlay.pressT0Ms);
					}
					await dispatchPerformanceCommand(
						{
							type: 'play',
							deck: target,
							playing: true,
							...(pendingPlay.quantize === true ? { quantize: true } : {})
						},
						pendingPlay.pressT0Ms
					);
				}
			} catch (error: unknown) {
				const message = error instanceof Error ? error.message : String(error);
				if (message.includes('must be fully stopped before replacement')) {
					_offerUnload(target);
				}
				// Dispatcher already toasted + recorded the deck alert.
			}
		} finally {
			if (loadIntent !== null) clearPendingLoadPlay(loadIntent.deck, loadIntent.generation);
			if (deck !== null && opts.reservation !== undefined) {
				_releaseDeckReservation(deck, opts.reservation);
			}
		}
	}

	/** CMDK-01..03: the Gig page mounts the Cmd-K command bar beside this
	 * panel and reaches the open playlist and the deck-load path through these
	 * (bind:this), so a command-bar load gets the same refusals and load
	 * settings as a double-click. */
	export function commandBarRows(): readonly BrowserRow[] {
		return pane.rows;
	}

	/** The broken filter for the open pane: off on Missing Tracks, as the pane itself shows it. */
	export function commandBarHideBroken(): boolean {
		return hideBrokenForActivePane;
	}

	export function commandBarTitle(): string {
		return pane.title;
	}

	/** CMDK-6848: the library playlists the bar can open, in tree order. */
	export function commandBarPlaylists(): readonly PlaylistNode[] {
		return treeNodes;
	}

	/** CMDK-6848: opens a playlist exactly as a click on its tree row does. */
	export function commandBarOpenPlaylist(node: PlaylistNode): void {
		selectPlaylist(node);
	}

	export async function commandBarLoad(row: LoadableRow, deck: DeckId): Promise<void> {
		await _loadOntoDeck(row, deck, { noKeyShift: true });
	}

	/** CMDK-04: the v2 bar's three ports, which the bar combines with its pick
	 * loader (importing that here would raise this file's fan-out). A
	 * collection-only result was never on screen to be hydrated, so the bar
	 * settles it the table's way, through its own retrying rb-meta fetch. */
	export function commandBarV2Meta(stable_id: string): Promise<RbMeta> {
		return _fetchRbMetaWithRetry(stable_id);
	}
	/** The browser's load path; the bar checks it committed (a refusal
	 * returns normally). */
	export async function commandBarV2Load(row: LoadableRow, deck: DeckId, guard?: (own: number) => boolean): Promise<void> {
		if (!guard) await _loadOntoDeck(row, deck, { noKeyShift: true });
		else await _loadOntoDeck(row, deck, { noKeyShift: true, stillNewest: guard });
	}
	/** This panel's reservations on a deck, which move before a browser load
	 * commits; the bar adds the engine's own deck state to make its mark. */
	export function commandBarV2Reservation(deck: DeckId): number {
		return deckLoadSeq[deck];
	}

	/** CMDK-03: called once the deck's stems have settled for the loaded
	 * track. Ready solos the vocal stem; anything else leaves the full mix
	 * playing, and says so. */
	export async function commandBarSoloVocals(
		deck: DeckId,
		settled: 'ready' | 'unavailable' | 'error' | 'timeout'
	): Promise<void> {
		if (settled !== 'ready') {
			const why = settled === 'unavailable' ? 'No stems for this track yet' : `Stems did not load (${settled})`;
			pushToast(`${why}; deck ${deck} plays the full mix`, 'warn');
			return;
		}
		try {
			await dispatchPerformanceCommand({ type: 'stem_solo', deck, stem: 'vocal', solo: true });
		} catch {
			// Dispatcher already toasted + recorded the deck alert.
		}
	}

	function _offerUnload(deck: DeckId): void {
		if (unloadOfferTimer !== null) clearTimeout(unloadOfferTimer);
		unloadOffer = { deck, until: performance.now() + 2000 };
		unloadOfferTimer = setTimeout(() => {
			unloadOffer = null;
			unloadOfferTimer = null;
		}, 2000);
	}

	async function _acceptUnloadOffer(): Promise<void> {
		const offer = unloadOffer;
		if (offer === null) return;
		unloadOffer = null;
		if (unloadOfferTimer !== null) {
			clearTimeout(unloadOfferTimer);
			unloadOfferTimer = null;
		}
		await runPerformanceCommandFromUi({ type: 'unload', deck: offer.deck });
	}

	function _lowestFreeDeck(): DeckId | null {
		for (const d of DECK_IDS) {
			if (decks[d].stable_id === null) return d;
		}
		return null;
	}

	let playlistTreeResizePointerId = $state<number | null>(null);

	function _resizePlaylistTree(event: PointerEvent): void {
		if (playlistTreeResizePointerId !== event.pointerId) return;
		const separator = event.currentTarget as HTMLElement;
		const browser = separator.closest<HTMLElement>('.rb-browser');
		if (browser === null) throw new Error('playlist tree resize separator is outside the browser panel');
		const requestedWidth = event.clientX - browser.getBoundingClientRect().left - 30;
		uiPrefs.playlist_tree_width = Math.round(
			Math.min(PLAYLIST_TREE_WIDTH_MAX, Math.max(PLAYLIST_TREE_WIDTH_MIN, requestedWidth))
		);
	}

	function _startPlaylistTreeResize(event: PointerEvent): void {
		playlistTreeResizePointerId = event.pointerId;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		_resizePlaylistTree(event);
	}

	function _finishPlaylistTreeResize(event: PointerEvent): void {
		if (playlistTreeResizePointerId !== event.pointerId) return;
		playlistTreeResizePointerId = null;
		setPlaylistTreeWidth(uiPrefs.playlist_tree_width);
	}

	// ---------------------------------------------- client sort + search
	// The filter/sort pipeline itself lives in the pane contract
	// (filterRows/sortRows/visibleRowsOf) - lane members extend it there.

	function sortBy(key: SortKey): void {
		panes[activePane].toggleSort(key);
	}

	// ------------------------------------------------- split column (LIBUX-9754)
	/** The pane pinned to the right table, and the one the left table showed last. */
	let splitRightPane = $state<PaneStore | null>(null);
	let splitLastLeft = $state<PaneStore | null>(null);
	/** The pane a drag between the two tables started from, so a drop on itself is left to the table. */
	let splitDragFrom: PaneStore | null = null;
	const splitView = $derived(
		uiPrefs.library_split_column ? splitPanes(panes, pane, splitRightPane, splitLastLeft) : null
	);
	const passivePane = $derived(
		splitView === null ? null : splitView.left === pane ? splitView.right : splitView.left
	);
	const passiveRows = $derived(
		passivePane === null
			? []
			: _applyPaneFilters(
					visibleRowsOf(passivePane, uiPrefs.hide_broken_links && !isMissingTracksId(passivePane.playlist_id))
				)
	);
	const passiveProvider = makeClientRowProvider(
		() => passiveRows,
		() => passivePane?.truncated ?? false,
		() => null
	);
	// Split on with no right pane yet (or it was closed): pin the neighbour tab, else open the library root in a new tab.
	$effect(() => {
		if (!uiPrefs.library_split_column) return;
		void panes.length;
		const active = pane;
		untrack(() => {
			if (splitRightPane !== null && panes.includes(splitRightPane)) return;
			const plan = planSplitRight(panes, active, canAddPaneSlot(panes.length));
			if (plan === null) return;
			if (plan.kind === 'pin') {
				splitRightPane = plan.pane;
				return;
			}
			const node = _nodeForNav({
				playlist_id: plan.playlist_id,
				playlist_name: plan.playlist_id,
				search: '',
				selected_id: null,
				scroll_top: 0
			});
			if (node === null) return;
			panes.push(createPaneStore());
			const right = panes[panes.length - 1];
			splitRightPane = right;
			void _loadPane(right, node);
		});
	});
	$effect(() => {
		const active = pane;
		if (splitView !== null && active !== splitView.right) untrack(() => (splitLastLeft = active));
	});

	/** Make the pane under a split table the active one (the header follows it). */
	function activateSplitPane(target: PaneStore): void {
		const index = panes.indexOf(target);
		if (index < 0 || index === activePane) return;
		setRelatedActive(false);
		activePane = index;
	}

	function splitDragOver(event: DragEvent, target: PaneStore): void {
		if (splitView === null || splitDragFrom === null || splitDragFrom === target) return;
		if (!event.dataTransfer?.types.includes(TRACK_STABLE_MIME)) return;
		event.preventDefault();
	}

	/** Rows dragged from one split table onto the other: append to its playlist, or refuse with the reason. */
	async function splitDrop(event: DragEvent, target: PaneStore): Promise<void> {
		const from = splitDragFrom;
		splitDragFrom = null;
		if (splitView === null || from === null || from === target) return;
		const raw = event.dataTransfer?.getData(TRACK_STABLE_MIME) ?? '';
		event.preventDefault();
		event.stopPropagation();
		const ids = raw === '' ? [] : raw.split(',');
		const refusal = splitDropRefusal(
			{
				kind: target.kind ?? '',
				playlist_id: target.playlist_id,
				title: target.title === '' ? 'This table' : target.title,
				writable: target.kind === 'playlist' && canMutatePlaylist(target)
			},
			ids.length
		);
		if (refusal !== null) {
			pushToast(`Drop refused: ${refusal}`, 'error');
			return;
		}
		const playlistId = target.playlist_id as string;
		try {
			await appendTracksToPlaylist(playlistId, ids);
			invalidatePlaylistFirstPage(playlistId);
			const node = _currentNode(target);
			if (node !== null) await _loadPane(target, node);
			pushToast(`Added ${ids.length} track(s) to ${target.title}`, 'info');
		} catch (exc) {
			pushToast(`add to playlist failed: ${exc instanceof Error ? exc.message : String(exc)}`, 'error');
		}
	}

	// event is absent for the column-view lane's plain click (ColumnBrowser
	// has no multi-select concept) - treated as a non-extending single
	// select, same as a modifier-less TrackTable click.
	function selectRow(
		row: Pick<BrowserRow, 'stable_id'> & { order?: number },
		event?: MouseEvent | KeyboardEvent
	): void {
		_noteLibraryInteraction();
		const p = panes[activePane];
		if (p.selected_id !== row.stable_id) {
			browserKeys.resetEnter();
			_pushNav();
		}
		const extend = event !== undefined && (event.metaKey || event.ctrlKey);
		const range = event !== undefined && event.shiftKey;
		const orderedIds = range ? tableRows.map((r) => r.stable_id) : [];
		// A whole-collection search shows its own rows, not the playlist's, so a
		// Ctrl-select must name tracks from those rows: every consumer of
		// `selected_ids` (inspector, bulk edit, context menu) then agrees.
		const orderedRows = range || wholeCollectionActive
			? tableRows.map((r) => ({ stable_id: r.stable_id, order: r.order }))
			: undefined;
		p.select(row.stable_id, extend, range, orderedIds, row.order, orderedRows);
		// Warm /anlz so a subsequent deck load shares the in-flight fetch.
		// Selecting an unmapped row is the only place OUR ffmpeg decode ever
		// runs (issue #735); the strip-adoption effect below picks up the
		// result (including a later ambient retry) once it lands in the cache.
		// Library mode starts no decode work from browsing (LIBWS-03): the ANLZ
		// warm runs our ffmpeg decoder for an unmapped track.
		if (library === null) ensureAnlzPrefetch(row.stable_id);
		// Warm audio ArrayBuffer in background (never awaited - see
		// audio-prefetch-cache.svelte.ts). Saves ~1s fetchAudio on warm load.
		// Library mode has no deck to load onto, so the warm would only hold
		// RAM the mode promises to leave free (LIBWS-03).
		if (library === null) ensureAudioPrefetch(row.stable_id);
	}

	function _moveMidiSelection(delta: number): void {
		const row = nextMidiSelection(visibleRows, panes[activePane].selected_id, delta);
		if (row === null) return;
		browserKeys.tracksMoved();
		selectRow(row);
		browseScrollRevision += 1;
		browseScroll = { order: row.order, direction: delta > 0 ? 1 : -1, revision: browseScrollRevision };
	}

	function _loadMidiSelection(deck: DeckId): void {
		const row = midiLoadRow(visibleRows, panes[activePane].selected_id);
		if (row === undefined) return;
		if (row === null) {
			pushToast(`Deck ${deck}: select a track before pressing LOAD`, 'error');
			return;
		}
		loadRow(row, deck);
	}

	function _loadSelectedToDeck(deck: 1 | 2): boolean {
		const row = midiLoadRow(visibleRows, panes[activePane].selected_id);
		if (row === undefined || row === null) return false;
		loadRow(row, deck);
		return true;
	}

	function _instantDouble(from: 1 | 2, to: 1 | 2): void {
		if (library !== null) return;
		const cmd = instantDoubleCommand(from, to, decks[from].stable_id);
		if (cmd === null) {
			pushToast(`deck ${from} is empty`, 'info');
			return;
		}
		void runPerformanceCommandFromUi(cmd);
	}

	async function _locateRecentDeckTrack(): Promise<boolean> {
		const decision = locateDecision({
			recentDeck: getRecentDeck(),
			deckStableIds: {
				1: decks[1].stable_id,
				2: decks[2].stable_id,
				3: decks[3].stable_id,
				4: decks[4].stable_id
			},
			paneHas: (sid) => renderedRows.some((r) => r.stable_id === sid),
			paneIsAllTracks: panes[activePane].playlist_id === 'all'
		});
		if (decision.kind === 'none-loaded') {
			pushToast('no deck is loaded', 'info');
			return false;
		}
		if (decision.kind === 'reveal') return _revealTrack(decision.stableId);
		if (decision.kind === 'all-tracks') {
			try {
				await _selectPlaylistForOrder('all', decision.stableId);
			} catch (e) {
				pushToast(String(e), 'error');
				return false;
			}
			await tick();
			if (renderedRows.some((r) => r.stable_id === decision.stableId)) return true;
			pushToast('not in this pane', 'info');
			return false;
		}
		const title = decks[decision.deck].title ?? decision.stableId;
		pushToast(`${title} is not in this pane`, 'info');
		return false;
	}

	/**
	 * Trailing-edge debounce for the LOCAL filter, one per pane (PERF-R5 Q9).
	 *
	 * `pane.search` feeds the visibleRows $derived, so writing it per keystroke
	 * ran filterRows + sortRows over the whole pane array once per character.
	 * The keystroke itself still lands instantly - SearchBox echoes its own
	 * draft - only the recompute waits for the burst to settle.
	 */
	const _filterDebounces: Record<number, FilterDebounce> = {};

	function _filterDebounceFor(paneIndex: number): FilterDebounce {
		const existing = _filterDebounces[paneIndex];
		if (existing !== undefined) return existing;
		const created = createFilterDebounce((settle) => void _applyFilter(paneIndex, settle));
		_filterDebounces[paneIndex] = created;
		return created;
	}

	async function _finalizeSelectorFocusRestore(
		snapshot: SelectorRefreshSnapshot | null
	): Promise<void> {
		if (snapshot === null) return;
		await tick();
		const id = await restoreSelectorFocusAfterRefresh(snapshot);
		if (id !== null && id.startsWith('library.track.')) {
			trackTable?.revealAndFocusSelectorTrack(id.slice('library.track.'.length));
		}
	}

	async function _applyFilter(paneIndex: number, settle: FilterSettle): Promise<void> {
		const p = panes[paneIndex];
		const selectorSnap =
			paneIndex === activePane ? captureSelectorRefreshSnapshot() : null;
		p.setSearch(settle.query);
		// A burst that settles after a pane switch still applies its query, but never
		// paints where the user is looking: its keystrokes are DROPPED (S7), not latencies.
		if (paneIndex !== activePane) {
			recordFilterDropped(settle.keystrokes);
			return;
		}
		// Wait for the flush so the number below is the pass the user actually
		// waited on, rather than a second pass run purely to measure the first.
		await tick();
		recordFilterTimingOnPaint(
			{
				settle,
				computeMs: _lastVisibleComputeMs,
				rowsIn: wholeCollectionActive ? p.search_results.length : p.rows.length,
				rowsOut: renderedRows.length
			},
			(cb) => requestAnimationFrame(() => cb(performance.now()))
		);
		void _finalizeSelectorFocusRestore(selectorSnap);
	}

	function setSearch(next: string): void {
		const paneIndex = activePane;
		_filterDebounceFor(paneIndex).push(next);
		_noteLibraryInteraction();
		if (searchMode === 'find') return;
		if (!panes[paneIndex].whole_collection) return;
		// Genre chip filters stay client-side (filterRows), never FTS.
		if (/^genre:/i.test(next.trim())) return;
		// The FTS debounce is longer than the local one, so `pane.search` has
		// always settled by the time this fires and its staleness guard still
		// compares against the query the user actually typed.
		clearTimeout(_searchDebounce[paneIndex]);
		_searchDebounce[paneIndex] = setTimeout(
			() => void _searchWholeCollection(panes[paneIndex], next),
			SEARCH_DEBOUNCE_MS
		);
	}

	/** Programmatic search write (genre chip, clear, restore). Immediate, and
	 * cancels any pending keystroke settle so a superseded burst cannot land
	 * on top of what was just clicked. */
	function _setSearchNow(next: string, request?: BrowserSearchRequest): void {
		const selectorSnap = captureSelectorRefreshSnapshot();
		_filterDebounceFor(activePane).cancel();
		panes[activePane].setSearch(next);
		if (request === undefined) {
			void tick().then(() => _finalizeSelectorFocusRestore(selectorSnap));
			return;
		}
		// A whole-collection command answers from server FTS, so its result is
		// only knowable once that lands; everything else is already rendered.
		// Genre chip filters stay client-side (filterRows), never FTS.
		const active = panes[activePane];
		if (active.whole_collection && !/^genre:/i.test(next.trim())) {
			void _searchWholeCollection(active, next, request);
		} else {
			_reportBrowserSearchResult(request);
			void tick().then(() => _finalizeSelectorFocusRestore(selectorSnap));
		}
	}

	function _reportBrowserSearchResult(request: BrowserSearchRequest): void {
		// A newer command superseded this one while its FTS was in flight. These
		// rows are not its answer, and reporting them throws on the stale guard
		// inside an unawaited promise.
		if (!isCurrentBrowserSearch(request)) return;
		const result = _computeVisibleSearchResult();
		reportBrowserSearchResult(request, {
			fallback: result.ignoredFilters.length > 0,
			ignoredFilters: result.ignoredFilters,
			rowCount: result.rows.length
		});
	}

	function _captureSearchReturn(): void {
		if (searchReturnSnap !== null) return;
		if (panes[activePane].search.trim() !== '') return;
		searchReturnSnap = _navSnap();
	}

	function openSearchMode(mode: SearchMode): void {
		_captureSearchReturn();
		searchMode = mode;
		const p = panes[activePane];
		if (mode === 'collection') {
			p.setWholeCollection(true);
			if (p.search.trim() !== '') void _searchWholeCollection(p, p.search);
		} else {
			p.setWholeCollection(false);
		}
		searchFocused = true;
		searchFocusToken += 1;
	}

	function clearFiltersFromEmptyState(): void {
		setRemixesFilter(false);
		setVocalsFilter(false);
		setAvailableOfflineFilter(false);
		setNextOnlyFilter(false);
		void setLibraryKeyFilter([]);
		setHideBrokenLinks(false);
		_setSearchNow('');
	}

	async function clearSearchAndReturn(): Promise<void> {
		const snap = searchReturnSnap;
		searchReturnSnap = null;
		searchMode = 'filter';
		searchFocused = false;
		const p = panes[activePane];
		p.setWholeCollection(false);
		// Drop a burst still waiting to settle - it would otherwise repaint the
		// query the user just cleared, 80 ms after the pane returned.
		_filterDebounceFor(activePane).cancel();
		p.setSearch('');
		genreFilterUntil = 0;
		if (snap === null) return;
		_navRestoring = true;
		try {
			if (snap.playlist_id !== p.playlist_id) {
				const node = _nodeForNav(snap);
				if (node !== null) await _loadPane(p, node);
			}
			p.setSearch(snap.search);
			if (snap.selected_id !== null) p.select(snap.selected_id, false);
			else clearSelection(p);
			p.rememberScroll(snap.scroll_top);
			navEpoch += 1;
		} finally {
			_navRestoring = false;
		}
	}

	/** Genre chip → search box (`genre:` / `genre:~` / clear / undo).
	 * A chip click is one discrete gesture, not a burst, so it writes through
	 * _setSearchNow rather than paying the keystroke debounce. */
	function genreFilter(mode: 'strict' | 'loose' | 'clear' | 'undo', tag?: string): void {
		const p = panes[activePane];
		if (mode === 'clear') {
			_setSearchNow('');
			genreFilterUntil = 0;
			return;
		}
		if (mode === 'undo') {
			_setSearchNow(genreFilterPrior);
			genreFilterUntil = 0;
			return;
		}
		const clean = (tag ?? '').trim();
		if (clean === '') return;
		const next = mode === 'loose' ? `genre:~${clean}` : `genre:${clean}`;
		const cur = p.search.trim();
		// Same tag again clears (way back without needing triple / 20s window).
		if (cur.toLowerCase() === next.toLowerCase()) {
			_setSearchNow('');
			genreFilterUntil = 0;
			return;
		}
		genreFilterPrior = cur;
		_setSearchNow(next);
		genreFilterUntil = Date.now() + GENRE_WINDOW_MS;
	}

	async function openEditModal(kind: 'bulk-edit' | 'find-replace' | 'mytag'): Promise<void> {
		if (kind !== 'mytag' && pane.selected_ids.length === 0) {
			pushToast('select at least one track first', 'error');
			return;
		}
		try {
			const etags: Record<string, string> = {};
			for (const stableId of pane.selected_ids) {
				const row = pane.rows.find((candidate) => candidate.stable_id === stableId);
				etags[stableId] = row?.etag ? row.etag : (await getTrack(stableId)).etag;
			}
			modalEtags = etags;
			openModal = kind;
		} catch (exc) {
			pushToast(`could not load selected track versions: ${String(exc)}`, 'error');
		}
	}

	function onEditApplied(): void {
		openModal = null;
		const node = pane.playlist_id === 'all'
			? { playlist_id: 'all', name: 'All Tracks', track_count: 0, broken_count: 0, kind: 'all_tracks' as const, children: [] }
			: isMissingTracksId(pane.playlist_id)
				? missingTracksNode(allTracksBrokenCount ?? 0)
				: isAutolistId(pane.playlist_id)
					? autolistNode(autolistTitle, 0)
					: treeNodes.find((candidate) => candidate.playlist_id === pane.playlist_id);
		if (node !== undefined) void _loadPane(pane, node);
	}

	const _searchDebounce: Record<number, ReturnType<typeof setTimeout>> = {};
	const SEARCH_DEBOUNCE_MS = 250;

	function setWholeCollection(next: boolean): void {
		const active = panes[activePane];
		active.setWholeCollection(next);
		searchMode = next ? 'collection' : searchMode === 'find' ? 'find' : 'filter';
		if (next) void _searchWholeCollection(active, active.search);
	}

	async function _searchWholeCollection(
		active: PaneStore,
		query: string,
		request?: BrowserSearchRequest
	): Promise<void> {
		const trimmed = query.trim();
		const selectorSnap =
			active === pane ? captureSelectorRefreshSnapshot() : null;
		if (trimmed === '') {
			active.search_results = [];
			active.search_total = 0;
			active.searching = false;
			active.search_error = null;
			if (request !== undefined) _reportBrowserSearchResult(request);
			if (active === pane) await _finalizeSelectorFocusRestore(selectorSnap);
			return;
		}
		active.searching = true;
		active.search_error = null;
		const startedAt = performance.now();
		try {
			const results = await searchCollection({ q: trimmed, limit: MAX_SEARCH_ROWS });
			if (!active.whole_collection || active.search.trim() !== trimmed) return;
			active.search_results = results.items.map((hit, index) => _rowFromSearchHit(hit, index + 1));
			active.search_total = results.total;
			active.search_result_query = trimmed;
			// One ring row per query that actually published results; a
			// superseded query returned above and is not a completed search.
			recordCollectionSearchTiming({
				queryMs: performance.now() - startedAt,
				hits: active.search_results.length,
				total: results.total
			});
		} catch (exc) {
			if (active.whole_collection && active.search.trim() === trimmed) {
				active.search_results = [];
				active.search_total = 0;
				active.search_error = String(exc);
				pushToast(`search failed: ${String(exc)}`, 'error');
			}
		} finally {
			if (active.search.trim() === trimmed) {
				active.searching = false;
				if (request !== undefined && active === pane) _reportBrowserSearchResult(request);
				if (active === pane) await _finalizeSelectorFocusRestore(selectorSnap);
			}
		}
	}

	// ------------------------------------- add / remove / reorder (write path)
	// editable: a fully loaded real playlist is selected. Mutating a
	// truncated pane would replace the server membership with only its first
	// MAX_ROWS entries, silently dropping the rest.
	// reorderable narrows further to the pane's natural membership order -
	// drag-and-drop moves row.order positions, which only lines up with the
	// visible row order when there is no client sort/search in effect.
	const editablePane = $derived(source === 'collection' && canMutatePlaylist(pane));
	// LIBUX-8679: the editable playlist pane is the set the header readout,
	// row dimming and "Skip in set" act on; refetch when its membership changes.
	$effect(() => setTargetState.attach(editablePane ? pane.playlist_id : null));
	$effect(() => {
		void pane.rows.map((r) => r.stable_id).join(',');
		untrack(() => void setTargetState.refresh());
	});
	const playlistSummaryId = $derived(
		pane.kind === 'playlist' && pane.playlist_id && pane.playlist_id !== 'all' ? pane.playlist_id : null
	);
	$effect(() => playlistSummaryState.attach(playlistSummaryId));
	$effect(() => {
		void pane.etag;
		untrack(() => void playlistSummaryState.refresh());
	});
	// PAIR-10: a Spotify pane, an autolist, or a taglist is read-only, so its rows
	// never offer the pair command. Taglists and autolists both report as collection.
	const readOnlyPane = $derived(
		source === 'spotify' ||
			isAutolistId(pane.playlist_id) ||
			(pane.playlist_id ?? '').startsWith('taglist:')
	);
	const reorderablePane = $derived(
		editablePane && pane.sort_key === null && pane.search.trim() === ''
	);
	// W33 (LIBM-182): an editable playlist that is sorted or searched says why
	// drag-reorder is off, and offers one click back to membership order.
	const reorderBlocked = $derived(reorderBlockedReason(editablePane, pane.sort_key, pane.search));

	const playlistShuffleDeps = $derived.by((): PlaylistShuffleDeps | null => {
		const id = pane.playlist_id;
		if (id === null || id === 'all' || isMissingTracksId(id) || isAutolistId(id)) return null;
		if (source !== 'collection' || pane.whole_collection) return null;
		const blocked =
			reorderBlocked ??
			(readOnlyPane ? 'read-only playlist' : null) ??
			(pane.truncated ? 'playlist is truncated - membership editing is disabled' : null) ??
			(pane.etag === '' ? 'playlist still loading' : null);
		return {
			rows: pane.rows.map((row) => ({
				item_id: row.item_id ?? '',
				stable_id: row.stable_id
			})),
			playlistId: id,
			etag: pane.etag,
			allowed: reorderablePane && blocked === null,
			blockedReason: blocked,
			move: reorderItemIdsViaMove,
			fetchCounts: fetchOpenDjPlayCounts,
			seed: () => Date.now(),
			reload: async () => {
				const node = _currentNode(pane);
				if (node !== null) await _loadPane(pane, node);
			},
			pushToast: (message, kind) => pushToast(message, kind)
		};
	});

	// LIBUX-8678: the shown order with every section open, so a collapsed
	// section's tracks keep their place when the order is saved.
	const shownOrder = $derived(
		tableView.headers.length > 0 ? arrangeSections(renderedRows ?? [], openSections, new Set()).rows : (renderedRows ?? [])
	);
	const canSaveOrder = $derived(
		editablePane && pane.kind === 'playlist' && pane.sort_key !== null && pane.search.trim() === '' &&
			orderDiffers(shownOrder, pane.rows)
	);
	let savingOrder = $state(false);

	async function saveShownOrder(): Promise<void> {
		const p = pane;
		if (p.playlist_id === null) return;
		savingOrder = true;
		try {
			await savePlaylistOrder(p.playlist_id, p.etag, saveOrderItemIds(shownOrder, p.rows));
			restorePlaylistOrder();
			const node = _currentNode(p);
			if (node !== null) await _loadPane(p, node);
		} catch (exc) {
			pushToast(`save this order failed: ${String(exc)}`, 'error');
		} finally {
			savingOrder = false;
		}
	}

	function restorePlaylistOrder(): void {
		const p = panes[activePane];
		p.clearSort();
		if (p.search.trim() !== '') {
			_filterDebounceFor(activePane).cancel();
			p.setSearch('');
		}
	}

	async function _mutateActivePane(computeNext: (items: string[]) => string[]): Promise<void> {
		const p = pane;
		const id = p.playlist_id;
		if (id === null || id === 'all' || isMissingTracksId(id) || isAutolistId(id)) return;
		if (source !== 'collection' || p.whole_collection) {
			pushToast('membership editing is disabled outside the complete playlist view', 'error');
			return;
		}
		if (p.truncated) {
			pushToast('playlist is truncated - membership editing is disabled to preserve unrendered tracks', 'error');
			return;
		}
		if (p.etag === '') {
			pushToast('playlist still loading - try again in a moment', 'error');
			return;
		}
		const nextItems = computeNext(p.rows.map((r) => r.stable_id));
		try {
			await replacePlaylistTracks(id, p.etag, nextItems);
		} catch (exc) {
			if (exc instanceof PlaylistConflictError) {
				pushToast('playlist changed elsewhere - reloaded with the latest version', 'error');
			} else {
				pushToast(`playlist update failed: ${String(exc)}`, 'error');
				return;
			}
		}
		// Reload from the server rather than trust the optimistic local
		// splice: keeps hydrated fields (title/artist/etag/etc) and the
		// fresh membership etag authoritative in one place.
		const node = _currentNode(p);
		if (node !== null) await _loadPane(p, node);
	}

	function addTrack(stableId: string): void {
		void _mutateActivePane((items) => [...items, stableId]);
	}

	/** LIBUX-8676: a track add/remove confirmation, with Undo, grouped so a
	 * burst of edits is one toast rather than a stack. */
	function _trackCrudToast(message: string): void {
		pushToast(message, 'info', TOAST_DEFAULT_MS, undefined, {}, TRACK_CRUD_TOAST_GROUP, {
			label: 'Undo',
			handler: undoPlaylistFromChrome
		});
	}

	/** LIBUX-8676: in-place removals, newest last, so their undo can restore
	 * the same rows in place. Bounded: only the newest can match an undo. */
	const REMOVAL_MEMORY = 20;
	let recentRemovals: RowRemoval<BrowserRow>[] = [];
	/** Rows mid green-expand after an undo restored them, keyed by trackRowKey. */
	let restoringRowKeys = $state<ReadonlySet<string>>(new Set());

	function _rememberRemoval(removal: RowRemoval<BrowserRow>): void {
		recentRemovals = [...recentRemovals, removal].slice(-REMOVAL_MEMORY);
	}

	/**
	 * LIBUX-8676 (the maintainer, Wed 4 Nov 2026: "Undo for that should be almost
	 * instant and have the reverse animation with green"): when the undo about
	 * to run reverses this pane's last removal, put those rows back NOW, green,
	 * selected. The undo write then commits (fresh etag) or reverts it.
	 */
	function _restoreUndoneRemoval(entry: PlaylistHistoryEntry): PendingHistoryRestore | null {
		const p = panes[activePane];
		const removal = restorableRemoval(recentRemovals, entry, p);
		if (removal === null) return null;
		recentRemovals = recentRemovals.slice(0, -1);
		const pending = restoreRowsInPlace({
			pane: p,
			removal,
			markRestoring: (keys) => (restoringRowKeys = keys),
			rowKey: trackRowKey
		});
		return {
			commit: pending.commit,
			revert: () => {
				pending.revert();
				// The pane may now disagree with the server: read it fresh.
				const node = _currentNode(p);
				if (node !== null) void _loadPane(p, node);
			}
		};
	}

	function removeRow(row: BrowserRow): void {
		void _removeMemberships([row]);
	}

	/** Rows mid red-collapse (LIBUX-8626), keyed by trackRowKey. */
	let removingRowKeys = $state<ReadonlySet<string>>(new Set());

	// LIBUX-8626: remove in place, never `_loadPane` - a reload reset the rows,
	// selection and scroll, so the list flashed and the user lost their place.
	async function _removeMemberships(rows: BrowserRow[]): Promise<void> {
		const p = pane;
		const id = p.playlist_id;
		if (rows.length === 0 || id === null || id === 'all' || isMissingTracksId(id) || isAutolistId(id)) return;
		if (source !== 'collection' || p.whole_collection) {
			pushToast('membership editing is disabled outside the complete playlist view', 'error');
			return;
		}
		try {
			const outcome = await removeRowsInPlace({
				pane: p,
				rows,
				visible: renderedRows,
				remove: removePlaylistItems,
				markRemoving: (keys) => (removingRowKeys = keys),
				rowKey: trackRowKey
			});
			if (outcome === 'superseded') return;
			_rememberRemoval(outcome);
		} catch (exc) {
			pushToast(`playlist update failed: ${String(exc)}`, 'error');
			return;
		}
		// FLOW-06: every other membership mutation in this file confirms with a toast.
		// LIBUX-8676: it names the playlist and offers Undo; one toast per batch.
		_trackCrudToast(
			removedTracksToastMessage(
				rows.map((row) => row.title ?? row.stable_id),
				_currentNode(p)?.name ?? null
			)
		);
	}

	/** LIBUX-8626: select a track in the active pane and scroll it into view. */
	function _revealTrack(stableId: string): boolean {
		const row = renderedRows.find((r) => r.stable_id === stableId);
		if (row === undefined) return false;
		selectRow(row);
		browseScrollRevision += 1;
		browseScroll = { order: row.order, direction: 1, revision: browseScrollRevision };
		return true;
	}

	// FLOW-07: relocate rewrites the track's own path, not a playlist
	// membership, so a plain pane reload (same call every membership
	// mutation above already makes) is enough to pick up the fresh
	// file_exists / mostly_broken state - no separate refetch needed.
	// OFFLOAD: rows show the new offload state as soon as an operation ends.
	// The library-change path: invalidates the held index and refreshes rows without
	// resetting selection or scroll (Sentry and Codex on #8601).
	$effect(() => offloadOps.onFinished(_requestLibraryRefresh));

	async function _reloadActivePane(): Promise<void> {
		const p = pane;
		const node = _currentNode(p);
		if (node !== null) await _loadPane(p, node);
	}

	// Cmd/Ctrl+A, C, X, V on the track list (pins ce142ae7e22f, 0b1e12cc01d0):
	// the key handler and the atomic-transfer paste live in
	// ./browser/library-edit-keys; this supplies the pane state it reads.
	const onLibraryEditKey = createLibraryEditKeys({
		pane: () => pane,
		panes: () => panes,
		renderedRows: () => renderedRows,
		source: () => source,
		// TrackTable's ROW_HEIGHT_COSY / ROW_HEIGHT_COMPACT.
		rowHeight: () => (uiPrefs.library_density === 'cosy' ? 30 : 22),
		currentNode: _currentNode,
		loadPane: _loadPane,
		refreshPlaylists: _refreshPlaylists,
		bumpNavEpoch: () => {
			navEpoch += 1;
		},
		pushToast: (message, kind) => pushToast(message, kind)
	});

	let addToPlaylistIds = $state<string[] | null>(null);
	let addToPlaylistFocusStableId = $state<string | null>(null);

	function resolveAddToPlaylistFocusStableId(ids: string[]): string {
		const active = document.activeElement;
		if (active instanceof HTMLElement) {
			const row = active.closest('[data-testid="track-row"]');
			if (row instanceof HTMLElement) {
				const stableId = row.getAttribute('data-stable-id');
				if (stableId !== null && ids.includes(stableId)) return stableId;
			}
		}
		return ids[0];
	}

	function openAddToPlaylistPicker(ids: string[]): void {
		if (ids.length === 0) return;
		addToPlaylistFocusStableId = resolveAddToPlaylistFocusStableId(ids);
		addToPlaylistIds = ids;
	}

	function closeAddToPlaylistPicker(): void {
		const stableId = addToPlaylistFocusStableId;
		addToPlaylistIds = null;
		addToPlaylistFocusStableId = null;
		if (stableId === null) return;
		const row = document.querySelector(
			`[data-testid="track-row"][data-stable-id="${CSS.escape(stableId)}"]`
		);
		if (row instanceof HTMLElement && row.isConnected) {
			row.focus();
		}
	}

	async function addTracksToPlaylist(node: PlaylistNode): Promise<void> {
		const ids = addToPlaylistIds;
		if (ids === null || ids.length === 0) return;
		addToPlaylistIds = null;
		addToPlaylistFocusStableId = null;
		try {
			await appendTracksToPlaylist(node.playlist_id, ids);
			invalidatePlaylistFirstPage(node.playlist_id);
			await _refreshPlaylists();
			_trackCrudToast(addToPlaylistToastMessage(ids.length, node.name));
		} catch (exc) {
			pushToast(`add to playlist failed: ${String(exc)}`, 'error');
		}
	}

	// ------------------------------------------------- Tag List (issue #10028)

	function openTagListUi(): void {
		void runPerformanceCommandFromUi({ type: 'browser_select_playlist', playlist_id: tagList.TAG_LIST_ID });
	}

	/** Remove, Save as playlist and Clear share one shape: run the route, then re-read the open list. */
	async function tagListActionUi(label: string, action: () => Promise<string | null>): Promise<void> {
		try {
			const message = await action();
			if (message !== null) pushToast(message, 'info');
		} catch (exc) {
			pushToast(`Tag List ${label} failed: ${exc instanceof Error ? exc.message : String(exc)}`, 'error');
		}
		const open = panes.find((p) => tagList.isTagListId(p.playlist_id));
		if (open !== undefined) await _loadPane(open, tagList.tagListNode());
		else await tagList.refreshTagListCount();
	}

	function removeTagListSelectionUi(stableIds: string[]): Promise<void> {
		return tagListActionUi('remove', async () => {
			await tagList.removeTagListTracks(stableIds);
			return null;
		});
	}

	async function saveTagListUi(): Promise<void> {
		const name = await askPlaylistName('Save Tag List as playlist', 'Tag List');
		if (name === null) return;
		return tagListActionUi('save', async () => {
			const saved = await tagList.saveTagListAsPlaylist(name);
			await _refreshPlaylists();
			return `Saved Tag List as playlist "${saved.name}" (${saved.track_count} tracks)`;
		});
	}

	function clearTagListUi(count: number): Promise<void> {
		if (!window.confirm(`Clear the Tag List (${count} tracks)? Playlists saved from it stay.`)) return Promise.resolve();
		return tagListActionUi('clear', async () => {
			const { removed } = await tagList.clearTagList();
			return `Tag List cleared (${removed} tracks)`;
		});
	}

	async function removeFromLibraryUi(stableIds: string[]): Promise<void> {
		const ids = confirmRemoveFromLibrary(stableIds, (message) => window.confirm(message));
		if (ids.length === 0) return;
		let okCount = 0;
		for (const stableId of ids) {
			try {
				await removeFromLibrary(stableId);
				okCount += 1;
			} catch (exc) {
				pushToast(`remove from library failed: ${String(exc)}`, 'error');
				return;
			}
		}
		pushToast(removeFromLibraryToastMessage(okCount), 'info');
	}

	/** LIBM-78b (issue #12316): one guarded server batch for the Missing Tracks selection. */
	async function removeSelectedMissingUi(stableIds: string[]): Promise<void> {
		const ids = confirmRemoveFromLibrary(stableIds, (message) => window.confirm(message));
		if (ids.length === 0) return;
		try {
			const result = await removeMissingTracks(ids);
			pushToast(removeFromLibraryToastMessage(result.removed.length), 'info');
		} catch (exc) {
			pushToast(`remove missing tracks failed: ${exc instanceof Error ? exc.message : String(exc)}`, 'error');
		}
	}

	// ------------------------------------------------- sections and moves
	let renamingSectionId = $state<string | null>(null);

	$effect(watchSections);

	$effect(() => {
		// The etag turns over when the list changes, which can move a divider.
		void pane.etag;
		const id = pane.kind === 'playlist' ? pane.playlist_id : null;
		if (id === null) return;
		loadSections(id).catch((exc: unknown) => {
			pushToast(`sections failed to load: ${sectionWriteMessage(exc)}`, 'error');
		});
	});

	function _editablePlaylistId(): string | null {
		const p = pane;
		const id = p.playlist_id;
		if (id === null || id === 'all' || isMissingTracksId(id) || isAutolistId(id)) return null;
		if (source !== 'collection' || p.whole_collection) {
			pushToast('membership editing is disabled outside the complete playlist view', 'error');
			return null;
		}
		if (p.truncated) {
			pushToast('playlist is truncated - membership editing is disabled to preserve unrendered tracks', 'error');
			return null;
		}
		return id;
	}

	const sectionsUi = sectionActions({
		editableListId: _editablePlaylistId,
		rows: () => pane.rows,
		sections: () => openSections,
		selectedOrders: () => pane.selected_orders,
		setRenaming: (id) => (renamingSectionId = id),
		// REORDER-ROW-02: a drop shows at once and is read back quietly. The old
		// reload ran _loadPane, whose beginLoad empties p.rows: the whole list
		// blanked and repainted on every drop.
		applyMoveLocally: (move) => {
			const id = pane.playlist_id;
			if (id === null) return null;
			return applyOptimisticEntriesMove(pane, openSections, (next) => showSectionsLocally(id, next), move);
		},
		refreshListQuietly: async () => {
			const p = pane;
			const id = p.playlist_id;
			if (id === null) return;
			invalidatePlaylistFirstPage(id);
			const fresh = p.kind === 'smartlist' ? await _fetchSmartlistRows(id) : await _fetchPlaylistRows(id);
			if (p.playlist_id !== id) return;
			p.rows = fresh.rows;
			p.truncated = fresh.truncated;
			p.etag = fresh.etag;
			p.match_total = fresh.match_total;
			pruneSelection(p, fresh.rows);
		},
		toast: pushToast
	});
</script>

<section
	class="rb-browser"
	data-library-root
	data-testid="browser-panel"
	class:single-column={uiPrefs.library_single_column}
	style:grid-template-columns={browserGridColumns(
		uiPrefs.library_single_column,
		uiPrefs.playlist_tree_width
	)}
>
	<PerformanceRecorderRail {source} onspotify={selectSpotifySource} oncollection={selectCollectionSource} {historyOpen} onhistory={selectHistorySource} tagListCount={tagList.tagListCount.value} tagListOpen={tagList.isTagListId(pane.playlist_id)} ontaglist={openTagListUi} {explorerOpen} onexplorer={selectExplorerSource} {soundcloudOpen} onsoundcloud={selectSoundcloudSource} recordable={library === null} />
	<div
		class="tree-panel"
		data-testid="playlist-tree"
		use:selectorNode={{ id: libraryPaneSelectorId('tree'), kind: 'leaf', enabled: true }}
	>
		{#if historyOpen && HistorySourcePanel === null}
			<p class="spotify-panel-status" role="status">
				{historyPanelError === null ? 'Loading History...' : `History panel failed to load: ${historyPanelError}`}
			</p>
		{:else if historyOpen && HistorySourcePanel !== null}
			<HistorySourcePanel
				oncollection={selectCollectionSource}
				onsaved={(id) => void openSavedHistoryPlaylist(id)}
				onopennight={(date) => selectPlaylist(historyNightNode(date))}
				onopensession={(address) => selectPlaylist(historySessionNode(address))}
				selectedSessionId={historySessionAddress(pane.playlist_id) === null ? null : pane.playlist_id}
				selectedSessionError={pane.error}
				onretrysession={() => { const address = historySessionAddress(pane.playlist_id); if (address !== null) selectPlaylist(historySessionNode(address)); }}
				toast={pushToast}
			/>
		{:else if soundcloudOpen && SoundcloudSourcePanel === null}
			<p class="spotify-panel-status" role="status">
				{soundcloudPanelError === null ? 'Loading SoundCloud...' : `SoundCloud panel failed to load: ${soundcloudPanelError}`}
			</p>
		{:else if soundcloudOpen && SoundcloudSourcePanel !== null}
			<SoundcloudSourcePanel oncollection={selectCollectionSource} />
		{:else if explorerOpen && ExplorerSourcePanel === null}
			<p class="spotify-panel-status" role="status">
				{explorerPanelError === null ? 'Loading Explorer...' : `Explorer panel failed to load: ${explorerPanelError}`}
			</p>
		{:else if explorerOpen && ExplorerSourcePanel !== null}
			<ExplorerSourcePanel
				activePath={explorerFolder(pane.playlist_id)?.path ?? null}
				oncollection={selectCollectionSource}
				onopenfolder={openExplorerFolderUi}
			/>
		{:else if source === 'spotify' && SpotifySourcePanel === null}
			<p class="spotify-panel-status" role="status">
				{spotifyPanelError === null ? 'Loading Spotify...' : `Spotify panel failed to load: ${spotifyPanelError}`}
			</p>
		{:else if source === 'spotify' && SpotifySourcePanel !== null}
			<SpotifySourcePanel
				playlists={spotifyPlaylists}
				playlistsLoading={playlistsLoading}
				playlistsError={playlistsError}
				selectedId={spotifySelectedId}
				pendingTracks={spotifyPendingTracks}
				loading={spotifyPendingLoading}
				error={spotifyPendingError}
				oncollection={selectCollectionSource}
				onselect={selectSpotifyPlaylist}
				onimported={() => void _refreshPlaylists()}
			/>
		{:else}
			<LibraryNav
				nodes={treeNodes}
				playlistsLoading={playlistsLoading}
				playlistsError={playlistsError}
				hiddenBrokenPlaylistCount={hiddenBrokenPlaylistCount}
				allTracksCount={allTracksNonBrokenCount}
				allTracksBrokenCount={allTracksBrokenCount}
				allTracksError={allTracksReconcileError}
				allTracksAvailability={libraryAvailability}
				selectedId={pane.playlist_id}
				trackSelectedId={pane.selected_id}
				{deckLoadedPlaylistIds}
				multiPanePlaylistIds={multiPanePlaylistIds_}
				onselect={selectPlaylist}
				onselectsmartlist={selectSmartlist}
				onautolistchange={(sel, title) => loadAutolistUi(sel, title)}
				onselecttrack={selectRow}
				onloadtrack={loadRow}
				oncreateplaylist={() => createPlaylistUi()}
				onrenameplaylist={(n, name) => void renamePlaylistUi(n, name)}
				onforbidduplicates={(n) => void toggleForbidDuplicates(n)}
				ondeleteplaylist={(n) => void deletePlaylistUi(n)}
				onduplicateplaylist={(n) => void duplicatePlaylistUi(n)}
				ondroptracks={(id, ids) => void dropTracksOnPlaylist(id, ids)}
				onfolderdrop={(e) => void folderDropOnPlaylistTree(e)}
				onmoveplaylist={movePlaylistUi}
				onsortplaylists={sortPlaylistsByNameUi}
			/>
		{/if}
	</div>
	<div
		class="playlist-tree-resize"
		role="separator"
		aria-orientation="vertical"
		aria-label="Resize playlist tree"
		onpointerdown={_startPlaylistTreeResize}
		onpointermove={_resizePlaylistTree}
		onpointerup={_finishPlaylistTreeResize}
		onpointercancel={_finishPlaylistTreeResize}
	></div>
	<div class="list-panel">
		{#if unloadOffer !== null}
			<button class="unload-offer" onclick={() => void _acceptUnloadOffer()}>
				Unload CH {unloadOffer.deck}
			</button>
		{/if}
		<div class="pane-header">
			<PaneTabs
				{tabs}
				active={activePane}
				onactivate={(i) => {
					setRelatedActive(false);
					activePane = i;
				}}
				{relatedActive}
				onrelated={() => void runPerformanceCommandFromUi({ type: 'browser_related', active: true })}
				onclose={libraryTabs.close}
				ontogglesticky={togglePaneSticky}
				onreorder={reorderPaneTabs}
				ondropplaylist={dropPlaylistOnTabBar}
				onsaveas={(i) => void saveAsPlaylistUi(i)}
				onaddpane={addBlankPaneSlot}
				onstep={(delta) => void runPerformanceCommandFromUi({ type: 'browser_step_selection', delta })}
			>
				{#snippet relatedTools()}
					<RelatedCriteriaPopover
						criteria={uiPrefs.library_related_criteria}
						onchange={(patch) =>
							void runPerformanceCommandFromUi({ type: 'browser_related_criteria', ...patch })}
						onreset={() => void runPerformanceCommandFromUi({ type: 'browser_related_criteria_reset' })}
					/>
				{/snippet}
			</PaneTabs>
			<div class="header-right">
				<div class="header-controls-cluster">
				<button
					class="rb-lit-button rb-inert master-dd"
					disabled
					title={plannedTitle('master-dropdown')}
				>
					MASTER <span class="caret">▾</span>
				</button>
				<!-- LIBUX-49: the pencil sits at the toolbar's left end, clear of the search box (which grows
					 leftwards) and of the feedback dock over the bottom-right corner. -->
				{#if playlistSummaryId}
					<PlaylistSummaryLine stats={playlistSummaryState.stats} />
				{/if}
				{#if editablePane}
					<SetTargetReadout summary={setTargetState.summary} onsettarget={(t) => void setTargetState.setTarget(t)} />
				{/if}
				{#if isMissingTracksId(pane.playlist_id)}
					<button
						class="icon-btn missing-remove"
						data-testid="missing-remove-selected"
						disabled={pane.selected_ids.length === 0}
						title="Remove the selected missing tracks from the library. Files stay on disk; a row that is no longer missing refuses the batch."
						onclick={() => void removeSelectedMissingUi(pane.selected_ids)}
					>
						Remove selected
					</button>
				{/if}
				{#if tagList.isTagListId(pane.playlist_id)}
					<button
						class="icon-btn missing-remove"
						data-testid="tag-list-remove-selected"
						disabled={pane.selected_ids.length === 0}
						title="Take the selected tracks off the Tag List (DELETE /api/v1/taglist/items/&lt;stable_id&gt;). The tracks stay in the library."
						onclick={() => void removeTagListSelectionUi(pane.selected_ids)}
					>
						Remove
					</button>
					<button
						class="icon-btn missing-remove"
						data-testid="tag-list-save"
						disabled={pane.rows.length === 0}
						title="Save the Tag List as a new playlist in this order; the Tag List stays (POST /api/v1/taglist:save, opendj taglist save)"
						onclick={() => void saveTagListUi()}
					>
						Save as playlist
					</button>
					<button
						class="icon-btn missing-remove"
						data-testid="tag-list-clear"
						disabled={pane.rows.length === 0}
						title="Empty the Tag List (DELETE /api/v1/taglist, opendj taglist clear)"
						onclick={() => void clearTagListUi(pane.rows.length)}
					>
						Clear
					</button>
				{/if}
				<LibraryHeaderTools
					hasSelection={pane.selected_ids.length > 0}
					editable={editablePane}
					onpick={(action) => void openEditModal(action)}
					onadd={addTrack}
				/>
				<button
					class="icon-btn"
					class:active={uiPrefs.library_density === 'compact'}
					title="compact row density"
					aria-label="compact row density"
					aria-pressed={uiPrefs.library_density === 'compact'}
					onclick={() => setLibraryDensity('compact')}
				>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path d="M2 3h12v1.5H2zM2 6h12v1.5H2zM2 9h12v1.5H2zM2 12h12v1.5H2z" fill="currentColor" />
					</svg>
				</button>
				<button
					class="icon-btn"
					class:active={uiPrefs.library_density === 'cosy'}
					title="cosy row density"
					aria-label="cosy row density"
					aria-pressed={uiPrefs.library_density === 'cosy'}
					onclick={() => setLibraryDensity('cosy')}
				>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path d="M2 3h12v3H2zM2 8h12v3H2z" fill="currentColor" />
					</svg>
				</button>
				<button
					class="icon-btn"
					class:active={uiPrefs.library_single_column}
					title={builtTitle('single-column-layout')}
					aria-label="single column layout"
					aria-pressed={uiPrefs.library_single_column}
					data-testid="single-column-layout"
					onclick={() =>
						void runPerformanceCommandFromUi({
							type: 'library_single_column',
							enabled: !uiPrefs.library_single_column
						})}
				>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path d="M2 2h12v12H2z" fill="none" stroke="currentColor" stroke-width="1.4" />
					</svg>
				</button>
				<button
					class="icon-btn"
					class:active={uiPrefs.library_split_column}
					title={builtTitle('split-column-layout')}
					aria-label="split column layout"
					aria-pressed={uiPrefs.library_split_column}
					data-testid="split-column-layout"
					onclick={() =>
						void runPerformanceCommandFromUi({
							type: 'library_split_column',
							enabled: !uiPrefs.library_split_column
						})}
				>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path
							d="M2 2h12v12H2zM8 2v12"
							fill="none"
							stroke="currentColor"
							stroke-width="1.4"
						/>
					</svg>
				</button>
				<button
					class="icon-btn"
					class:active={uiPrefs.library_mytag_pane}
					title="My Tag pane - tick the selected tracks' tags by type, docked right of the track table (opendj library_mytag_pane)"
					aria-label="My Tag pane"
					aria-pressed={uiPrefs.library_mytag_pane}
					data-testid="mytag-pane-toggle"
					onclick={() =>
						void runPerformanceCommandFromUi({
							type: 'library_mytag_pane',
							enabled: !uiPrefs.library_mytag_pane
						})}
				>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path
							d="M2 2h12v12H2zM10 2v12M11.5 5h1M11.5 8h1M11.5 11h1"
							fill="none"
							stroke="currentColor"
							stroke-width="1.4"
						/>
					</svg>
				</button>
				<div class="library-filter-strip" role="group" aria-label="Library filters">
				<label class="hide-broken" title={formatHideBrokenCheckboxTooltip()}>
					<input
						type="checkbox"
						aria-label="Show broken links"
						checked={!uiPrefs.hide_broken_links}
						onchange={(e) => setHideBrokenLinks(!e.currentTarget.checked)}
					/>
					<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
						<path
							d="M6 5 4.5 3.5a2.1 2.1 0 0 0-3 3L3 8m7-1 1.5 1.5a2.1 2.1 0 0 0 3-3L13 4m-8.5 7.5L11.5 4.5M6.5 9.5l3-3"
							fill="none"
							stroke="currentColor"
							stroke-width="1.4"
							stroke-linecap="round"
						/>
					</svg>
					<span>{LIBRARY_FILTER_LABELS.broken.name}</span>
				</label>
				<!--
					pin 5e3ed689ad3a: this control used to live in `.search-options`,
					which only renders while the search box is focused or non-empty, so
					it vanished the moment you clicked away and the feature looked
					deleted. It belongs in the header row next to Broken, where it is
					always reachable. The persisted pref id stays `next_only_filter`:
					renaming the storage key would silently drop every stored
					preference (prefs.svelte.ts validates that exact key). Only the
					user-facing label changes, to the one the maintainer asked for.
				-->
				<label class="next-only">
					{#if CompatibleFilterPopover}
						<CompatibleFilterPopover mode={uiPrefs.compatible_filter.mode} energyNote={compatibleEnergyNoteText}>
							<input
								type="checkbox"
								aria-label="Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)"
								checked={uiPrefs.next_only_filter}
								onchange={(e) => setNextOnlyFilter(e.currentTarget.checked)}
							/>
							<span>{LIBRARY_FILTER_LABELS.compatible.name}</span>
						</CompatibleFilterPopover>
					{:else}
						<input
							type="checkbox"
							aria-label="Show only tracks compatible with the reference deck (master, else playing, else any loaded with key and BPM)"
							checked={uiPrefs.next_only_filter}
							onchange={(e) => setNextOnlyFilter(e.currentTarget.checked)}
						/>
						<span>{LIBRARY_FILTER_LABELS.compatible.name}</span>
					{/if}
				</label>
				<label
					class="remixes-filter"
					title="Keep only remixes: title version markers (remix / bootleg / rework / VIP / non-radio edit). The lyric repair signal joins this once the full-library alignment run lands"
				>
					<input
						type="checkbox"
						checked={uiPrefs.remixes_filter}
						onchange={(e) => setRemixesFilter(e.currentTarget.checked)}
					/>
					<span>{LIBRARY_FILTER_LABELS.remixes.name}</span>
				</label>
				<label
					class="vocals-filter"
					title={vocalsTitle}
				>
					<input
						type="checkbox"
						checked={uiPrefs.vocals_filter}
						onchange={(e) => setVocalsFilter(e.currentTarget.checked)}
					/>
					<span>{LIBRARY_FILTER_LABELS.vocals.name}</span>
				</label>
				{#if LibraryKeyFilterPopover}
					<LibraryKeyFilterPopover {selectedRowKey} decks={DECK_IDS.map((d) => decks[d])} />
				{/if}

				<label
					class="offline-filter"
					title="Keep only tracks with local audio present (excludes cloud-only and streaming rows)"
				>
					<input
						type="checkbox"
						aria-label="Available offline - keep only tracks with local audio present"
						checked={uiPrefs.available_offline_filter}
						onchange={(e) => setAvailableOfflineFilter(e.currentTarget.checked)}
					/>
					<span>{LIBRARY_FILTER_LABELS.offline.name}</span>
				</label>
				</div>
				<button
					type="button"
					class="rb-lit-button nav-back"
					disabled={navHistory.length === 0}
					title="Back - previous playlist + selection"
					onclick={() => void goBack()}
				>
					← Back
				</button>
				{#if editablePane}
					<button
						type="button"
						class="rb-lit-button"
						data-testid="add-section"
						title="Add a section divider above the selected track, or at the end (POST /api/v1/sections)"
						onclick={sectionsUi.addFromHeader}
					>
						+ Section
					</button>
				{/if}
				<div
					class="search-stack"
					use:selectorNode={{ id: libraryPaneSelectorId('search'), kind: 'leaf', enabled: true }}
				>
					{#if searchFocused || pane.search.trim() !== ''}
						<div class="search-options" aria-label="Search options">
							<label
								class="whole-collection"
								title="Search all playlists uses server FTS across the collection. Unchecked filters only the current pane."
							>
								<input
									type="checkbox"
									checked={pane.whole_collection}
									onchange={(event) => setWholeCollection(event.currentTarget.checked)}
								/>
								<span>Search all playlists</span>
							</label>
						</div>
					{/if}
					<SearchBox
						headerSeam
						value={pane.search}
						mode={searchMode}
						focusToken={searchFocusToken}
						placeholder={searchPlaceholder}
						oninput={setSearch}
						onclear={() => void clearSearchAndReturn()}
						onescapeclear={() => void clearSearchAndReturn()}
						onfocuschange={(f) => (searchFocused = f)}
					/>
				</div>
				</div>
			</div>
		</div>
		{#if uiPrefs.auto_play_enabled && autoPlaySnapshotActive && !autoPlaySnapshotMatchesView}
			<div class="autoplay-snapshot-notice" role="status">
				AutoPlay is using its activation order. Toggle it off and on to use this order.
			</div>
		{/if}
		<InboxExplanation playlistId={pane.playlist_id} {relatedActive} />
		{#if pane.kind === 'playlist' && pane.playlist_id !== null}
			<PlaylistSetTabs playlistId={pane.playlist_id} rows={pane.rows} selectedOrders={pane.selected_orders} />
		{/if}
		{#if canSaveOrder}
			<SaveOrderButton busy={savingOrder} onsave={() => void saveShownOrder()} />
		{/if}
		{#if openSections.length > 0 && pane.sort_key !== null && pane.search.trim() === ''}
			<SectionSortBar
				within={uiPrefs.sort_within_sections}
				onwithin={setSortWithinSections}
				onrestore={restorePlaylistOrder}
			/>
		{/if}
		{#if pane.kind === 'playlist' && pane.playlist_id !== null && setRoutesView.active && setRoutesView.playlistId === pane.playlist_id}
			{#await loadComponentRouteList() then routeList}
				<routeList.default playlistId={pane.playlist_id} rows={pane.rows} />
			{/await}
		{:else if relatedActive}
			<RelatedTracksList
				state={related.state}
				onload={(sid) => loadSuggest(sid)}
				onplay={(sid) => loadSuggest(sid, { play: true })}
			/>
		{:else}
		<div class="list-panel-grow">
		<SessionPlayedBanner />
		<SelectionPlayedLength visibleRows={renderedRows} rows={pane.rows} selectedOrders={pane.selected_orders} />
		<OffloadProgress />
		<div class="mytag-dock" class:open={uiPrefs.library_mytag_pane}>
		<div class="split-tables" class:split={splitView !== null}>
		<div
			class="split-col"
			class:split-right={splitView !== null && splitView.right === pane}
			data-testid="split-active-table"
			role="region"
			aria-label="active track table"
			ondragstartcapture={() => (splitDragFrom = pane)}
			ondragover={(e) => splitDragOver(e, pane)}
			ondrop={(e) => void splitDrop(e, pane)}
		>
		{#if splitView !== null}
			<div class="split-title active">{pane.title === '' ? 'Empty pane' : pane.title}</div>
		{/if}
		<LibraryLoadIndicator
			loading={pane.loading}
			progress={pane.load_progress}
			searching={pane.searching}
		/>
		<!-- #13703: the track table is a selector group over its rows; W/S stay row movement inside it (#9395). -->
		<div
			class="tracks-sel-node"
			use:selectorNode={{
				id: libraryPaneSelectorId('tracks'),
				kind: libraryPaneSelectorKind('tracks'),
				enabled: true
			}}
		>
		<TrackTable
			bind:this={trackTable}
			libraryMode={library !== null}
			pairedPartnerIds={pairingIndex.partnerIds}
			pairPartners={pairingGraph.partners}
			pairError={pairingGraph.error ?? pairingIndex.error}
			pairPulses={pairingGraph.pulses}
			{provider}
			stackPlaylistId={pane.playlist_id}
			selectedIds={pane.selected_ids}
			selectedOrders={pane.selected_orders}
			{loadedIds}
			{playedIds}
			{vocalsById}
			{markerAnlzById}
			{previewStripById}
			{stripLoadingById}
			sortKey={pane.sort_key}
			sortDir={pane.sort_dir}
			{emptyMessage}
			missingTracksExplanation={
				isMissingTracksId(pane.playlist_id) ? MISSING_TRACKS_RETENTION_EXPLANATION : null
			}
			onemptyretry={
				wholeCollectionActive && pane.search_error !== null
					? () => void _searchWholeCollection(pane, pane.search)
					: undefined
			}
			onemptyclear={emptySearchClearOffer ? clearFiltersFromEmptyState : undefined}
			{filterBypassNote}
			restoreKey={`${activePane}:${navEpoch}`}
			scrollTop={pane.scroll_top}
			{browseScroll}
			removable={editablePane}
			collectionAll={source === 'collection' && pane.playlist_id === 'all'}
			readOnly={readOnlyPane}
			reorderable={reorderablePane}
			{reorderBlocked}
			onrestoreorder={restorePlaylistOrder}
			onscrollcursor={(top) => {
				_libraryRefreshGate.noteScroll();
				panes[activePane].rememberScroll(top);
			}}
			onrenderedrowcapacity={noteRenderedLibraryRowCapacity}
			onlibraryviewport={noteLibraryViewport}
			onsort={sortBy}
			onselectrow={selectRow}
			onselectalltracks={() => {
				if (selectAllRows(pane, renderedRows) === 0) pushToast('no tracks to select', 'info');
				else browserKeys.tracksMoved();
			}}
			onloadrow={loadRow}
			onkeycardfailed={(message) => pushToast(message, 'error')}
			onpickdoubledeck={pickDoubleDeck}
			onloadconfirmcancelled={_releaseDeckReservation}
			onpreviewseek={library === null ? previewSeek : library.preview}
			onrefused={(reason) => pushToast(reason, 'error')}
			onrate={rateRow}
			oncomment={commentRow}
			onpatchrow={(stable_id, map) => updateRowAcrossPanes(panes, stable_id, map)}
			onrowvisible={rowVisible}
			onremoverow={removeRow}
			onremoverows={_removeMemberships}
			{removingRowKeys}
			{restoringRowKeys}
			sectionHeaders={tableView.headers}
			{renamingSectionId}
			onsectionrenamestart={(id) => (renamingSectionId = id)}
			onsectionrename={sectionsUi.rename}
			onsectionrenamecancel={() => (renamingSectionId = null)}
			onsectionremove={sectionsUi.remove}
			onsectioninsert={sectionsUi.insertAbove}
			onsectiontoggle={setSectionCollapsed}
			onsectiondragitems={sectionsUi.dragItems}
			oninsertsection={(row) => sectionsUi.insert(row.order - 1)}
			onmoveentries={sectionsUi.move}
			onstemsdonext={(ids) => void libraryJobsStore.doNext('stems', ids, pushToast)}
			onlyricsdonext={(ids) => void libraryJobsStore.doNext('lyrics', ids, pushToast)}
			onopeneditmodal={(kind) => void openEditModal(kind)}
			onremovefromlibrary={(ids) => void removeFromLibraryUi(ids)}
			onrelocated={() => void _reloadActivePane()}
			oneditrefresh={() => void _reloadActivePane()}
			onaddtoplaylist={(ids) => openAddToPlaylistPicker(ids)}
			onnewplaylistfromselection={(ids) => void newPlaylistFromSelectionUi(ids)}
			shuffleDeps={playlistShuffleDeps}
			ongenrefilter={genreFilter}
			{genreFilterUntil}
			searchQuery={pane.search}
			findQuery={findHighlightQuery}
			{suggestHoverId}
			compatibleReferenceKey={nextOnlyRef?.key ?? null}
		/>
		</div>
		</div>
		{#if splitView !== null && passivePane !== null}
			{@const other = passivePane}
			<div
				class="split-col passive"
				class:split-right={splitView.right === other}
				data-testid="split-passive-table"
				role="region"
				aria-label="second track table"
				ondragstartcapture={() => (splitDragFrom = other)}
				ondragover={(e) => splitDragOver(e, other)}
				ondrop={(e) => void splitDrop(e, other)}
			>
				<button
					type="button"
					class="split-title"
					title="Make this table the active pane: the tabs, search and playlist tree then act on it"
					onclick={() => activateSplitPane(other)}
				>
					{other.title === '' ? 'Empty pane' : other.title}
				</button>
				<TrackTable
					passive
					libraryMode={library !== null}
					pairedPartnerIds={pairingIndex.partnerIds}
					pairPartners={pairingGraph.partners}
					pairError={pairingGraph.error ?? pairingIndex.error}
					provider={passiveProvider}
					stackPlaylistId={other.playlist_id}
					selectedIds={other.selected_ids}
					selectedOrders={other.selected_orders}
					{loadedIds}
					{playedIds}
					{vocalsById}
					{markerAnlzById}
					{previewStripById}
					{stripLoadingById}
					sortKey={other.sort_key}
					sortDir={other.sort_dir}
					emptyMessage={other.loading ? null : other.playlist_id === null ? 'Click the title above, then pick a playlist in the tree' : 'No tracks'}
					missingTracksExplanation={
						isMissingTracksId(other.playlist_id) ? MISSING_TRACKS_RETENTION_EXPLANATION : null
					}
					restoreKey={`${panes.indexOf(other)}:${navEpoch}`}
					scrollTop={other.scroll_top}
					readOnly
					onscrollcursor={(top) => other.rememberScroll(top)}
					onsort={(key) => {
						activateSplitPane(other);
						sortBy(key);
					}}
					onselectrow={(row, event) => {
						activateSplitPane(other);
						selectRow(row, event);
					}}
					onloadrow={loadRow}
					onkeycardfailed={(message) => pushToast(message, 'error')}
					onpickdoubledeck={pickDoubleDeck}
					onloadconfirmcancelled={_releaseDeckReservation}
					onrate={rateRow}
					onrowvisible={rowVisible}
				/>
			</div>
		{/if}
		</div>
		{#if uiPrefs.library_mytag_pane}
			<MyTagPane
				groups={myTagGroups}
				selectedCount={pane.selected_ids.length}
				busy={myTagBusy}
				ontoggle={(tag) => void toggleMyTagUi(tag)}
			/>
		{/if}
		</div>
		</div>
		{/if}
		{#if filterFallbackNote !== null}
			<div class="filter-fallback-note" role="status">{filterFallbackNote}</div>
		{/if}
		<LyricSearchResults
			query={pane.search}
			active={wholeCollectionActive}
			primarySettled={!pane.searching}
			onerror={(message) => pushToast(message, 'error')}
		/>
		<!-- LIBUX-02: one chevron collapses/restores both panels together, so
		     TrackTable (flex: 1 in this column) reclaims their vertical space
		     the instant they stop rendering. -->
		<div
			class="library-panels-collapse-bar"
			class:collapsed={isLibraryPanelsCollapsed()}
			data-testid="library-panels-collapse-bar"
		>
			<button
				type="button"
				class="panels-chevron"
				title={isLibraryPanelsCollapsed()
					? 'Show Next / Recommended panels'
					: 'Hide Next / Recommended panels'}
				aria-label={isLibraryPanelsCollapsed()
					? 'Show Next / Recommended panels'
					: 'Hide Next / Recommended panels'}
				aria-pressed={isLibraryPanelsCollapsed()}
				onclick={() =>
					void runPerformanceCommandFromUi({
						type: 'library_panels_toggle',
						collapsed: !isLibraryPanelsCollapsed()
					})}
			>
				{isLibraryPanelsCollapsed() ? '‹' : '›'}
			</button>
		</div>
		<!-- LIBWS-03: the suggest strips follow deck 1, which Library mode lacks. -->
		{#if !isLibraryPanelsCollapsed() && library === null}
			<div
				class="library-panels-strips"
				class:busy={deckLoadBusy}
				role="region"
				aria-label="Next and Recommended track suggestions"
				tabindex="0"
				aria-busy={deckLoadBusy}
			>
			{#if deckLoadBusy}
				<div class="library-panels-load-overlay" data-testid="library-panels-deck-load-spinner">
					<SpinnerIcon size={14} />
				</div>
			{/if}
			<div class="library-panels-strips-body">
			<!-- dj_copilot suggest-next strip: keyed to the deck-1-loaded track. -->
			<SuggestNextStrip
				stableId={decks[1].stable_id}
				targetLabel={suggestTargetDeck === null ? null : `CH ${suggestTargetDeck}`}
				playTargetLabel={suggestPlayTargetDeck === null ? null : `CH ${suggestPlayTargetDeck}`}
				onload={(sid) => loadSuggest(sid)}
				onplay={(sid, pressT0Ms) => loadSuggest(sid, { play: true, pressT0Ms })}
				onhover={(sid) => (suggestHoverId = sid)}
				oncandidates={(cands) => (suggestCandidates = cands)}
			/>
			<RecommendedSection
				candidates={suggestCandidates}
				currentPlaylistId={pane.playlist_id}
				currentPlaylistMemberIds={playlistMemberIds}
				referenceBpm={masterRef?.bpm ?? null}
				referenceKey={masterRef?.key ?? null}
				stableId={decks[1].stable_id}
				onload={(sid) => loadSuggest(sid)}
				onplay={(sid, pressT0Ms) => loadSuggest(sid, { play: true, pressT0Ms })}
				onhover={(sid) => (suggestHoverId = sid)}
			/>
			</div>
			</div>
		{/if}
	</div>
	<div class="bottom-bar">
		{#if usbDetectPulseActive()}
			<button
				type="button"
				class="usb-detect-ribbon"
				data-testid="bottom-bar-usb-detect"
				title="USB stick detected - open the USB panel (does not interrupt mixing)"
				aria-label="USB stick detected"
				onclick={() => openUsbPanel()}
			>
				<span class="usb-detect-ribbon-label">
					USB{usbDetectPulseIds().length === 1 ? '' : 's'} detected
				</span>
			</button>
		{/if}
		<button
			type="button"
			class="icon-btn"
			data-testid="bottom-bar-export-eject"
			title="Export / eject - open the USB screen to write an export to a stick or eject it"
			aria-label="export/eject"
			onclick={openUsbExport}
		>
			<svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">
				<path d="M8 3l5 6H3zM3 11h10v2H3z" fill="currentColor" />
			</svg>
		</button>
		<!-- This is our own app, not the vendor whose library format it reads
		     (pin 571f4281ecea, the maintainer, Wed 2 Sep 2026). -->
		<span class="wordmark">open dj</span>
		<LibraryJobsChrome />
		<!-- LIBUX-15702: the one set of status dots sits here, bottom left, beside the coverage dots. -->
		<ConnDotsStrip libDot={libraryHealth} beDot={backendOnline} feDot={frontendOnline} softDots={softConnDots} />
		<div class="library-health" aria-label="library processing health">
			{#each [frontendOnline, backendOnline, libraryHealth, vocalsCompletion, stemsCompletion, lyricsCompletion] as dot (dot.label)}
				<button
					type="button"
					class:complete={dot.state === 'complete'}
					class:incomplete={dot.state === 'incomplete'}
					class:unavailable={dot.state === 'unavailable'}
					class:error={dot.state === 'error'}
					class:loading={dot.state === 'loading'}
					class:waiting={dot.state === 'waiting'}
					class="health-dot"
					aria-label={`${dot.label}: ${dot.detail}`}
				>
					<span aria-hidden="true"></span>
				</button>
			{/each}
			<StemCacheHealthDot />
			<div class="health-popover" role="tooltip" use:viewportFloatingPopover={{ preferred: 'above', gap: 4 }}>
				{#each [frontendOnline, backendOnline, libraryHealth, vocalsCompletion, stemsCompletion, lyricsCompletion] as dot (dot.label)}
					<p><strong>{dot.label}</strong><br />{dot.detail}</p>
				{/each}
			</div>
		</div>
		<div class="tray-right-cluster">
			<!-- Library mode has no audio engine to open: the MIDI / audio I/O
			     entry acquires the output devices, so it is Gig only. -->
			{#if library === null}
				<button
					type="button"
					class="tray-midi"
					aria-label="Open audio I/O and MIDI"
					title="Open audio I/O view (MIDI connect)"
					onclick={() => {
						// Same entry as the mixer's I/O button: acquire the audio devices
						// inside this click's user gesture (selectAudioOutput needs it,
						// and device labels stay locked without it), then open the view.
						void runPerformanceCommandFromUi({ type: 'headphone_output_acquire' });
						openIoView();
					}}
				>
					MIDI
				</button>
			{/if}
			<button
				type="button"
				class="tray-preview"
				class:active={previewCue.playing}
				disabled={!previewCue.playing}
				aria-label={previewCue.playing ? 'Stop library preview' : 'Library preview cue'}
				title={previewCue.playing ? 'Stop library preview' : 'No preview playing: click a mini-waveform to start one'}
				onclick={() => void stopPreviewCue()}
			>
				Preview
			</button>
		</div>
		<!-- The build identity lives at the RIGHT end of this tray on
		     /performance. It used to be position:fixed bottom-left, sitting on
		     top of the connectivity dots. The root layout mounts it in the app
		     shell's own tray instead, and that branch never renders for this
		     route, so exactly one is ever on screen. -->
		<BuildIdentity />
		<span class="grip" aria-hidden="true">
			<svg viewBox="0 0 12 12" width="10" height="10">
				<path d="M11 1L1 11M11 5L5 11M11 9L9 11" stroke="currentColor" stroke-width="1" />
			</svg>
		</span>
	</div>
</section>

{#if namePrompt && NamePromptDialog}
	{#key namePrompt}
		<NamePromptDialog
			title={namePrompt.title}
			initial={namePrompt.initial}
			onsubmit={(name) => settleNamePrompt(name)}
			oncancel={() => settleNamePrompt(null)}
		/>
	{/key}
{/if}

{#if browserConfirmPending && BrowserConfirmDialog}
	<!-- Keyed per request (PR #4014, Sol P2): a superseding confirmation remounts
	     the dialog, so the previous prompt's checkboxes never carry over. -->
	{#key browserConfirmPending}
	<BrowserConfirmDialog
		bind:open={browserConfirmOpen}
		title={browserConfirmPending.title}
		message={browserConfirmPending.message}
		primaryLabel={browserConfirmPending.primaryLabel}
		secondaryLabel={browserConfirmPending.secondaryLabel}
		showDefault={browserConfirmPending.showDefault}
		onPrimary={(opts) => {
			browserConfirmPending?.resolve({ ok: true, ...opts });
			browserConfirmPending = null;
		}}
		onSecondary={(opts) => {
			browserConfirmPending?.resolve({ ok: false, ...opts });
			browserConfirmPending = null;
		}}
	/>
	{/key}
{/if}

<TrackEditModals
	{openModal}
	stableIds={pane.selected_ids}
	etags={modalEtags}
	rows={pane.rows}
	onclose={() => (openModal = null)}
	onapplied={onEditApplied}
/>

<AddToPlaylistPicker
	open={addToPlaylistIds !== null}
	playlists={writablePlaylistNodes(treeNodes)}
	onpick={(node) => void addTracksToPlaylist(node)}
	onclose={closeAddToPlaylistPicker}
/>

{#if folderDupPrompt !== null}
	<PlaylistFolderDupModal
		rows={folderDupPrompt.rows}
		ondone={(decisions) => {
			folderDupPrompt?.resolve(decisions);
			folderDupPrompt = null;
		}}
		oncancel={() => {
			folderDupPrompt?.resolve(null);
			folderDupPrompt = null;
			pushToast('Folder drop held duplicates unresolved; playlist may be partial', 'error');
		}}
	/>
{/if}

<UsbExportScreenLoader />

<style>
	.spotify-panel-status {
		margin: 8px;
		font-size: 12px;
		color: var(--text-dim, #888);
	}
	.rb-browser {
		grid-area: browser;
		position: relative;
		display: grid;
		grid-template-areas:
			'rail tree divider list'
			'bottom bottom bottom bottom';
		grid-template-rows: minmax(0, 1fr) 18px;
		min-height: 0;
		background: var(--rb-bg);
		/* Top seam is the deck/mixer bottom inset ring only (UIBORDER-01). */
		font-size: var(--rb-fs-browser);
		/* SKINLAYOUT-13413: the browser region is the size container its compact
		 * tier queries (@container browser, after .pane-header), never @media. */
		container-type: inline-size;
		container-name: browser;
	}
	.tree-panel {
		grid-area: tree;
		min-height: 0;
		background: var(--rb-panel);
	}
	.playlist-tree-resize {
		grid-area: divider;
		cursor: col-resize;
		background: var(--rb-border);
		touch-action: none;
	}
	.playlist-tree-resize:hover,
	.playlist-tree-resize:active { background: var(--rb-accent); }
	/* #13703: the track table selector wrapper stays out of the flex column. */
	.tracks-sel-node {
		display: contents;
	}
	/* LIBUX-9743: the columns go to zero inline; the tree stays mounted so its folders keep their state. */
	.rb-browser.single-column .tree-panel,
	.rb-browser.single-column .playlist-tree-resize { display: none; }
	/* `overflow: hidden` is load-bearing, not tidiness. TrackTable's LIBUX-01
	 * `.tt-root` min-height is an ABSOLUTE floor, so on a window too short to
	 * honor it the table stays at its floor height and, with the default
	 * `overflow: visible`, simply paints outside this panel: measured at the
	 * repo's standard 1280x800 /performance viewport, `.tt-root` ran to
	 * y=869 in an 800px window (69px off-screen), `.perf-root` reported
	 * scrollHeight 895 against clientHeight 800, and the rows painted over
	 * the browser's 18px bottom bar. Clipping here keeps the panel's own
	 * chrome intact and confines the shortfall to "fewer rows visible",
	 * which is the documented degradation (PR #1007 discussion
	 * r3921443899). Safe for the panel's popovers: `.unload-offer` is
	 * absolutely positioned INSIDE this box, and TrackTable's
	 * `.load-confirm` is `position: fixed`, which this rule cannot clip
	 * because `.list-panel` establishes no containing block for it (no
	 * transform/filter/contain here, only `position: relative`). */
	/* LIBUX-02: one flex grow bucket for the table stack so Next/Recommended
	 * reclaim goes to TrackTable, not a wrapping pane header. */
	/* LIBUX-02 floor: thead + 3 compact rows + scrollbar gutter, so with four
	 * decks on a 1280x800 or 1440x900 window the strips yield, not the rows. */
	.list-panel-grow {
		--list-panel-table-floor: calc(20px + 3 * 22px + 17px);
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: var(--list-panel-table-floor);
		min-width: 0;
	}
	.list-panel-grow :global(.tt-root) {
		flex: 1 1 0;
		min-height: var(--list-panel-table-floor);
	}
	/* LIBUX-9754: single-table mode uses a real column; split mode keeps grid. */
	.split-tables:not(.split) {
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: 0;
		min-width: 0;
	}
	.split-tables:not(.split) > .split-col {
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: 0;
		min-width: 0;
	}
	/* Issue #10026: the dock always participates in the grow bucket; open adds My Tag. */
	.mytag-dock {
		display: flex;
		flex-direction: column;
		flex: 1 1 0;
		min-height: 0;
		min-width: 0;
	}
	.mytag-dock.open {
		display: flex;
		flex: 1 1 0;
		min-height: 0;
	}
	.mytag-dock.open > .split-tables {
		display: flex;
		flex: 1 1 0;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
	}
	.mytag-dock.open > .split-tables.split {
		display: grid;
	}
	.split-tables.split {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: 4px;
		flex: 1 1 0;
		min-height: 0;
	}
	.split-tables.split > .split-col {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		order: 1;
	}
	.split-tables.split > .split-col.split-right {
		order: 2;
	}
	.split-title {
		display: block;
		width: 100%;
		text-align: left;
		background: transparent;
		border: none;
		cursor: pointer;
		padding: 1px 6px;
		font-size: 10px;
		color: var(--rb-text-dim);
		border-bottom: 1px solid var(--rb-border);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.split-title.active {
		color: var(--rb-text);
		box-shadow: inset 0 -2px var(--rb-accent);
	}
	.list-panel {
		grid-area: list;
		display: flex;
		flex-direction: column;
		min-height: 0;
		min-width: 0;
		overflow: hidden;
		background: var(--rb-panel);
		position: relative;
	}
	.unload-offer {
		position: absolute;
		left: 50%;
		bottom: 28px;
		transform: translateX(-50%);
		z-index: 5;
		padding: 8px 18px;
		border: 1px solid var(--rb-orange);
		border-radius: 4px;
		background: rgba(20, 24, 32, 0.94);
		color: var(--rb-orange);
		font-family: var(--rb-font);
		font-size: 13px;
		font-weight: 600;
		cursor: pointer;
		box-shadow: 0 4px 16px rgba(0, 0, 0, 0.45);
	}
	.unload-offer:hover {
		background: rgba(232, 161, 58, 0.18);
	}
	/* min-height, not height: the control row below is allowed to wrap onto a
	   second line when it cannot fit, and this header grows with it. Measured
	   at 1280x800: `.list-panel` is 944px there, and an editable playlist's
	   header-right is 808px + the 190px AddTrackSearch = 998px, so something
	   HAD to give (before LIBUX-49 parked AddTrackSearch). A fixed height gave
	   `.list-panel`'s `overflow: hidden` the rightmost controls silently; growing instead costs
	   one row of library, which is this panel's documented degradation.
	   `library-min-5-rows.test.mjs` reads this number as the header's floor. */
	.pane-header {
		flex: none;
		display: flex;
		align-items: stretch;
		justify-content: space-between;
		min-height: 24px;
		border-bottom: 1px solid var(--rb-border);
		background: var(--rb-panel);
		min-width: 0;
		container: browser-header / inline-size;
	}
	/* UIBORDER-13677 (#13525): pane-header owns the bottom seam; child controls
	 * must not paint a second horizontal edge (border-audit reads width, not color). */
	.pane-header .header-controls-cluster > :global(.rb-lit-button),
	.pane-header :global(.library-key-filter-pop) > :global(.rb-lit-button) {
		border-top-width: 0;
		border-bottom-width: 0;
	}
	.header-right {
		display: flex;
		align-items: flex-start;
		gap: 4px;
		padding: 0 6px;
		flex: 0 1 auto;
		min-width: 0;
	}
	.header-controls-cluster {
		display: flex;
		flex-wrap: nowrap;
		align-items: center;
		gap: 4px;
		flex: 1 1 auto;
		min-width: 0;
	}
	/* KEYSHIFT-05: the compatible mode badge needs about 30 px. At 1440 px in
	 * the Gothic skin, with every child shrinkable, it squeezed MASTER and
	 * Back onto two lines (28 px tall in the 24 px header). Pinning the two
	 * buttons makes the search box give up the width instead. In a header
	 * narrower than 864 px (a 1200 px window on /performance, or the Crate
	 * Desk's narrower pane) the badge hides and the row behaves as before. */
	@container browser-header (min-width: 864px) {
		.header-controls-cluster > :global(.rb-lit-button) {
			flex: none;
		}
	}
	/* SKINLAYOUT-13413: compact browser tier by container query (the
	 * /performance browser spans the window, so a 1280 px window never
	 * matches). Under 600 px the pane header lets its controls wrap onto
	 * extra lines under the tabs instead of clipping them, so every control
	 * stays on screen and clickable. Nothing hides and no font scales. */
	@container browser (max-width: 599px) {
		.pane-header,
		.header-controls-cluster {
			flex-wrap: wrap;
		}
	}
	.autoplay-snapshot-notice {
		flex: none;
		padding: 3px 8px;
		border-bottom: 1px solid color-mix(in srgb, var(--rb-orange) 65%, var(--rb-border));
		background: color-mix(in srgb, var(--rb-orange) 12%, var(--rb-panel));
		color: var(--rb-orange);
		font-size: var(--rb-fs-label);
		line-height: 16px;
		text-align: center;
	}
	.filter-fallback-note {
		flex: none;
		padding: 3px 8px;
		border-top: 1px solid color-mix(in srgb, var(--rb-accent) 55%, var(--rb-border));
		background: color-mix(in srgb, var(--rb-accent) 10%, var(--rb-panel));
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		line-height: 16px;
		text-align: center;
	}
	.search-stack {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 3px;
		flex: 1 1 auto;
		min-width: 0;
	}
	/* The search box's explainer wrapper sized to its content (195 px in the
	 * Gothic skin), so a narrowed search stack let it spill left over Back.
	 * Capping it at the stack's width lets the search field shrink instead. */
	.search-stack > :global(.explainer) {
		max-width: 100%;
	}
	.library-filter-strip {
		display: flex;
		align-items: center;
		gap: 8px;
		flex: 0 1 auto;
		min-width: 176px;
		max-width: 220px;
		overflow: hidden;
		white-space: nowrap;
		mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 24px), transparent 100%);
		transition: max-width 180ms ease;
	}
	.library-filter-strip:hover,
	.library-filter-strip:focus-within {
		max-width: min(80vw, 900px);
		mask-image: none;
	}
	.library-filter-strip > * {
		flex: none;
	}
	@media (prefers-reduced-motion: reduce) {
		.library-filter-strip {
			transition: none;
		}
	}
	.search-options {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: var(--rb-fs-label);
		white-space: nowrap;
	}
	.master-dd {
		font-size: var(--rb-fs-label);
	}
	.hide-broken,
	.next-only,
	.remixes-filter,
	.vocals-filter,
	.offline-filter {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		white-space: nowrap;
		cursor: pointer;
	}
	.hide-broken:hover,
	.next-only:hover,
	.remixes-filter:hover,
	.vocals-filter:hover,
	.offline-filter:hover {
		color: var(--rb-text);
	}
	.hide-broken input,
	.next-only input,
	.remixes-filter input,
	.vocals-filter input,
	.offline-filter input {
		width: 10px;
		height: 10px;
		margin: 0;
		accent-color: var(--rb-accent);
		cursor: pointer;
	}
	.whole-collection {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		white-space: nowrap;
		cursor: pointer;
	}
	.whole-collection:hover {
		color: var(--rb-text);
	}
	.whole-collection input {
		width: 10px;
		height: 10px;
		margin: 0;
		accent-color: var(--rb-accent);
		cursor: pointer;
	}
	.caret {
		font-size: 7px;
	}
	.icon-btn {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 20px;
		height: 18px;
		padding: 0;
		background: transparent;
		border: none;
		color: var(--rb-text-dim);
		cursor: pointer;
	}
	.icon-btn:disabled {
		cursor: default;
	}
	.icon-btn.active {
		color: var(--rb-accent);
	}
	/* LIBM-78b: a text button in the icon row, only on the Missing Tracks pane. */
	.icon-btn.missing-remove {
		width: auto;
		padding: 0 6px;
		white-space: nowrap;
	}
	/* PERF-UI-01: at 1280x720 leftover is ~107px after the compact
	 * wavestack. A wrapping pane-header (~45px) would steal the one
	 * visible track row. Keep the 24px floor; overflow clips inert
	 * header-right buttons rather than wrapping.
	 * 800px matches performance-library-panels.spec.ts (LIBUX-17 gate).
	 * 1003px matches LIBUX-02 strip reclaim at 1680x1003: a freed strip must
	 * not let the header wrap and eat the returned pixels. */
	@media (max-height: 800px), (min-height: 1003px) {
		.pane-header {
			height: 24px;
			max-height: 24px;
			overflow: hidden;
			align-items: center;
		}
		.header-right {
			height: 24px;
			max-height: 24px;
			overflow: hidden;
			align-items: center;
		}
		.header-controls-cluster {
			flex-wrap: nowrap;
			align-items: center;
			height: 24px;
			max-height: 24px;
			overflow: hidden;
		}
	}
	.library-panels-collapse-bar {
		flex: none;
		display: flex;
		align-items: center;
		justify-content: flex-start;
		min-height: 12px;
		background: var(--rb-panel);
	}
	.library-panels-collapse-bar.collapsed {
		justify-content: flex-end;
	}
	/* LIBUX-8186: when the track table sits on its floor these strips give way,
	 * down to the Next strip's own 26px, and scroll, so a PAIRED row below
	 * the fold is reachable instead of cut off by `.list-panel`'s clip. The
	 * 52px reservation lives on the body so it is not also the shrink floor. */
	.library-panels-strips {
		position: relative;
		/* LIBUX-02: reserve the full strip column (52px body + 2px scroll pad) in the
		 * flex layout, not only in paint, so TrackTable regains the same amount when
		 * this block unmounts (performance-library-panels at 1680x1003). `0 0 auto`
		 * used content ~31px while the box measured 52px. */
		flex: 0 0 54px;
		width: 100%;
		min-height: 54px;
		overflow: hidden auto;
	}
	/* LIBUX-8186: below 1003px, shrink and scroll so mono-dev border audit can
	 * reach the PAIRED row without clipping (ui-border-audit at 1000px). */
	@media (max-height: 1002px) {
		.library-panels-strips {
			flex: 0 1 auto;
			flex-basis: auto;
			min-height: 0;
			max-height: none;
		}
	}
	.library-panels-strips-body {
		min-height: 52px;
		/* Room for rec-paired-row's bottom border when scrolled flush (LIBUX-8186). */
		padding-bottom: 2px;
		box-sizing: border-box;
	}
	.library-panels-strips.busy > :not(.library-panels-load-overlay) {
		pointer-events: none;
		opacity: 0.45;
	}
	.library-panels-load-overlay {
		position: absolute;
		inset: 0;
		z-index: 3;
		display: flex;
		align-items: center;
		justify-content: center;
		width: 100%;
		background: color-mix(in srgb, var(--rb-panel) 72%, transparent);
	}
	.panels-chevron {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 16px;
		height: 12px;
		padding: 0;
		background: transparent;
		border: none;
		color: var(--rb-text-dim);
		font-size: 10px;
		line-height: 1;
		cursor: pointer;
	}
	.panels-chevron:hover {
		color: var(--rb-accent);
	}
	.usb-detect-ribbon {
		position: relative;
		flex: none;
		max-width: 160px;
		height: 12px;
		padding: 0 6px;
		border: 1px solid color-mix(in srgb, var(--rb-orange) 70%, transparent);
		background: color-mix(in srgb, var(--rb-orange) 18%, transparent);
		cursor: pointer;
		animation: usb-detect-pulse 1.2s ease-in-out infinite;
	}
	.usb-detect-ribbon-label {
		display: block;
		font-size: 9px;
		line-height: 12px;
		color: var(--rb-orange);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	@keyframes usb-detect-pulse {
		0%,
		100% {
			opacity: 0.55;
		}
		50% {
			opacity: 1;
		}
	}
	.bottom-bar {
		grid-area: bottom;
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 0 6px;
		/* Gaps in the 18px bar are chrome, not controls: let pointer hits reach
		 * the performance surface under the corner (#13523 QuickDraw probe). */
		pointer-events: none;
		/* Issue #3097: this row and PerformanceAppNav (position: fixed,
		 * bottom-left, height 18px) are both anchored to the exact same
		 * bottom-left rectangle - this row via normal grid flow, the nav via
		 * `position: fixed` on top of it (z-index 50). Left-padding by the
		 * nav's reserved width keeps this row's own content (the wordmark
		 * first of all) from rendering underneath it, instead of merely
		 * being covered by a higher stacking context. */
		padding-left: var(--rb-perf-nav-w);
		background: var(--rb-panel);
		border-top: 1px solid var(--rb-border);
	}
	.bottom-bar > :global(*) {
		pointer-events: auto;
	}
	.job-ribbon {
		position: relative;
		flex: 1;
		height: 12px;
		border: 1px solid color-mix(in srgb, var(--job) 55%, transparent);
		background: color-mix(in srgb, var(--job) 12%, transparent);
		overflow: hidden;
		min-width: 80px;
	}
	.job-ribbon-fill {
		position: absolute;
		inset: 0 auto 0 0;
		width: calc(var(--pct) * 100%);
		background: color-mix(in srgb, var(--job) 55%, transparent);
	}
	.job-ribbon-label {
		position: relative;
		z-index: 1;
		display: block;
		padding: 0 6px;
		font-size: 9px;
		line-height: 12px;
		color: var(--rb-text);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.library-health {
		position: relative;
		display: flex;
		align-items: center;
		gap: 3px;
		flex-shrink: 0;
		z-index: 6;
	}
	.health-dot {
		position: relative;
		width: 12px;
		height: 12px;
		padding: 0;
		border: none;
		background: transparent;
		cursor: help;
	}
	.health-dot > span:first-child {
		display: block;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: #3a4048;
		box-shadow: inset 0 0 0 1px #23282f;
	}
	.health-dot.complete > span:first-child {
		background: var(--rb-green, #35c04f);
		box-shadow: 0 0 4px color-mix(in srgb, var(--rb-green, #35c04f) 70%, transparent);
	}
	.health-dot.loading > span:first-child { background: color-mix(in srgb, var(--rb-accent) 60%, #3a4048); }
	.health-dot.incomplete > span:first-child { background: var(--rb-orange); }
	/* HEALTH-8304: amber, softened and pulsing: no answer yet, not a verdict. */
	.health-dot.waiting > span:first-child { background: var(--rb-orange); opacity: 0.6; animation: health-dot-waiting 1.6s ease-in-out infinite; }
	@keyframes health-dot-waiting { 50% { opacity: 1; } }
	@media (prefers-reduced-motion: reduce) {
		.health-dot.waiting > span:first-child {
			animation: none;
		}
	}
	:global(html[data-reduce-motion]) .health-dot.waiting > span:first-child {
		animation: none;
	}
	.health-dot.unavailable > span:first-child { background: var(--rb-text-dim); }
	.health-dot.error > span:first-child { background: var(--rb-red, #d9534f); }
	.health-popover {
		display: none;
		position: fixed;
		min-width: 180px;
		max-width: 320px;
		padding: 6px 8px;
		border: 1px solid var(--rb-border);
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font: inherit;
		font-size: var(--rb-fs-label);
		text-align: left;
		white-space: normal;
		box-shadow: 0 3px 10px rgb(0 0 0 / 40%);
		/* A read-only tooltip: it must never take a click meant for the library
		 * underneath, and the pointer resting on it must not hold it open. */
		pointer-events: none;
	}
	.health-popover p {
		margin: 0 0 4px;
	}
	.health-popover p:last-child {
		margin-bottom: 0;
	}
	.library-health:hover .health-popover,
	.library-health:focus-within .health-popover { display: block; }
	/* Regular weight in the UI font (the maintainer, Mon 5 Oct 2026: "bolded, which is
	   incorrect"). The shipped Anybody subset is weight 800 only, so the brand
	   face cannot draw this regular; it stays on the bold titles. */
	.wordmark {
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		font-weight: 400;
		letter-spacing: 0.5px;
	}
	.grip {
		/* No auto margin: the build identity that now precedes it already
		   carries one, and TWO auto margins split the free space between them
		   instead of pushing the pair to the right. The chip absorbs the gap;
		   the grip stays welded to its right, in the corner. */
		color: var(--rb-text-dim);
	}
</style>
