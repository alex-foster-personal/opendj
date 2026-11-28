<script lang="ts">
	/**
	 * Build unit: topbar (COMPONENT-MAP 1.1, SCREENSHOT-SPEC 1).
	 * Real elements: master-volume slider (webaudio master GainNode) and
	 * the live clock (client Date, HH:MM). Everything else renders
	 * visually authentic but inert per the component map: PERFORMANCE
	 * dropdown, view-layout icon cluster (4-waveform icon painted
	 * active/blue statically), LINK, PAD/MIDI dim labels, info icon,
	 * gear, refresh arrow. The yellow Free badge is static chrome.
	 *
	 * Master volume renders the shared mixer read model and dispatches through
	 * the same typed command path used by browser IPC and presets.
	 */
	import { page } from '$app/stores';
	import { onMount, tick, type Snippet } from 'svelte';
	import { clampToViewport } from '$lib/ui/clamp-to-viewport';
	import {
		DECK_IDS,
		engine,
		getDeckState,
		isMasterMuted,
		mixerState
	} from '$lib/rb/audio-engine.svelte';
	import { masterMuteReason } from '$lib/player/master-mute.svelte';
	import { openStage } from '$lib/lyrics/stage-store.svelte';
	import type { StageDeck } from '$lib/lyrics/stage-store.svelte';
	import { anyDeckPlaying } from '$lib/rb/playing-gate';
	import {
		dispatchPerformanceCommand,
		runPerformanceCommandFromUi,
		type PairingSnapshot
	} from '$lib/rb/performance-ipc.svelte';
	import { rustCommandUnsupported } from '$lib/audio-engine/rust-mode.svelte';
	import { DECIDE_AFTER_MAX_S, DECIDE_AFTER_MIN_S, decisionLine } from '$lib/rb/auto-play-early';
	import { autoPlayDecision } from '$lib/rb/auto-play-early.svelte';
	import AutoPlayWhy from '$lib/components/rb/autoplay/AutoPlayWhy.svelte';
	import {
		autoPlayNextState,
		runLabel,
		runTitle,
		TRANSITION_INTENTS,
		type TransitionIntent
	} from '$lib/rb/auto-play-next.svelte';
	import {
		setAutoPlayEnabled,
		setAutoPlayEnforceOrder,
		setAutoPlayMaximizeReach,
		setBeatSyncMax,
		describeTwoDeckToggle,
		cycleUiSkin,
		uiPrefs
	} from '$lib/rb/prefs.svelte';
	import { describeAutoPlayMode } from '$lib/rb/autoplay-mode';
	import { SKIN_BUTTON_ICON_SVG, skinCycleTitle } from '$lib/rb/ui-skin';
	import { openSettings } from '$lib/settings/hotkeys';
	import { WHEEL_STEP, wheelAdjust } from '$lib/rb/wheel-adjust';
	import { audioOutputHealth } from '$lib/rb/audio-output-health.svelte';
	import { describeAudioOutputHealth } from '$lib/rb/audio-output-health-display';
	import { switchDeviceOutput } from '$lib/rb/device-output-probe-control';

	const outputHealthDisplay = $derived(describeAudioOutputHealth(audioOutputHealth.snapshot));
	const listViewBullets = builtExplainerBullets('list-view');
	const fxBullets = plannedExplainerBullets('fx');
	const FX_INERT_TITLE = plannedTitle('fx');
	const fxBuiltBullets = builtExplainerBullets('fx-panel');
	// BEATFX-14: with `fx.beat_rack` on the FX button opens the beat FX panel.
	const fxPanelAvailable = $derived(beatFxRackEnabled());
	let fxPanelOpen = $state(false);
	let fxPanelStyle = $state('');
	const twoDeck = $derived(describeTwoDeckToggle(uiPrefs.deck_layout));
	const fourWaveformBullets = builtExplainerBullets('4-waveform-view');
	const TWO_TRACK_AUTOPLAY_TITLE = builtTitle('autoplay-two-track');
	const scopeView1Bullets = builtExplainerBullets('scope-view-1');
	const scopeView2Bullets = builtExplainerBullets('scope-view-2');
	const linkBullets = [
		...plannedExplainerBullets('link'),
		'When built, tempo and phase align across laptops on the same network; this button joins or leaves that session.'
	];
	let switchOutputBusy = $state(false);

	async function handleSwitchOutput(): Promise<void> {
		if (switchOutputBusy || !outputHealthDisplay.switchOutputAvailable) return;
		if (
			!confirm(
				'Switch the macOS default output to another device and back? This is the same fix as choosing a different output in System Settings.'
			)
		) {
			return;
		}
		switchOutputBusy = true;
		try {
			await switchDeviceOutput();
		} finally {
			switchOutputBusy = false;
		}
	}
	import UserBauble from '$lib/components/UserBauble.svelte';
	import TopBarAccountCluster from './TopBarAccountCluster.svelte';
	import { cloudSyncChipState } from '$lib/rb/cloudsync-chip-state.svelte';
	import AppPostureChip from './AppPostureChip.svelte';
	import { describeLightingChip, lightingStatus } from '$lib/rb/lighting-status.svelte';
	import GigHelperMonitor from './GigHelperMonitor.svelte';
	import GigHelperPrompt from './GigHelperPrompt.svelte';
	import AnalysisSourceToggle from './AnalysisSourceToggle.svelte';
	import TopBarStatusChips from '$lib/components/rb/TopBarStatusChips.svelte';
	import CommandEntry from './CommandEntry.svelte';
	import { pairingUnavailableReason } from './CreatePairingSheet.svelte';
	import FeedbackWidget from './FeedbackWidget.svelte';
	import PerfMeters from './PerfMeters.svelte';
	import TrackInfoButton from './TrackInfoButton.svelte';
	import OjTopBarButton from './OjTopBarButton.svelte';
	import TrackInfoHost from './TrackInfoHost.svelte';
	import WaveQuickSettingsButton from './WaveQuickSettingsButton.svelte';
	import {
		builtExplainerBullets,
		builtTitle,
		plannedExplainerBullets,
		plannedTitle
	} from '$lib/rb/planned-explainers';
	import {
		FEATURE_ICON_ROWS,
		featureIconSingleClick,
		featureIconView,
		type FeatureIconId
	} from '$lib/rb/feature-icon-cluster.svelte';
	import { beatFxRackEnabled } from '$lib/rb/beat-fx-flag';
	import BeatFxPanel from './BeatFxPanel.svelte';
	import ControlExplainer from './deck/ControlExplainer.svelte';
	import { TOOLTIP_SKIM_ROW } from '$lib/ui/tooltip-timing';
	import StemsProgress from './StemsProgress.svelte';
	import FeedbackThumbs from './FeedbackThumbs.svelte';
	import TransitioningChip from './TransitioningChip.svelte';
	import JobsDrawer from '$lib/components/rb/JobsDrawer.svelte';
	import { jobsRefusal } from '$lib/api/capabilities.svelte';
	import { jobsDrawerToggleCommand, jobsStore } from '$lib/rb/jobs-store.svelte';
	import { jobsTooltipText } from '$lib/rb/jobs-tooltip';
	import { ojSidebar } from '$lib/assistant/oj-sidebar.svelte';
	import MidiPanelLoader from '$lib/components/rb/midi/MidiPanelLoader.svelte';
	import { maybeAutoEnableMidi } from '$lib/components/rb/midi/midi-ui-state.svelte';
	import { midiTakeoverGhost } from '$lib/rb/midi/takeover-ui.svelte';
	import RefreshAnalysisButton from './RefreshAnalysisButton.svelte';
	import MasterLevelMeter from './mixer/MasterLevelMeter.svelte';
	import MainOutputFaultBanner from './MainOutputFaultBanner.svelte';
	import {
		APP_MODES,
		LOCAL_STEMS_EXECUTOR_FLAG_ID,
		appModeForPath,
		modeFeatureEnabled
	} from '$lib/rb/app-mode';
	import ModeThumbnail from './ModeThumbnail.svelte';
	import { topbarSelectorNode } from './topbar-selector-node';
	import { applyAppModeSelection } from '$lib/rb/app-mode-select';
	import LevelsModal from './mixer/LevelsModal.svelte';
	import { levelsModal } from '$lib/rb/levels-modal.svelte';

	/** ENRICH-01: the route's enrich pill, rendered in flow in this row (a snippet, so this file adds no import). */
	const {
		enrich,
		linkControl
	}: {
		enrich?: Snippet;
		/** LINK-10/11: the route's live B2B LINK slot; handed the inert button and the panel-open callback. */
		linkControl?: Snippet<[Snippet<[string]>, (open: boolean) => void]>;
	} = $props();
	/** LINK-33: the LINK hover explainer hides while the B2B Link panel is open. */
	let linkPanelOpen = $state(false);

	/** Why the JOBS toggle is inert, or null when the daemon offers jobs. A
	 * different category from the planned-explainer catalogue: those describe
	 * a feature nobody has built, this one is built and simply not served by
	 * this daemon. Two different sentences, deliberately not merged. */
	const jobsUnavailable = $derived(jobsRefusal());

	const isPerformance = $derived($page.url.pathname.startsWith('/performance'));
	const lightingChip = $derived(
		lightingStatus.state ? describeLightingChip(lightingStatus.state) : null
	);
	$effect(() => (isPerformance ? lightingStatus.start() : undefined));

	let pairingOpen = $state(false);
	let pairingSnapshot = $state<PairingSnapshot | null>(null);
	// Disabled with the reason as its tooltip, never a failure after the click.
	const pairingBlocked = $derived(
		pairingUnavailableReason(
			DECK_IDS.map((deckId) => {
				const deck = getDeckState(deckId);
				return {
					deckId,
					loaded: deck.stable_id !== null,
					beatCount: deck.anlz?.beatgrid.beats.length ?? 0,
					stableId: deck.stable_id
				};
			}),
			uiPrefs.beat_sync_max
		)
	);
	/** The capture sheet loads on its first open, so it stays out of the
	 * /performance route's initial bundle (budget in scripts/bundle-budget.mjs). */
	let PairingSheet = $state<typeof import('./CreatePairingSheet.svelte').default | null>(null);
	let autoPlayMenuOpen = $state(false);
	let autoPlayWrapEl: HTMLSpanElement | undefined = $state();
	let autoPlayMenuStyle = $state('');
	let autoPlayMenuEl: HTMLDivElement | undefined = $state();
	// LYR-12: LYR's hover is a small menu (its explainer plus the Stage button),
	// not a native title, so it can hold a button and never doubles up.
	let lyrMenuOpen = $state(false);
	let lyrWrapEl: HTMLSpanElement | undefined = $state();
	let lyrMenuStyle = $state('');
	let lyrMenuEl: HTMLDivElement | undefined = $state();
	let modePickerEl: HTMLDetailsElement | undefined = $state();
	let modeMenuStyle = $state('');
	let modeMenuEl: HTMLDivElement | undefined = $state();
	// Pin 87d7dac0a9b8: the feature-icon strip is one button unless single-click
	// is on. Row 2 and row 3 hang under the top bar, so they are measured.
	let topBarRowEl: HTMLElement | undefined = $state();
	let featureIconsEl: HTMLDivElement | undefined = $state();
	let iconClusterEl: HTMLDivElement | undefined = $state();
	let featureMenuEl: HTMLDivElement | undefined = $state();
	let featureMenuOpen = $state(false);
	let featureMenuStyle = $state('');
	let featureExtraStyle = $state('visibility:hidden');

	const liveAppMode = APP_MODES.find((mode) => mode.id === 'performance');
	if (liveAppMode === undefined) {
		throw new Error('APP_MODES is missing the live /performance route');
	}

	const activeMode = $derived.by(() => {
		try {
			return appModeForPath($page.url.pathname, $page.url.search);
		} catch {
			return APP_MODES.find((mode) => mode.id === uiPrefs.app_mode) ?? liveAppMode;
		}
	});

	const modePickerTitle = $derived(`App mode picker - ${activeMode.label} is the current mode`);

	const stemsProgressLive = $derived(
		modeFeatureEnabled(liveAppMode.id, LOCAL_STEMS_EXECUTOR_FLAG_ID)
	);

	function _selectAppMode(modeId: (typeof APP_MODES)[number]['id']): void {
		applyAppModeSelection(modeId);
	}

	const autoPlayTitle: string = $derived.by(() => {
		const d = describeAutoPlayMode(uiPrefs);
		if (d.mode === 'off') return `${d.short} - ${d.detail}`;
		return `AutoPlay ON (${d.short}) - plans the handoff early; with no plan, the last ~16s loads onto a free/stopped deck. ${d.detail}`;
	});

	// The AutoPlay menu is the one explainer for both AutoPlay buttons, so their
	// status lines live in its header instead of on a second (title) tooltip.
	const autoPlayNextLine: string = $derived(
		autoPlayNextState.armed
			? `Next transition armed (${autoPlayNextState.phase}) - click >| to cancel`
			: 'Next transition (>|): plan one from the live position; with no plan, loop 16 bars before the end where the 4 beats before and after match, or exactly 16 bars out, duck LOW 30% once the incoming bass enters, cut at the approximate drop'
	);

	// Pin fc60002b81a8: ">|" split of the AutoPlay button, early next-track
	// transition trigger. Toggles arm/cancel through the same command path
	// as every other performance control (see auto-play-next.svelte.ts).
	function _toggleAutoPlayNext(): void {
		void runPerformanceCommandFromUi(
			autoPlayNextState.armed ? { type: 'auto_play_next_cancel' } : { type: 'auto_play_next_arm' }
		);
	}

	async function _placeAutoPlayMenu(): Promise<void> {
		if (!autoPlayWrapEl) return;
		const r = autoPlayWrapEl.getBoundingClientRect();
		await tick();
		const menuRect = autoPlayMenuEl?.getBoundingClientRect() ?? { width: 220, height: 120 };
		const box = clampToViewport(
			r.right,
			r.bottom + 6,
			{ width: menuRect.width, height: menuRect.height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		autoPlayMenuStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px`;
	}

	function _showAutoPlayMenu(): void {
		autoPlayMenuOpen = true;
		void _placeAutoPlayMenu();
	}

	function _hideAutoPlayMenu(e: FocusEvent | PointerEvent): void {
		const next = e instanceof FocusEvent ? e.relatedTarget : (e as PointerEvent).relatedTarget;
		if (next instanceof Node && autoPlayWrapEl?.contains(next)) return;
		// Fixed menu is outside the wrap - keep open when moving into it.
		if (next instanceof Element && next.closest?.('.ap-menu:not(.lyr-menu)')) return;
		autoPlayMenuOpen = false;
	}

	$effect(() => {
		if (!autoPlayMenuOpen) return;
		const el = autoPlayMenuEl;
		if (!el) return;
		const place = (): void => {
			void _placeAutoPlayMenu();
		};
		place();
		const ro = new ResizeObserver(place);
		ro.observe(el);
		window.addEventListener('resize', place);
		return () => {
			ro.disconnect();
			window.removeEventListener('resize', place);
		};
	});

	async function _placeLyrMenu(): Promise<void> {
		if (!lyrWrapEl) return;
		const r = lyrWrapEl.getBoundingClientRect();
		await tick();
		const menuRect = lyrMenuEl?.getBoundingClientRect() ?? { width: 220, height: 110 };
		const box = clampToViewport(
			r.left,
			r.bottom + 6,
			{ width: menuRect.width, height: menuRect.height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		lyrMenuStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px`;
	}

	function _showLyrMenu(): void {
		lyrMenuOpen = true;
		void _placeLyrMenu();
	}

	function _hideLyrMenu(e: FocusEvent | PointerEvent): void {
		const next = e.relatedTarget;
		if (next instanceof Node && lyrWrapEl?.contains(next)) return;
		// The fixed menu is a child of the wrap, but keep the guard explicit.
		if (next instanceof Element && next.closest?.('.lyr-menu')) return;
		lyrMenuOpen = false;
	}

	async function _placeModeMenu(): Promise<void> {
		if (!modePickerEl?.open) return;
		const rect = modePickerEl.getBoundingClientRect();
		await tick();
		const menuRect = modeMenuEl?.getBoundingClientRect() ?? { width: 220, height: 180 };
		const box = clampToViewport(
			rect.left,
			rect.bottom + 5,
			{ width: menuRect.width, height: menuRect.height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		modeMenuStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px`;
	}

	function _featurePressed(id: FeatureIconId): boolean {
		if (id === '2-deck') return twoDeck.pressed;
		const view = featureIconView(id);
		if (view) return uiPrefs.perf_view === view;
		if (id === 'fx') return fxPanelOpen;
		return false;
	}

	function _toggleFeature(id: FeatureIconId): void {
		if (id === '2-deck') {
			void runPerformanceCommandFromUi({
				type: 'set_deck_layout',
				layout: twoDeck.next === 'less' ? 'two-deck' : 'four-deck'
			});
			return;
		}
		const view = featureIconView(id);
		if (view) {
			void runPerformanceCommandFromUi({ type: 'set_perf_view', view });
		}
		if (id === 'fx') _toggleFxPanel();
	}

	function _toggleFxPanel(): void {
		const rect = iconClusterEl?.getBoundingClientRect();
		if (rect) fxPanelStyle = `left:${Math.round(rect.left)}px;top:${Math.round(rect.bottom + 5)}px`;
		fxPanelOpen = !fxPanelOpen;
	}

	function _placeFeatureExtra(): void {
		const anchor = iconClusterEl;
		if (!anchor) return;
		const rect = anchor.getBoundingClientRect();
		featureExtraStyle = `left:${Math.round(rect.left)}px;top:${Math.round(rect.bottom + 1)}px;visibility:visible`;
	}

	async function _placeFeatureMenu(): Promise<void> {
		const anchor = iconClusterEl;
		if (!anchor) return;
		await tick();
		// Closed while the tick ran: there is no menu to place.
		if (!featureMenuOpen || featureIconSingleClick()) return;
		const rect = anchor.getBoundingClientRect();
		const extra = featureIconsEl?.querySelector('.icon-cluster-extra')?.getBoundingClientRect();
		const top = extra && extra.height > 0 ? extra.bottom + 4 : rect.bottom + 4;
		// The menu renders while featureMenuOpen, so after tick() it must be bound (Sol P1, PR #6228).
		if (!featureMenuEl) throw new Error('feature menu: the open menu has no element to measure');
		const menuRect = featureMenuEl.getBoundingClientRect();
		const box = clampToViewport(
			rect.left,
			top,
			{ width: menuRect.width, height: menuRect.height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		featureMenuStyle = `left:${Math.round(box.x)}px;top:${Math.round(box.y)}px`;
	}

	function _openFeatureMenuFromCluster(): void {
		if (featureIconSingleClick()) return;
		featureMenuOpen = !featureMenuOpen;
		if (featureMenuOpen) void _placeFeatureMenu();
	}

	function _onFeatureClusterKey(event: KeyboardEvent): void {
		if (featureIconSingleClick()) return;
		if (event.key !== 'Enter' && event.key !== ' ') return;
		event.preventDefault();
		_openFeatureMenuFromCluster();
	}

	function _dismissFeatureMenuOnOutsidePointer(e: PointerEvent): void {
		const target = e.target;
		if (!(target instanceof Node && featureIconsEl?.contains(target))) featureMenuOpen = false;
	}

	function _dismissFeatureMenuOnEscape(e: KeyboardEvent): void {
		if (!featureMenuOpen || e.key !== 'Escape') return;
		featureMenuOpen = false;
		iconClusterEl?.focus();
	}

	// The feature menu listens only while it is open, so the mode menu's
	// window handlers stay as they were.
	$effect(() => {
		if (!featureMenuOpen) return;
		window.addEventListener('pointerdown', _dismissFeatureMenuOnOutsidePointer);
		window.addEventListener('keydown', _dismissFeatureMenuOnEscape);
		return () => {
			window.removeEventListener('pointerdown', _dismissFeatureMenuOnOutsidePointer);
			window.removeEventListener('keydown', _dismissFeatureMenuOnEscape);
		};
	});

	function _dismissModeMenuOnOutsidePointer(e: PointerEvent): void {
		if (!modePickerEl?.open) return;
		if (e.target instanceof Node && modePickerEl.contains(e.target)) return;
		modePickerEl.open = false;
	}

	function _dismissModeMenuOnEscape(e: KeyboardEvent): void {
		if (e.key !== 'Escape' || !modePickerEl?.open) return;
		modePickerEl.open = false;
	}

	$effect(() => {
		if (featureIconSingleClick()) featureMenuOpen = false;
		const el = iconClusterEl;
		const row = topBarRowEl;
		if (!el) return;
		const place = (): void => {
			_placeFeatureExtra();
			if (featureMenuOpen) void _placeFeatureMenu();
		};
		place();
		const ro = new ResizeObserver(place);
		ro.observe(el);
		let mo: MutationObserver | undefined;
		if (row) {
			ro.observe(row);
			const watchChildren = (): void => {
				for (const child of Array.from(row.children)) ro.observe(child);
			};
			watchChildren();
			mo = new MutationObserver(() => {
				watchChildren();
				place();
			});
			mo.observe(row, { childList: true });
		}
		window.addEventListener('resize', place);
		return () => {
			ro.disconnect();
			mo?.disconnect();
			window.removeEventListener('resize', place);
		};
	});

	/** Native `toggle` on `<details>` is wired with a `use:` action; Svelte 5
	 * does not accept `ontoggle` as a template handler on this element. */
	function modePickerToggle(node: HTMLDetailsElement): { destroy: () => void } {
		const onToggle = (): void => {
			void _placeModeMenu();
		};
		node.addEventListener('toggle', onToggle);
		return {
			destroy: () => {
				node.removeEventListener('toggle', onToggle);
			}
		};
	}

	/** 4-waveform view icon geometry: 4 stacked jagged polylines (one per
	 * deck row) so the glyph reads as 4 waveforms, not a dotted grid. */
	const WAVE_ICON_XS: number[] = [1, 3, 5, 7, 9, 11, 13];
	const WAVE_ICON_ROWS: { cy: number; offsets: number[] }[] = [
		{ cy: 1.6, offsets: [0.3, -0.9, 0.6, -0.4, 0.9, -0.2, 0.4] },
		{ cy: 4.4, offsets: [-0.5, 0.9, -0.9, 0.5, -0.3, 0.8, -0.6] },
		{ cy: 7.2, offsets: [0.6, -0.3, 0.9, -0.7, 0.3, -0.9, 0.5] },
		{ cy: 10, offsets: [-0.3, 0.5, -0.7, 0.3, -0.6, 0.4, -0.2] }
	];

	function _waveIconPoints(row: { cy: number; offsets: number[] }): string {
		return WAVE_ICON_XS.map((x, i) => `${x},${row.cy + row.offsets[i]}`).join(' ');
	}

	/** Settings gear: the industry-standard cog outline (Lucide "settings",
	 * ISC licence). The earlier 8 square teeth read as a sun at 12px. */
	const SETTINGS_GEAR_PATH =
		'M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z';

	let clock = $state(_formatClock(new Date()));
	let masterDragging = false;

	// Relayed up from TopBarAccountCluster's bindable rather than importing
	// `auth` directly here, which is what keeps this file's own import
	// fan-out inside the quality ratchet (CHROME-05/06).
	let signedIn = $state(false);
	// The bauble's account menu, relayed so the account explainer hides while it is open.
	let baubleMenuOpen = $state(false);

	const showClock = $derived(signedIn || cloudSyncChipState.value !== 'off');

	// Re-run the access request on load IFF the user opted in before (persisted
	// choice). Goes through requestMidiAccess() - the single init trigger that
	// also registers device maps + attaches the glue - so the invariant holds.
	onMount(() => {
		void maybeAutoEnableMidi();
	});

	$effect(() => {
		const id = setInterval(() => {
			clock = _formatClock(new Date());
		}, 1000);
		return () => clearInterval(id);
	});

	function _formatClock(d: Date): string {
		return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
	}

	function _clamp01(v: number): number {
		return Math.min(1, Math.max(0, v));
	}

	function _setMaster(value: number): void {
		void runPerformanceCommandFromUi({ type: 'master_volume', value });
	}

	async function _openPairing(): Promise<void> {
		PairingSheet ??= (await import('./CreatePairingSheet.svelte')).default;
		const state = await dispatchPerformanceCommand({ type: 'pairing_snapshot_open' });
		if (state.pairing_snapshot === null) throw new Error('pairing snapshot was not captured');
		pairingSnapshot = state.pairing_snapshot;
		pairingOpen = true;
	}

	function _masterFromEvent(e: PointerEvent): number {
		const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
		return _clamp01((e.clientX - rect.left) / rect.width);
	}

	function handleMasterDown(e: PointerEvent): void {
		masterDragging = true;
		(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
		_setMaster(_masterFromEvent(e));
	}

	function handleMasterMove(e: PointerEvent): void {
		if (!masterDragging) return;
		_setMaster(_masterFromEvent(e));
	}

	function handleMasterUp(e: PointerEvent): void {
		if (!masterDragging) return;
		masterDragging = false;
		(e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
	}

	function handleMasterKeyDown(e: KeyboardEvent): void {
		if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
			e.preventDefault();
			_setMaster(_clamp01(mixerState.master + 0.02));
		} else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
			e.preventDefault();
			_setMaster(_clamp01(mixerState.master - 0.02));
		}
	}

	// TopBar is mounted for the whole /performance session, so the master
	// meter's RAF loop must not run unconditionally from route mount - it
	// stops the instant nothing is playing, same gate as
	// armAudioContextWatchdog's arm predicate (anyDeckPlaying is the one
	// shared source of truth for "is this session live").
	const masterMeterActive = $derived(anyDeckPlaying());
	const masterTakeoverGhost = $derived(midiTakeoverGhost('mixer:global:master'));

	/** Stage overlay target: first playing/audible loaded deck, else first loaded deck. */
	const stageTarget = $derived.by((): { deck: StageDeck; stableId: string } | null => {
		for (const deck of DECK_IDS) {
			const st = getDeckState(deck);
			if (st.stable_id !== null && (st.playing || st.audible)) {
				return { deck: deck as StageDeck, stableId: st.stable_id };
			}
		}
		for (const deck of DECK_IDS) {
			const st = getDeckState(deck);
			if (st.stable_id !== null) {
				return { deck: deck as StageDeck, stableId: st.stable_id };
			}
		}
		return null;
	});

	const lyrTitle = $derived(
		uiPrefs.lyrics_global
			? 'Lyric overlays ON - click LYR to hide waveform word lanes, deck lyric lines and scrub-hover words everywhere (per-surface toggles keep their state)'
			: 'Lyric overlays OFF globally - click LYR to restore them (library Lyrics column is unaffected; it has its own setting)'
	);

	const stageTitle = $derived(
		stageTarget === null
			? 'Stage - load a track onto a deck first'
			: `Open full-screen karaoke stage for deck ${stageTarget.deck}`
	);

	function _openStageFromTopBar(): void {
		if (stageTarget === null) return;
		openStage(stageTarget.stableId, stageTarget.deck);
	}
</script>

<svelte:window
	onpointerdown={_dismissModeMenuOnOutsidePointer}
	onkeydown={_dismissModeMenuOnEscape}
/>

<header
	data-app-topbar
	class="rb-topbar rb-panel"
	class:less-view={uiPrefs.deck_layout === 'less'}
	class:view-chosen={uiPrefs.perf_view !== 'waveform'}
	class:single-click={featureIconSingleClick()}
	class:pads-off={!uiPrefs.show_pads}
	bind:this={topBarRowEl}
>
	<!-- top-left: the four-mode selector (PERFMODE-16136), then the PARITY-02
	     rbx-vs-own analysis source A/B toggle (issue #1002, reads SRC). -->
	<details
		class="mode-picker"
		bind:this={modePickerEl}
		use:modePickerToggle
		use:topbarSelectorNode={{ name: 'mode', disabled: false }}
	>
		<summary class="mode-dd" aria-label="Choose app mode" title={modePickerTitle}>
			<span class="mode-caption">Mode</span>
			{activeMode.label.toUpperCase()}
			<svg width="7" height="5" viewBox="0 0 7 5" aria-hidden="true">
				<path d="M0.5 1 L3.5 4 L6.5 1" fill="none" stroke="currentColor" stroke-width="1.2" />
			</svg>
		</summary>
		<div class="mode-menu" bind:this={modeMenuEl} style={modeMenuStyle} aria-label="App modes">
			<p class="mode-menu-heading">Choose app mode</p>
			{#each APP_MODES as mode (mode.id)}
				<a
					class="mode-card"
					data-testid="mode-card"
					href={mode.href}
					aria-current={mode.id === activeMode.id ? 'page' : undefined}
					onclick={() => _selectAppMode(mode.id)}
				>
					<ModeThumbnail iconId={mode.iconId} />
					<span class="mode-copy">
						<strong>{mode.label}</strong>
						<span class="mode-gain" data-testid="mode-gain">{mode.gain}</span>
						<span class="mode-lose" data-testid="mode-lose">{mode.lose}</span>
					</span>
				</a>
			{/each}
		</div>
	</details>
	<AnalysisSourceToggle />

	<!-- The meters are a dev readout off the initial load: their component and
	     its own helpers load in a chunk of their own, after the shell paints. -->
	{#await import('./PerfMeters.svelte') then loaded}
		{@const PerfMeters = loaded.default}
		<PerfMeters />
	{:catch}
		<!-- A failed chunk load (stale deploy, transient asset error) costs the meters only, never the header. -->
		<span
			class="perf-meters-unavailable"
			title="The performance meters did not load. Reload the app to try again.">meters off</span
		>
	{/await}

	<!-- Stems separation, aggregate and live off jobs.updated. Renders nothing
	     while no stems job is active, so it costs no space the rest of the
	     time; clicking it opens the JOBS drawer for the per-job detail. -->
	{#if stemsProgressLive}
		<StemsProgress />
	{/if}

	<AppPostureChip showRecordControl={$page.url.pathname.startsWith('/performance')} />
	{#if isPerformance && lightingChip}
		<span
			class="lighting-chip lighting-{lightingChip.state}"
			data-testid="lighting-status-chip"
			data-state={lightingChip.state}
			title={lightingChip.title}>{lightingChip.label}</span
		>
	{/if}
	<GigHelperMonitor />
	<GigHelperPrompt />

	<!-- Pin 87d7dac0a9b8: one button for the strip unless Settings turns on
	     single click. Core icons stay in the top bar. Scope, then the phase
	     meter, are the next two rows until real priorities are chosen. -->
	<div
		class="feature-icons"
		class:single-click={featureIconSingleClick()}
		bind:this={featureIconsEl}
	>
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<div
			class="icon-cluster"
			role={featureIconSingleClick() ? 'group' : 'button'}
			tabindex={featureIconSingleClick() ? undefined : 0}
			aria-label="Feature components"
			aria-expanded={featureIconSingleClick() ? undefined : featureMenuOpen}
			onclick={_openFeatureMenuFromCluster}
			onkeydown={_onFeatureClusterKey}
			bind:this={iconClusterEl}
			use:topbarSelectorNode={{ name: 'layout', disabled: false }}
		>
			<!-- list-view icon with dropdown caret -->
			<ControlExplainer title="List view" bullets={listViewBullets} tooltip={TOOLTIP_SKIM_ROW}>
				<button
					type="button"
					class="tb-icon tb-view"
					class:active={uiPrefs.perf_view === 'list'}
					aria-label="list view"
					aria-pressed={uiPrefs.perf_view === 'list'}
					data-testid="perf-view-list"
					inert={!featureIconSingleClick()}
					onclick={() => void runPerformanceCommandFromUi({ type: 'set_perf_view', view: 'list' })}
				>
					<svg width="16" height="12" viewBox="0 0 16 12" aria-hidden="true">
						<rect x="1" y="1.5" width="9" height="1.6" fill="currentColor" />
						<rect x="1" y="5.2" width="9" height="1.6" fill="currentColor" />
						<rect x="1" y="8.9" width="9" height="1.6" fill="currentColor" />
						<path
							d="M11.5 5 L13.5 7 L15.5 5"
							fill="none"
							stroke="currentColor"
							stroke-width="1.1"
						/>
					</svg>
				</button>
			</ControlExplainer>
			<!-- FX panel toggle: the planned control until `fx.beat_rack` is on -->
			{#if fxPanelAvailable}
				<ControlExplainer title="FX panel" bullets={fxBuiltBullets} demo="fx" tooltip={TOOLTIP_SKIM_ROW}>
					<button
						type="button"
						class="tb-icon fx"
						class:on={fxPanelOpen}
						aria-pressed={fxPanelOpen}
						inert={!featureIconSingleClick()}
						aria-label="FX panel"
						onclick={_toggleFxPanel}>FX</button>
				</ControlExplainer>
			{:else}
				<ControlExplainer title="FX panel" bullets={fxBullets} demo="fx" tooltip={TOOLTIP_SKIM_ROW}>
					<button
						type="button"
						class="tb-icon fx rb-inert"
						disabled
						aria-disabled="true"
						inert={!featureIconSingleClick()}
						aria-label="FX panel">FX</button
					>
				</ControlExplainer>
			{/if}
			<!-- Split view and grid view are unbuilt: HIDDEN for V1 rather than shown
			     disabled (JIK, Thu 1 Oct 2026). Their planned-explainers entries stay
			     so the copy is ready when they are built. -->
			<!-- 2up icon: a real toggle between the 2-deck (LESS) and 4-deck (MORE)
			     layouts, via the same setDeckLayoutMode path Cmd/Ctrl+2 and
			     Cmd/Ctrl+4 use (deck-layout-hotkeys.ts) - see two-deck-toggle.ts.
			     In the one-button strip it is inert (no tab stop, no accessibility node); the menu
			     (or single-click mode) still reaches setDeckLayoutMode. -->
			<ControlExplainer
				title="2-deck view"
				bullets={[twoDeck.title]}
				demo="2-deck-view"
				tooltip={TOOLTIP_SKIM_ROW}
			>
				<button
					type="button"
					class="tb-icon tb-deck-layout"
					class:active={twoDeck.pressed}
					aria-label="2 deck view"
					aria-pressed={twoDeck.pressed}
					aria-keyshortcuts="\ Meta+2 Control+2 Meta+4 Control+4"
					onclick={(event) => {
						event.stopPropagation();
						void runPerformanceCommandFromUi({
				type: 'set_deck_layout',
				layout: twoDeck.next === 'less' ? 'two-deck' : 'four-deck'
			});
					}}
				>
					<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
						<rect x="1" y="2" width="4.4" height="8" fill="none" stroke="currentColor" />
						<rect x="6.6" y="2" width="4.4" height="8" fill="none" stroke="currentColor" />
					</svg>
				</button>
			</ControlExplainer>
			<!-- 4-waveform icon: starts on (the layout the bar already paints
			     active). Four stacked jagged polylines - must NOT read as a
			     plain list glyph or a dotted grid (SCREENSHOT-SPEC 1). -->
			<ControlExplainer
				title="4-waveform view"
				bullets={fourWaveformBullets}
				tooltip={TOOLTIP_SKIM_ROW}
			>
				<button
					type="button"
					class="tb-icon tb-view"
					class:active={uiPrefs.perf_view === 'waveform'}
					aria-label="4 waveform view"
					aria-pressed={uiPrefs.perf_view === 'waveform'}
					data-testid="perf-view-waveform"
					inert={!featureIconSingleClick()}
					onclick={() =>
						void runPerformanceCommandFromUi({ type: 'set_perf_view', view: 'waveform' })}
				>
					<svg width="14" height="12" viewBox="0 0 14 12" aria-hidden="true">
						{#each WAVE_ICON_ROWS as row (row.cy)}
							<polyline
								points={_waveIconPoints(row)}
								fill="none"
								stroke="currentColor"
								stroke-width="0.9"
								stroke-linecap="round"
								stroke-linejoin="round"
							/>
						{/each}
					</svg>
				</button>
			</ControlExplainer>
		</div>
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<!-- svelte-ignore a11y_click_events_have_key_events -->
		<div class="icon-cluster-extra" style={featureExtraStyle} onclick={_openFeatureMenuFromCluster}>
			<div class="icon-row" data-feature-row="2">
				<ControlExplainer
					title="Phase scope"
					bullets={scopeView1Bullets}
					tooltip={TOOLTIP_SKIM_ROW}
				>
					<button
						type="button"
						class="tb-icon tb-view"
						class:active={uiPrefs.perf_view === 'phase-scope'}
						aria-label="phase scope view"
						aria-pressed={uiPrefs.perf_view === 'phase-scope'}
						data-testid="perf-view-phase-scope"
						inert={!featureIconSingleClick()}
						onclick={() =>
							void runPerformanceCommandFromUi({ type: 'set_perf_view', view: 'phase-scope' })}
					>
						<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
							<circle cx="6" cy="6" r="4.6" fill="none" stroke="currentColor" />
							<circle cx="6" cy="6" r="1.4" fill="currentColor" />
						</svg>
					</button>
				</ControlExplainer>
			</div>
			<div class="icon-row" data-feature-row="3">
				<ControlExplainer
					title="Phase meter"
					bullets={scopeView2Bullets}
					tooltip={TOOLTIP_SKIM_ROW}
				>
					<button
						type="button"
						class="tb-icon tb-view"
						class:active={uiPrefs.perf_view === 'phase-meter'}
						aria-label="phase meter view"
						aria-pressed={uiPrefs.perf_view === 'phase-meter'}
						data-testid="perf-view-phase-meter"
						inert={!featureIconSingleClick()}
						onclick={() =>
							void runPerformanceCommandFromUi({ type: 'set_perf_view', view: 'phase-meter' })}
					>
						<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
							<circle cx="6" cy="6" r="4.6" fill="none" stroke="currentColor" />
							<path
								d="M6 1.4 A4.6 4.6 0 0 1 10.6 6"
								fill="none"
								stroke="currentColor"
								stroke-width="1.6"
							/>
						</svg>
					</button>
				</ControlExplainer>
			</div>
		</div>
		{#if featureMenuOpen && !featureIconSingleClick()}
			<div
				class="feature-menu"
				style={featureMenuStyle}
				bind:this={featureMenuEl}
				aria-label="Feature components"
			>
				<p class="feature-menu-heading">Components</p>
				{#each FEATURE_ICON_ROWS as row (row.row)}
					<div class="feature-menu-row">
						<span class="feature-menu-rowlabel">{row.label}</span>
						{#each row.icons as icon (icon.id)}
							<button
								type="button"
								class="feature-toggle"
								class:on={_featurePressed(icon.id)}
								aria-pressed={_featurePressed(icon.id)}
								disabled={icon.id === 'fx' && !fxPanelAvailable}
								title={icon.id === 'fx' && !fxPanelAvailable ? FX_INERT_TITLE : undefined}
								onclick={(event) => {
									event.stopPropagation();
									_toggleFeature(icon.id);
								}}>{icon.short}</button
							>
						{/each}
					</div>
				{/each}
				<p class="feature-menu-note">
					Core stays on the top row. More components fill row 2, then row 3.
				</p>
			</div>
		{/if}
		{#if fxPanelOpen && fxPanelAvailable}
			<BeatFxPanel style={fxPanelStyle} onclose={() => (fxPanelOpen = false)} />
		{/if}
	</div>

	<!-- ENRICH-01: the enrich pill (passed in by the route as `enrich`), IN
	     FLOW so it takes its own room and can never sit over a control
	     (issue #5748: the old fixed bottom-right card covered the library
	     toolbar, headers and deck 4). Its expanded card floats below it only
	     after a click. -->
	{@render enrich?.()}

	<!-- center-left: LINK, given clear room from the left icon cluster so it
	     reads as centre-left rather than butted against the left group
	     (SCREENSHOT-SPEC 1). -->
	<div class="spacer-left"></div>

	{#snippet inertLink(reason: string)}
		<button type="button" class="link-btn rb-inert" aria-disabled="true" aria-label="LINK" title={reason}
			>LINK</button
		>
	{/snippet}
	<!-- LINK-33: the explainer stays off while the B2B Link panel is open (the panel renders
	     inside this wrapper, so hovering it would re-open the explainer over it). -->
	<ControlExplainer title="LINK" bullets={linkBullets} demo="link" tooltip={TOOLTIP_SKIM_ROW} disabled={linkPanelOpen}>
		{#if linkControl}{@render linkControl(inertLink, (open) => (linkPanelOpen = open))}{:else}{@render inertLink('LINK is off on this page')}{/if}
	</ControlExplainer>

	<div class="spacer"></div>

	<!-- review/feedback widget: chevron + comment pin on the LEFT-hand side of
	     the feedback thumbs (FB-07, superseding the right-hand placement shipped in
	     #523); REAL -> /api/v1/feedback, inert when the daemon does not serve
	     it (FB-01..FB-04). Both this and the thumbs are absolutely
	     centred, so DOM order does not place them - the .fb-cluster anchor
	     does. It reads first here so focus and screen-reader order match what
	     is on screen. -->
	<FeedbackWidget />

	<!-- dead-center feedback thumbs (PREF-02). The vibe meter that sat between
	     them was removed, R10, Wed 7 Oct 2026. First-open panel placement:
	     data-feedback-thumbs-anchor on FeedbackThumbs. -->
	<div
		class="thumbs-slot topbar-slot-thumbs"
		use:topbarSelectorNode={{ name: 'thumbs', disabled: false }}
	>
		<FeedbackThumbs />
	</div>

	<TransitioningChip />

	<!-- right cluster -->
	<button
		type="button"
		class="bsm-toggle topbar-slot-pairing"
		aria-label="Create pairing"
		title={pairingBlocked ?? 'Create pairing from two decks'}
		disabled={pairingBlocked !== null}
		use:topbarSelectorNode={{ name: 'pairing', disabled: pairingBlocked !== null }}
		onclick={() => void _openPairing()}
	>
		<span class="pair-long">Create pairing</span><span class="pair-short" aria-hidden="true"
			>Pair</span
		>
	</button>

	<button
		type="button"
		class="bsm-toggle topbar-slot-bsm"
		class:on={uiPrefs.beat_sync_max}
		aria-pressed={uiPrefs.beat_sync_max}
		title={uiPrefs.beat_sync_max
			? 'BeatSyncMax ON - Beat Sync is on for every loaded deck and each new load; downbeats stay BAR-locked on every seek. A deck SYNC press still turns that deck off until its next load'
			: 'BeatSyncMax OFF - turning it on turns Beat Sync on for every loaded deck. Turning it off leaves each deck synced or not, as it is'}
		use:topbarSelectorNode={{ name: 'beat-sync-max', disabled: false }}
		onclick={() => setBeatSyncMax(!uiPrefs.beat_sync_max)}
	>
		BeatSyncMax
	</button>

	<!-- LYR-12 (W40): LYR's one explainer is this hover menu, which also holds
	     the Stage button that used to be its own top-bar slot. -->
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<span
		class="lyr-wrap topbar-slot-lyr-wrap"
		data-custom-tip=""
		bind:this={lyrWrapEl}
		onpointerenter={_showLyrMenu}
		onpointerleave={_hideLyrMenu}
		onfocusin={_showLyrMenu}
		onfocusout={_hideLyrMenu}
	>
		<button
			type="button"
			class="bsm-toggle topbar-slot-lyr"
			class:on={uiPrefs.lyrics_global}
			aria-pressed={uiPrefs.lyrics_global}
			aria-describedby="lyr-menu-status"
			use:topbarSelectorNode={{ name: 'lyrics', disabled: false }}
			onclick={() =>
				void runPerformanceCommandFromUi({ type: 'set_lyrics_global', enabled: !uiPrefs.lyrics_global })}
		>
			LYR
		</button>
		{#if lyrMenuOpen}
			<div
				class="ap-menu lyr-menu"
				data-hover-card=""
				data-testid="lyr-menu"
				bind:this={lyrMenuEl}
				style={lyrMenuStyle}
				role="dialog"
				aria-label="Lyrics options"
			>
				<p class="ap-head">Lyrics</p>
				<p class="ap-status" id="lyr-menu-status" data-testid="lyr-menu-status">{lyrTitle}</p>
				<div class="lyr-stage-row">
					<button
						type="button"
						class="bsm-toggle lyr-menu-stage"
						data-testid="lyr-menu-stage"
						disabled={stageTarget === null}
						aria-label="Open karaoke stage"
						aria-describedby="lyr-menu-stage-status"
						onclick={_openStageFromTopBar}
					>
						Stage
					</button>
					<p class="ap-status" id="lyr-menu-stage-status" data-testid="lyr-menu-stage-status">
						{stageTitle}
					</p>
				</div>
			</div>
		{/if}
	</span>
	<span
		class="lyrics-compact-chip topbar-slot-lyr-compact"
		title="Waveform word lane hidden at this viewport height - LYR preference stays on; hover LYR for the full-screen Stage"
		aria-label="Waveform lyrics compact - word lane hidden at this height"
	>
		WF hidden
	</span>

	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<span
		class="ap-wrap topbar-slot-autoplay"
		class:on={uiPrefs.auto_play_enabled || autoPlayNextState.armed}
		data-custom-tip=""
		bind:this={autoPlayWrapEl}
		use:topbarSelectorNode={{ name: 'autoplay', disabled: false }}
		onpointerenter={_showAutoPlayMenu}
		onpointerleave={_hideAutoPlayMenu}
		onfocusin={_showAutoPlayMenu}
		onfocusout={_hideAutoPlayMenu}
	>
		<button
			type="button"
			class="bsm-toggle"
			class:on={uiPrefs.auto_play_enabled}
			aria-pressed={uiPrefs.auto_play_enabled}
			aria-describedby="ap-menu-status"
			onclick={() => setAutoPlayEnabled(!uiPrefs.auto_play_enabled)}
		>
			AutoPlay
		</button>
		<button
			type="button"
			class="bsm-toggle ap-next-btn"
			data-rust-command="auto_play_next_arm"
			class:on={uiPrefs.auto_play_enabled || autoPlayNextState.armed}
			aria-pressed={autoPlayNextState.armed}
			aria-label="Next transition"
			aria-describedby="ap-menu-next"
			onclick={_toggleAutoPlayNext}
		>
			&gt;|
		</button>
		{#if autoPlayNextState.phase === 'planning'}
			<span class="ap-next-path" data-testid="ap-next-path">planning</span>
		{:else if autoPlayNextState.run !== null}
			<span class="ap-next-path" data-testid="ap-next-path">{runLabel(autoPlayNextState.run)}</span>
		{/if}
		{#if autoPlayMenuOpen}
			<!-- svelte-ignore a11y_no_static_element_interactions -->
			<div
				class="ap-menu"
				data-hover-card=""
				bind:this={autoPlayMenuEl}
				style={autoPlayMenuStyle}
				role="dialog"
				aria-label="AutoPlay options"
				onpointerenter={_showAutoPlayMenu}
				onpointerleave={() => (autoPlayMenuOpen = false)}
			>
				<p class="ap-head">AutoPlay</p>
				<p class="ap-status" id="ap-menu-status" data-testid="ap-menu-status">{autoPlayTitle}</p>
				<p class="ap-status" id="ap-menu-next" data-testid="ap-menu-next">{autoPlayNextLine}</p>
				{#if autoPlayNextState.run !== null}
					<p class="ap-status" data-testid="ap-next-run">{runTitle(autoPlayNextState.run)}</p>
				{/if}
				<p class="ap-status" data-testid="ap-decision">
					{decisionLine(autoPlayDecision, uiPrefs.auto_play_early_planning)}
				</p>
				<AutoPlayWhy />
				<label
					class="ap-row"
					title="Decide the next transition early and plan it. Off: AutoPlay hands off in the last ~16 s only."
				>
					<input
						type="checkbox"
						data-testid="ap-early"
						checked={uiPrefs.auto_play_early_planning}
						onchange={async (e) => {
							const input = e.currentTarget as HTMLInputElement;
							const result = await runPerformanceCommandFromUi({
								type: 'auto_play_early',
								enabled: input.checked
							});
							if (!result.ok) input.checked = uiPrefs.auto_play_early_planning;
						}}
					/>
					<span>Plan the handoff early</span>
				</label>
				<label
					class="ap-row"
					title="Soft target: seconds of the master before AutoPlay looks for a mix-out point. Short tracks decide earlier."
				>
					Decide after (s)
					<input
						type="number"
						data-testid="ap-decide-after"
						min={DECIDE_AFTER_MIN_S}
						max={DECIDE_AFTER_MAX_S}
						step="15"
						value={uiPrefs.auto_play_decide_after_s}
						disabled={!uiPrefs.auto_play_early_planning}
						onchange={async (e) => {
							const input = e.currentTarget as HTMLInputElement;
							const result = await runPerformanceCommandFromUi({
								type: 'auto_play_early',
								decide_after_s: input.valueAsNumber
							});
							if (!result.ok) input.value = String(uiPrefs.auto_play_decide_after_s);
						}}
					/>
				</label>
				<button
					type="button"
					class="ap-row"
					data-testid="ap-decide-now"
					title={rustCommandUnsupported('auto_play_decide_now')
						? 'Not available with the Rust engine yet: it does not run planned transitions'
						: 'Pick the next track and plan the transition now, from the next good mix-out point'}
					disabled={!uiPrefs.auto_play_enabled ||
						!uiPrefs.auto_play_early_planning ||
						autoPlayDecision.phase === 'running' ||
						rustCommandUnsupported('auto_play_decide_now')}
					onclick={() => void runPerformanceCommandFromUi({ type: 'auto_play_decide_now' })}
					>Decide now</button
				>
				<label
					class="ap-row"
					title="What the next planned transition aims for: the planner tries this intent's styles first"
				>
					Intent
					<select
						data-testid="ap-next-intent"
						value={autoPlayNextState.intent}
						onchange={async (event) => {
							const select = event.currentTarget as HTMLSelectElement;
							const result = await runPerformanceCommandFromUi({
								type: 'auto_play_next_intent',
								intent: select.value as TransitionIntent
							});
							if (!result.ok) select.value = autoPlayNextState.intent;
						}}
					>
						{#each TRANSITION_INTENTS as intent (intent)}
							<option value={intent}>{intent}</option>
						{/each}
					</select>
				</label>
				<label class="ap-row">
					<input
						type="checkbox"
						checked={uiPrefs.auto_play_enforce_order}
						onchange={(e) => setAutoPlayEnforceOrder((e.currentTarget as HTMLInputElement).checked)}
					/>
					<span>Enforce play order</span>
				</label>
				<label class="ap-row">
					<input
						type="checkbox"
						checked={uiPrefs.auto_play_maximize_reach}
						disabled={uiPrefs.auto_play_enforce_order}
						onchange={(e) =>
							setAutoPlayMaximizeReach((e.currentTarget as HTMLInputElement).checked)}
					/>
					<span>Maximize reach (avoid stranding)</span>
				</label>
				<!-- TOPVIEW-06: two-track AutoPlay keeps the set on decks 1 and 2. -->
				<label class="ap-row" title={TWO_TRACK_AUTOPLAY_TITLE}>
					<input
						type="checkbox"
						data-testid="ap-two-track"
						checked={uiPrefs.auto_play_two_deck}
						onchange={async (e) => {
							const input = e.currentTarget as HTMLInputElement;
							const result = await runPerformanceCommandFromUi({
								type: 'auto_play_two_track',
								enabled: input.checked
							});
							// A refused command (lifecycle lock) leaves the pref as it was:
							// put the box back so it never shows a mode AutoPlay is not in.
							if (!result.ok) input.checked = uiPrefs.auto_play_two_deck;
						}}
					/>
					<span>Two-track AutoPlay (decks 1 and 2 only)</span>
				</label>
				<p class="ap-hint">
					Off enforce: key +-1 + Beat Sync BPM. Maximize reach (default on) prefers fewer-outward
					twins so later tracks stay playable. Enforce order: next row after current (ignores
					maximize reach).
				</p>
			</div>
		{/if}
	</span>

	<!-- TOPVIEW-04: PAD shows or hides every deck's hot-cue pad bank. -->
	<button
		type="button"
		class="bsm-toggle topbar-slot-pad"
		class:on={uiPrefs.show_pads}
		aria-pressed={uiPrefs.show_pads}
		data-testid="topbar-pad-toggle"
		use:topbarSelectorNode={{ name: 'pads', disabled: false }}
		title={uiPrefs.show_pads
			? 'PAD ON - every deck shows its 2x4 hot-cue pad bank. Click to hide the pads (hot cues stay on the waveforms, the overview strip, MIDI and the hotkeys)'
			: 'PAD OFF - the hot-cue pad banks are hidden on every deck. Click to show them'}
		onclick={() =>
			void runPerformanceCommandFromUi({ type: 'show_pads', enabled: !uiPrefs.show_pads })}
	>
		PAD
	</button>
	<!-- MIDI moved to settings, I/O view, and bottom tray (issue #3886). -->

	<!-- JOBS: LIVE (build unit: T5 jobs) - engine job list, opens the drawer.
	     Inert on a daemon with no jobs API, and the title says which. -->
	<!-- F7: plain-word hover text placed below the button, and hidden while
	     the OJ panel is open so it never covers that panel's header. -->
	<ControlExplainer
		title="Background work"
		bullets={[jobsUnavailable ?? jobsTooltipText(jobsStore.jobs)]}
		placement="below"
		disabled={ojSidebar.open}
		tooltip={TOOLTIP_SKIM_ROW}
	>
		<button
			class="midi-label topbar-slot-jobs"
			class:rb-inert={jobsUnavailable !== null}
			disabled={jobsUnavailable !== null}
			aria-label="Jobs drawer"
			aria-expanded={jobsStore.drawerOpen}
			use:topbarSelectorNode={{ name: 'jobs', disabled: jobsUnavailable !== null }}
			onclick={() => void runPerformanceCommandFromUi(jobsDrawerToggleCommand())}
		>
			JOBS
		</button>
	</ControlExplainer>

	<!-- text-command entry: closest rekordbox-parity hook for apps/voice
	     (no mic UI in rekordbox); REAL -> POST /api/v1/voice/probe -->
	<CommandEntry />

	<!-- TOPVIEW-05: Track information for the focused deck. The button sits in
	     the evictable utility slot; the overlay and its load failure mount
	     outside it, so an agent's track_info_toggle still shows them where the
	     width tiers or LESS view hide the slot (Sol P1 4350988015). -->
	<span
		class="info-slot topbar-slot-utility"
		use:topbarSelectorNode={{ name: 'track-info', disabled: false }}
		><TrackInfoButton
			ontoggle={() => void runPerformanceCommandFromUi({ type: 'track_info_toggle' })}
		/></span
	>
	<TrackInfoHost onclose={() => void runPerformanceCommandFromUi({ type: 'track_info_close' })} />

	<!-- OJ-9477: opens the OJ (agent) sidebar as a right-edge overlay; same path as the oj_toggle command. -->
	<OjTopBarButton ontoggle={() => void runPerformanceCommandFromUi({ type: 'oj_toggle' })} />

	<span class="free-badge" title={plannedTitle('free-badge')}>Free</span>

	<!-- SETNOTE-6340g: the set-notes app upgrades this tag once it loads (lib/set-notes/toggle-element.ts). -->
	<set-notes-toggle
		class="topbar-slot-pinned"
		use:topbarSelectorNode={{ name: 'set-notes', disabled: false }}
	></set-notes-toggle>

	<button
		type="button"
		class="tb-icon theme-toggle topbar-slot-pinned"
		class:on={uiPrefs.ui_skin === 'light'}
		data-skin-current={uiPrefs.ui_skin}
		title={skinCycleTitle(uiPrefs.ui_skin)}
		aria-label={skinCycleTitle(uiPrefs.ui_skin)}
		use:topbarSelectorNode={{ name: 'skin', disabled: false }}
		onclick={cycleUiSkin}
	>
		<!-- One glyph per skin (SKIN_BUTTON_ICON_SVG in ui-skin.ts): static, trusted markup. -->
		<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"
			>{@html SKIN_BUTTON_ICON_SVG[uiPrefs.ui_skin]}</svg
		>
	</button>

	<WaveQuickSettingsButton />

	<button
		type="button"
		class="tb-icon theme-toggle topbar-slot-pinned"
		title="Settings (Cmd+,)"
		aria-label="Open settings"
		use:topbarSelectorNode={{ name: 'settings', disabled: false }}
		onclick={() => openSettings()}
	>
		<svg
			class="settings-gear"
			width="13"
			height="13"
			viewBox="0 0 24 24"
			fill="none"
			stroke="currentColor"
			stroke-width="2"
			stroke-linecap="round"
			stroke-linejoin="round"
			aria-hidden="true"
		>
			<path d={SETTINGS_GEAR_PATH} />
			<circle cx="12" cy="12" r="3" />
		</svg>
	</button>

	<!-- refresh analysis: REAL -> /api/v1/ingest refresh job (was inert chrome) -->
	<RefreshAnalysisButton />

	<!-- master volume: REAL -> engine master GainNode -->
	<div class="master-slider-wrap">
		<div
			class="master-slider"
			role="slider"
			aria-label="master volume"
			title="Master volume - final output gain"
			aria-orientation="horizontal"
			aria-valuemin={0}
			aria-valuemax={1}
			aria-valuenow={mixerState.master}
			tabindex="0"
			data-takeover-ghost={masterTakeoverGhost === null ? undefined : masterTakeoverGhost.value}
			use:wheelAdjust={{
				step: WHEEL_STEP.fader,
				get: () => mixerState.master,
				set: _setMaster
			}}
			onpointerdown={handleMasterDown}
			onpointermove={handleMasterMove}
			onpointerup={handleMasterUp}
			onkeydown={handleMasterKeyDown}
			use:topbarSelectorNode={{ name: 'master', disabled: false }}
		>
			<div class="master-track"></div>
			<div class="master-fill" style={`width: ${mixerState.master * 100}%;`}></div>
			{#if masterTakeoverGhost !== null}
				<div
					class="master-takeover-ghost"
					style={`left: calc(${masterTakeoverGhost.value * 100}% - 4px);`}
				></div>
			{/if}
			<div class="master-thumb" style={`left: calc(${mixerState.master * 100}% - 4px);`}></div>
		</div>

		<!-- master output level meter: REAL -> engine master bus, post master
		     gain (pin 5a5c3b8033d8's still-open half; the ten-segment channel
		     meters tap post-trim/post-EQ/post-channel-fader per #3529 and track
		     each deck fader, not this master control). Distinct from the
		     output-health-bar below,
		     which answers "is a device receiving audio" rather than "how loud
		     is the master bus". -->
		<MasterLevelMeter
			active={masterMeterActive}
			redDbfs={uiPrefs.level_calibration.red_enabled ? uiPrefs.level_calibration.red_dbfs : null}
			attenuatorDb={uiPrefs.master_attenuator_db}
		/>

		<!-- output-to-device bar: REAL -> audio-output-liveness verdict (pin
		     93c82bb36eb7). A 1px line under the master slider distinguishing "we
		     are sending audio" (the slider above) from "a device is actually
		     receiving it" (this line). Idle paints nothing rather than a false
		     "ok", per the pin's own "never healthy when the probe cannot tell"
		     rule. -->
		<div
			class={`output-health-bar ${outputHealthDisplay.cssClass}`}
			role="status"
			title={outputHealthDisplay.title}
			aria-label="output to audio device"
		></div>
		{#if audioOutputHealth.snapshot?.combined_verdict === 'not_delivering'}
			<div class="output-health-fault" title={outputHealthDisplay.title}>
				<span class="output-health-fault-copy"
					>Output device is not delivering audio. Switch the macOS output to another device and
					back, or reconnect the headphones.</span
				>
				<button
					type="button"
					class="output-health-switch-btn"
					disabled={switchOutputBusy || !outputHealthDisplay.switchOutputAvailable}
					title={outputHealthDisplay.switchOutputAvailable
						? 'Cycle the macOS default output away and back'
						: 'Switch output requires the installed macOS desktop shell'}
					onclick={() => void handleSwitchOutput()}
				>
					{switchOutputBusy ? 'Switching…' : 'Switch output'}
				</button>
			</div>
		{/if}
	</div>
	<!-- CUEOUT-25: MAIN on the headphone CUE device, or a failed MAIN route.
	     It also renders the CUEOUT-26 same-device split badge right after itself.
	     CUEOUT-28: a sibling of the master column, not inside it, so the 28px
	     top bar does not clip it under the slider and meter. -->
	<MainOutputFaultBanner />

	<!-- master mute: REAL -> gain 0 on the last node before the destination.
	     Opt-in at startup with ?muted=1 for headless UI-test agents. -->
	<button
		class="tb-icon mute-btn"
		class:muted={isMasterMuted()}
		aria-label="master mute"
		aria-pressed={isMasterMuted()}
		data-mute-reason={masterMuteReason() ?? undefined}
		use:topbarSelectorNode={{ name: 'mute', disabled: false }}
		title={isMasterMuted()
			? `${masterMuteReason() ?? ''} Master MUTED - final output gain forced to 0. The whole audio graph still runs, only the speaker feed is silent. Click to unmute (or ?muted=1 to start muted).`
			: 'Master audible. Click to mute the speaker feed - the audio graph keeps running, so nothing else changes.'}
		onclick={() =>
			void runPerformanceCommandFromUi({ type: 'master_mute', muted: !isMasterMuted() })}
		oncontextmenu={(event) => {
			event.preventDefault();
			void runPerformanceCommandFromUi({ type: 'drawer_open', drawer: 'levels' });
		}}
	>
		<!-- Muted says MUTED, because the button reports a STATE, not an
		     action; audible shows the speaker glyph, because there is no state
		     worth spelling out when nothing is wrong (pin 55a26655b749). -->
		{#if isMasterMuted() && masterMuteReason() !== null}
			MUTED (saved setting)
		{:else if isMasterMuted()}
			MUTED
		{:else}
			<svg width="14" height="12" viewBox="0 0 14 12" aria-hidden="true">
				<path d="M1 4.5h2.2L6 2v8L3.2 7.5H1z" fill="currentColor" />
				<path
					d="M8.4 4.1a3 3 0 0 1 0 3.8M10.3 2.6a5.4 5.4 0 0 1 0 6.8"
					fill="none"
					stroke="currentColor"
					stroke-width="1.2"
					stroke-linecap="round"
				/>
			</svg>
		{/if}
	</button>

	<!-- MIXUX-15653: the speaker's click stays master mute (a live control); this
	     arrow (or a right-click on the speaker) opens the Levels modal: per channel
	     auto gain and the R/M meter calibration that used to sit on every strip. -->
	<button
		type="button"
		class="tb-icon levels-btn"
		aria-label="levels"
		aria-haspopup="dialog"
		aria-expanded={levelsModal.open}
		data-testid="levels-open"
		title="Levels: auto gain per channel and meter calibration (R red mark, M master ceiling)"
		onclick={() =>
			void runPerformanceCommandFromUi({
				type: levelsModal.open ? 'drawer_close' : 'drawer_open',
				drawer: 'levels'
			})}
	>
		<svg width="8" height="12" viewBox="0 0 8 12" aria-hidden="true">
			<path d="M1.5 4.5 4 7l2.5-2.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
		</svg>
	</button>
	<LevelsModal />

	<!-- CloudSync, then PLUG-6522i module chips (topbar.end slot). -->
	<TopBarStatusChips />
	<!-- Labeled signed out too: it is the only sign-in control on this route (AUTH-02). -->
	<TopBarAccountCluster bind:signedIn menuOpen={baubleMenuOpen}>
		<UserBauble size={20} showLabel bind:menuOpen={baubleMenuOpen} />
	</TopBarAccountCluster>
	{#if showClock}
		<!-- clock: REAL, local time HH:MM - right of login bauble (CHROME-04) -->
		<span class="clock">{clock}</span>
	{/if}
</header>

{#if PairingSheet}
	<PairingSheet bind:open={pairingOpen} bind:snapshot={pairingSnapshot} />
{/if}

<!-- MIDI drawer: fixed overlay, only visible while midiUi.panelOpen. -->
<MidiPanelLoader />

<!-- Jobs drawer: overlay, only visible while jobsStore.drawerOpen -->
<JobsDrawer />

<!-- The MIDI learn-log pop-out is hosted by MidiPanel (lazy, with the drawer),
     so its failure shows an error there instead of nothing here. -->

<style>
	.rb-topbar {
		position: relative;
		grid-area: topbar;
		display: flex;
		align-items: center;
		gap: 6px;
		padding: 0 8px;
		height: var(--rb-topbar-h);
		color: var(--rb-text-dim);
		overflow: hidden;
	}

	.spacer-left {
		flex: 1;
	}

	.spacer {
		flex: 2;
	}

	.thumbs-slot {
		position: static;
		flex: none;
		margin-inline: 2px;
	}
	.rb-topbar :global(.fb-cluster) {
		position: static;
		transform: none;
		flex: none;
		margin-inline: 2px;
	}
	/* NOTE (issue #2357): the `free-badge`/`topbar-slot-utility` tier that used
	   to sit here at 1400px, and the `clock` tier at 1320px, are now folded
	   into the 1530px tier further down this block. Their old thresholds were
	   measured against an unlabelled 20px bauble. */
	/* Pin T3 (packet 9h): between 1400px and 1180px nothing else yielded room,
	   so at 1280px the row's total natural content width exceeded the
	   viewport while every OTHER flex child still had its default
	   `min-width: auto` floor (it can shrink to its own min-content size and
	   no further). CommandEntry's `.cmd-entry { min-width: 0; }` (set so its
	   inline `.cmd-status` result text can ellipsis) is the one flex child
	   with NO such floor, so it silently absorbed the entire deficit and got
	   crushed to a few px - present in the DOM, invisible and unhittable,
	   with no console error. Measured Sun 6 Sep 2026 at 1280px: `.cmd-entry`
	   offsetWidth 5px against a natural width of ~132px, a ~127px deficit
	   nothing else could give back.

	   TRIED FIRST, MEASURED, REJECTED: pulling ONLY the 1180px tier's
	   non-hiding `.cmd-input` shrink (130px -> 86px, ~44px) forward, without
	   touching pairing/vibe. This does NOT clear the deficit - measured
	   page.evaluate offsetWidth with that rule alone active:
	     1280px: cmd-entry  5px (not hittable) <- the reported bug, UNFIXED
	     1300px: cmd-entry 25px (not hittable)
	     1340px: cmd-entry 65px (hittable, but see next paragraph)
	   Shrinking `.cmd-input`'s declared width does not stop `.cmd-entry`
	   from being crushed further, because `.cmd-entry`'s `min-width: 0`
	   removes ITS OWN floor as a flex item of `.rb-topbar` - the ~127px
	   deficit at 1280px is far larger than the ~44px the input shrink can
	   ever give back. Only pairing (47px) + vibe (150px) carry enough real
	   width to close a deficit that size.

	   TRIED SECOND, MEASURED, REJECTED: hiding pairing+vibe only up to
	   1300px (leaving them reappearing above it, as before) reopens the
	   SAME crush from 1301px onward while the deficit is still large:
	   1301px 26px, 1305px 30px, 1320px 45px (all not hittable) - and the
	   point where offsetWidth alone predicts "hittable" is NOT reliably
	   safe either: real elementFromPoint hit-tests measured 1310px
	   hittable but 1315-1330px NOT hittable despite a slightly LARGER
	   offsetWidth than 1310px, i.e. non-monotonic near the crush boundary.
	   Threading a breakpoint through that band is not a safe fix.

	   FIX: hide pairing+vibe up to 1340px - 25px of margin above the last
	   point measured inside the unstable band (1315-1330px) above, and
	   well short of the existing 1400px free-badge/utility breakpoint so
	   the eviction window stays as narrow as the geometry allows rather
	   than matching 1400px for convenience. Verified at 5px granularity
	   across the FULL [1280px, 1400px] band (26 points, plus 1366px, a
	   very common laptop width) with this rule active: `.cmd-entry`
	   offsetWidth is a flat 130px through 1340px, then rises smoothly and
	   monotonically from 68px (1345px) to 101px (1400px) once pairing+vibe
	   reappear - and every one of those 26 points is hittable via a real
	   elementFromPoint check, none borderline. 1401px shows a DIFFERENT,
	   pre-existing crush (free-badge/utility reappearing past the
	   untouched 1400px boundary) that reproduces identically with this
	   diff fully reverted - out of scope for this fix, flagged separately
	   (spawned task investigates it alongside the CI e2e-gate flake).

	   RE-MEASURED Wed 9 Sep 2026 (PARITY-02, issue #1002): the SOURCE toggle
	   added to this row is a 75px fixed-width control, and this budget had no
	   slack, so 1340px was no longer the right eviction point. Measured with
	   Playwright elementFromPoint at 5px granularity across [1340px, 1920px]
	   on one page, three configurations, same run:

	     A  SOURCE shown, this rule at 1340px (i.e. the state that reds):
	        .cmd-entry collapses from 130px at 1340px to 8px at 1345px, and the
	        command INPUT fails its own hit test from 1345px continuously to
	        1505px. It first passes at 1510px.
	     B  SOURCE shown, pairing+vibe evicted across the whole sweep:
	        .cmd-entry is a flat 130px and the input is hittable at EVERY one of
	        the 117 widths from 1340px to 1920px.
	     C  SOURCE hidden (the pre-#1002 baseline, this rule at 1340px):
	        hittable everywhere except 1410-1425px - the pre-existing >1400px
	        crush already described above, not caused by and not fixed by #1002.

	   So the deficit is real and this eviction window is what pays for it.
	   1530px = 1505px (the last width measured unstable in A) + the same 25px
	   margin the 1340px choice used. That is a DELIBERATE WIDENING of the
	   eviction window, 1340px -> 1530px: pairing and vibe now hide up to
	   1530px rather than 1340px. It was chosen over hiding SOURCE itself
	   because pairing and vibe are read-only status chrome while SOURCE and
	   the command entry are both controls, and this row's existing ranking
	   already evicts pairing+vibe first. Configuration B is what ships, and it
	   is strictly healthier than the C baseline: it also closes the 1410-1425
	   hole. */
	@media (max-width: 1180px) {
		.rb-topbar :global(.cmd-input) {
			width: 86px;
		}
		.rb-topbar :global(.cmd-status) {
			display: none;
		}
	}
	/* 1024px -> 1210px, re-measured Wed 9 Sep 2026 with SOURCE in the row
	   (same harness and method as the 1530px note above). Two findings, one
	   of them pre-existing:
	     - With SOURCE and this rule still at 1024px, the command input fails
	       its hit test continuously across [1089px, 1184px]. Attributable:
	       the same sweep with SOURCE hidden passes at every one of those
	       widths.
	     - [1029px, 1084px] fails in BOTH sweeps. That is the >1024px twin of
	       the >1400px crush noted above and predates #1002.
	   Evicting this cluster across [1024px, 1340px] clears every width in
	   both sweeps, so 1210px = 1184px (last width attributable to SOURCE) +
	   the same 25px margin, and it closes the pre-existing hole as a side
	   effect. This group is the right thing to drop first: every member is
	   placeholder chrome - the eight view icons and LINK are `rb-inert` and
	   `disabled`, PAD is a dim label - so nothing operable leaves the row. */
	@media (max-width: 980px) {
		.rb-topbar .topbar-slot-bsm {
			font-size: 0;
		}
		.rb-topbar .topbar-slot-bsm::after {
			content: 'BSM';
			font-size: 9px;
		}
		.rb-topbar .topbar-slot-autoplay > .bsm-toggle:first-child {
			font-size: 0;
		}
		.rb-topbar .topbar-slot-autoplay > .bsm-toggle:first-child::after {
			content: 'AP';
			font-size: 9px;
		}
	}
	/* Issue #2357, measured Tue 15 Sep 2026 on the built SPA (playwright,
	   chromium, 800x600 fixture library, one page per configuration, overflow
	   read as `scrollWidth - clientWidth` on `.rb-topbar` plus a real
	   elementFromPoint hit test per child).

	   The account bauble arrived with a VISIBLE LABEL, "Sign in with Google",
	   because on this route it is the only sign-in affordance there is and a
	   bare circle reads as decoration. That label is ~100px of new permanent
	   row width - the row had NONE to give (its existing tiers were each
	   measured to a ~25px margin against a 20px unlabelled circle), so every
	   tier that RESTORES chrome now has to restore it ~100px later, and the
	   two tiers that never yielded at all give up their read-only status
	   surfaces. Swept at 5px granularity across [780px, 1920px]: before this
	   change the shipped ladder overflows at 160 of 229 widths, worst 184px,
	   in bands 780-1105 / 1215-1390 / 1405-1505 / 1535-1715; 	   after it, at 0 of
	   229. The bands above the old thresholds are exactly where the label did
	   not fit, which is why the thresholds - not the selectors - are what
	   moved.

	   RE-VERIFIED Thu 18 Sep 2026 (issue #1365): the 1530px and 1740px tiers
	   above already close the >1400px crush this issue filed - a fresh 5px
	   elementFromPoint sweep across [1400px, 1920px] (105 widths) reports zero
	   failures with the current ladder, so no further threshold move was needed
	   here; tests/e2e/performance-topbar-responsive.spec.ts now guards
	   PERF-UI-06 at the ladder boundaries.

	   What pays, in the order it yields. Read-only STATUS yields before any
	   control, which is the same ranking the 1530px note above states: the
	   live perf readout, the Gig/Prep posture chip and the CloudSync status
	   chip REPORT state and operate nothing, so the 1160px tier is where they
	   go. Below that the inert/duplicated chrome goes, then the clock, then
	   the free badge and the utility icons, then - only on a window too narrow
	   for the row to be honest about it - the feedback thumbs (Create pairing
	   shortens to "Pair" at that tier instead, see below).

	   Deliberately NOT evicted, because each is the only door to something:
	   the compact lyric chip (the one surface that says the word lane is
	   hidden at this height, and tests/e2e/performance-topbar-responsive.spec.ts
	   asserts it visible at 800x600), Stage, JOBS, the master fader, mute and
	   the command entry above 1023px. */
	@media (max-width: 1530px) {
		/* Was 1400px (free badge + utility) and 1320px (clock), both measured
		   against the unlabelled circle. At 1440px - a very common window - the
		   label is worth 90px and these are worth 115px. */
		/* Settings and the theme/skin toggle are .topbar-slot-pinned, NOT
		   evictable: Settings is the only visible door to settings, and both
		   vanished in a 1508px window (the maintainer, Mon 5 Oct 2026). */
		.rb-topbar .free-badge,
		.rb-topbar .topbar-slot-utility,
		.rb-topbar .clock {
			display: none;
		}
	}
	@media (max-width: 1448px) {
		/* Was 1210px. The inert view-icon cluster, LINK and PAD are 233px of
		   placeholder chrome that operate nothing; the deficits above 1211px run
		   (TOPVIEW-01..04, Fri 9 Oct 2026: the four view icons and PAD are live
		   controls now, marked `.tb-view`, and still yield in this tier at the
		   same measured width, because the row's width did not change. They
		   yield only while at their defaults: once a non-waveform view is
		   chosen or the pads are hidden, the persisted choice keeps its way
		   back on screen (.view-chosen / .pads-off), accepting a tighter row
		   over a view nobody can leave. In single-click mode the strip's menu is
		   off, so the view icons are the only view picker and never yield:
		   .single-click, Sol P1 on PR #6228)
		   to 138px, so 1415px is the last measured failing width plus the same
		   25px margin the other tiers use. Only the cluster's INERT members go:
		   the 2-deck toggle is a real control since V1 (PR #4923) and is about
		   22px, well inside the ~95px this tier frees at its tightest width.
		   Was 1415px until Tue 6 Oct 2026: pinning Settings and the skin toggle
		   (#5456, ~74px that no tier evicts) crushed the command input across
		   [1416px, 1423px] in a 1px elementFromPoint sweep (the input's centre hit
		   the skin toggle), so 1448px is 1423px plus the same 25px margin. */
		.rb-topbar .icon-cluster > :global(.explainer:has(.rb-inert)),
		.rb-topbar:not(.view-chosen):not(.single-click)
			.icon-cluster
			> :global(.explainer:has(.tb-view)),
		.rb-topbar:not(.view-chosen):not(.single-click) .icon-cluster-extra,
		.rb-topbar .link-btn,
		.rb-topbar:not(.pads-off) .topbar-slot-pad {
			display: none;
		}
	}
	@media (max-width: 1257px) {
		/* New tier. Status first (see the note above), and the chrome the 825px
		   tier used to evict, which now has to go 300px earlier because the label
		   is still in the row at those widths. Was 1125px: keeping Create pairing
		   in the row at every width (PR #4014, as "Pair" below 1740px) crushed
		   the command entry across [1126px, 1133px] in a 1px elementFromPoint
		   sweep (tests/e2e/topbar-source-toggle.spec.ts failed at 1130px), so
		   1160px is that last failing width plus the same ~25px margin.
		   Was 1160px until Tue 6 Oct 2026: the pinned Settings and skin toggle
		   (#5456) are ~74px that no tier evicts, and they crushed the command
		   input across [1161px, 1232px] (1px sweep, every width in that band
		   except two narrow islands where the hit test happened to land). Status
		   still yields before any control, so this tier moved, not Pair: 1257px
		   is 1232px plus the same 25px margin. Create pairing keeps its own
		   1160px tier below. */
		.rb-topbar :global(.perf-meters-root),
		.rb-topbar :global(.posture-chip),
		.rb-topbar :global(.cloudsync-status),
		.rb-topbar :global([data-testid='refresh-analysis']) {
			display: none;
		}
	}
	@media (max-width: 1310px) {
		/* READ-ONLY status, at every height: the pinned waveform quick-settings
		   glyph (#8348, ~28px that no tier evicts) crushed the command input
		   across [1265px, 1285px] (5px sweep at 800px high,
		   tests/e2e/topbar-source-toggle.spec.ts, Tue 3 Nov 2026), so 1310px is
		   that last failing width plus the same 25px margin. Only the perf
		   meters readout goes here; CloudSync still yields in the 1257px tier
		   above and in the short-window 1375 (max-height: 799px) tier below.
		   Posture and refresh-analysis controls keep the 1257px tier. */
		.rb-topbar :global(.perf-meters-root) {
			display: none;
		}
	}
	@media (max-width: 1023px) {
		/* The command entry yields LAST of the narrow tier's set: it is the
		   agent-facing door to the same typed dispatcher every control here uses,
		   and tests/e2e/performance-topbar-responsive.spec.ts asserts it visible
		   at 1024px. Below 1024px it either fits or it is crushed to zero width,
		   and a crushed control is the worse of the two failure modes - it looks
		   operable and is not (same reasoning as the 825px note this replaces). */
		.rb-topbar :global(.cmd-entry) {
			display: none;
		}
	}
	/* >=825px and <=1023px, the above still leaves the sign-in pill as the
	   widest thing in the row. It is the deliverable of this issue, so it keeps
	   its label at every width; tests/e2e/performance-topbar-responsive.spec.ts
	   asserts it visible, labelled and hittable at 800x600. */

	/* The feedback thumbs keep the tier the vibe meter had and yield at
	   1740px. The meter went in R10 (Wed 7 Oct 2026), which frees about 110px
	   of the 150px slot; the tiers were measured with the meter, so they are
	   left as they were rather than re-swept by hand. Create pairing is a
	   real control (the only door to DECKUX-12), so it shortens to the Pair
	   span instead of leaving with the thumbs. It leaves the row only at
	   1160px, where that short label still crushed the command input. */
	.rb-topbar .topbar-slot-pairing {
		flex-shrink: 0;
		white-space: nowrap;
	}
	.rb-topbar .pair-short {
		display: none;
	}
	@media (max-width: 1740px) {
		.rb-topbar .topbar-slot-thumbs {
			display: none;
		}
		/* Shorten in the DOM (pair-long / pair-short) rather than a ::after
		   label. Hiding the control at this width hid it on every Mac laptop
		   window (1470-1728px). */
		.rb-topbar .pair-long {
			display: none;
		}
		.rb-topbar .pair-short {
			display: inline;
		}
	}
	@media (max-width: 1160px) {
		/* 1136px (the last width where the short label crushed the command
		   input; playwright, chromium, fixture library, Fri 2 Oct 2026) plus
		   the same 25px margin the other tiers use. */
		.rb-topbar .topbar-slot-pairing {
			display: none;
		}
	}
	/* LESSV-02 (the maintainer, Tue 6 Oct 2026): the LESS view hides the less important
	   feature buttons - every unfinished (inert, planned) control, Stage and
	   the voice command entry. Hidden, not removed: each stays mounted and
	   MORE shows it again, and the command entry's own route
	   (POST /api/v1/voice/probe) and the stage overlay are untouched, so agent
	   parity holds (performance-less-view-tidy.spec.ts drives them while
	   hidden). This only REMOVES width from the row, so it cannot crush the
	   width tiers above; the 2-deck toggle is a real control and stays. */
	.rb-topbar.less-view .icon-cluster > :global(.explainer:has(.rb-inert)),
	.rb-topbar.less-view .link-btn,
	.rb-topbar.less-view .topbar-slot-utility,
	.rb-topbar.less-view .free-badge,
	.rb-topbar.less-view .lyr-stage-row,
	.rb-topbar.less-view :global(.cmd-entry) {
		display: none;
	}
	/* The overflow rows hold the live phase views (TOPVIEW-02/03): hidden in LESS
	   only at the default view, so a chosen phase view keeps its way back. */
	.rb-topbar.less-view:not(.view-chosen):not(.single-click) .icon-cluster-extra {
		display: none;
	}

	/* SHORT WINDOWS (max-height 799px). The compact lyric chip ("WF hidden",
	   ~58px) shows only at these heights and is a door that never yields, so
	   every width tier above has to start that much earlier here. Measured
	   Tue 6 Oct 2026 with a 1px elementFromPoint sweep at 600px high across
	   [790px, 1920px] (playwright, chromium, performance fixture), after
	   Settings and the skin toggle were pinned (#5456, ~74px):
	     - the row overflowed from 790px to 808px (9px at 800px) and clipped
	       the sign-in pill;
	     - the command input failed its hit test just above every restore
	       boundary (1258-1296, 1449-1455, then 1481-1487, 1534-1552,
	       1741-1746 and 1752-1770 as each earlier band was closed).
	   Same tiers, same order, same rule (last failing width plus 25px), but
	   READ-ONLY chrome only: max-height 799px includes Playwright's default
	   1280x720 and many laptop windows, so no control may yield here that the
	   width tiers above keep. Re-swept at 600, 720 and 800px high after that
	   narrowing: 0 crushed widths, overflow only at 790-791px (1-2px). The
	   analysis source control reads SRC at every width (PERFMODE-16136), so it
	   needs no narrow tier of its own. Placed after
	   the base rules so the pair-long/pair-short swap wins. */
	@media (max-height: 799px) and (max-width: 1795px) {
		.rb-topbar .topbar-slot-thumbs {
			display: none;
		}
		.rb-topbar .pair-long {
			display: none;
		}
		.rb-topbar .pair-short {
			display: inline;
		}
	}
	@media (max-height: 799px) and (max-width: 1577px) {
		.rb-topbar .free-badge,
		.rb-topbar .topbar-slot-utility,
		.rb-topbar .clock {
			display: none;
		}
	}
	@media (max-height: 799px) and (max-width: 1512px) {
		.rb-topbar .icon-cluster > :global(.explainer:has(.rb-inert)),
		.rb-topbar:not(.view-chosen):not(.single-click)
			.icon-cluster
			> :global(.explainer:has(.tb-view)),
		.rb-topbar:not(.view-chosen):not(.single-click) .icon-cluster-extra,
		.rb-topbar .link-btn,
		.rb-topbar:not(.pads-off) .topbar-slot-pad {
			display: none;
		}
	}
	/* READ-ONLY status only. The Gig/Prep posture buttons and the refresh-analysis
	   button are controls, and a short window is Playwright's default 1280x720
	   as well as many real laptops: hiding them there removed controls people
	   and seven e2e specs use (run 37427746065). They keep #5564's width tier. */
	/* Was 1321px until Tue 3 Nov 2026: the pinned waveform quick-settings glyph
	   (#8348) crushed the command input across [1322px, 1350px] at 720px high
	   (1px sweep), so 1375px is 1350px plus the same 25px margin. */
	@media (max-height: 799px) and (max-width: 1375px) {
		.rb-topbar :global(.perf-meters-root),
		.rb-topbar :global(.cloudsync-status) {
			display: none;
		}
	}
	/* Issue #13543: the compact lyric chip (~58px) stays visible at 800x600;
	   measured 2026-11-12 (playwright, chromium, fixture library): without
	   this tier the row overflows by 53px and clips the sign-in pill. Tighten
	   horizontal rhythm only; all controls stay mounted. 853px is 800px plus
	   the same 25px margin the width tiers use. */
	@media (max-height: 799px) and (max-width: 853px) {
		.rb-topbar {
			gap: 2px;
			padding-inline: 4px;
		}
	}

	.ap-wrap {
		position: relative;
		display: inline-flex;
		align-items: center;
		border-radius: 3px;
	}
	.ap-wrap.on {
		border: 1px solid var(--rb-accent);
	}
	.ap-wrap.on > .bsm-toggle {
		border: none;
		box-shadow: none;
	}
	/* Pin fc60002b81a8 / PLAY-13: one enclosure with a single divider line. */
	.ap-wrap > .bsm-toggle:first-child {
		border-top-right-radius: 0;
		border-bottom-right-radius: 0;
		border-right: 1px solid color-mix(in srgb, var(--rb-accent) 55%, var(--rb-border));
	}
	.ap-wrap:not(.on) > .bsm-toggle:first-child {
		border-right: none;
	}
	.ap-next-path {
		align-self: center;
		margin-inline-start: 4px;
		font-size: 10px;
		white-space: nowrap;
		opacity: 0.8;
	}
	.ap-next-btn {
		border-top-left-radius: 0;
		border-bottom-left-radius: 0;
		padding-left: 6px;
		padding-right: 6px;
	}
	.ap-wrap > .ap-next-btn:hover {
		color: var(--rb-accent-text);
	}
	/* The ">|" split is the least essential control in this row (an early-
	   trigger shortcut, not a required transport) - drop it first, at the
	   same 980px breakpoint this row already uses to abbreviate BSM/AutoPlay
	   labels, rather than let it compete for room with controls a DJ or an
	   agent actually needs. */
	@media (max-width: 980px) {
		.rb-topbar .topbar-slot-autoplay > .ap-next-btn {
			display: none;
		}
	}
	.ap-menu {
		position: fixed;
		z-index: 90;
		width: 220px;
		transform: translateX(-100%);
		padding: 8px 9px 9px;
		/* UX-MENU-01: the skin's own surface, never a literal. A hardcoded dark
		   card under Light's dark ink read 1.27:1 (W34). theme.css guarantees
		   --rb-text and --rb-text-dim on --rb-bg at 4.5:1 in every skin. */
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.55);
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: 10px;
		line-height: 1.35;
		text-align: left;
	}
	/* UX-MENU-02: a transparent bridge over the gap between the trigger and the
	   card. Without it the pointer leaves the trigger's wrap on its way down,
	   the menu closes, and nothing inside it (Stage, the AutoPlay options) can
	   be reached with a mouse. The bridge is part of the card for hit testing,
	   so the pointer never leaves the wrap. */
	.ap-menu::before {
		content: '';
		position: absolute;
		left: 0;
		right: 0;
		bottom: 100%;
		height: 10px;
	}
	/* LYR-12: shares the AutoPlay menu's look, but opens from LYR's left edge. */
	.lyr-wrap {
		display: inline-flex;
	}
	.lyr-menu {
		transform: none;
	}
	.lyr-stage-row {
		display: grid;
		grid-template-columns: auto 1fr;
		column-gap: 8px;
		align-items: center;
	}
	.lyr-stage-row .ap-status {
		margin: 0;
	}
	.ap-head {
		margin: 0 0 6px;
		font-weight: 650;
		letter-spacing: 0.02em;
	}
	.ap-status {
		margin: 0 0 6px;
		color: var(--rb-text-dim);
	}
	.ap-row {
		display: flex;
		align-items: center;
		gap: 6px;
		margin: 0 0 6px;
		cursor: pointer;
		color: var(--rb-text);
	}
	.ap-row input {
		margin: 0;
	}
	.ap-hint {
		margin: 0;
		color: var(--rb-text-dim);
	}

	.mode-dd {
		display: flex;
		align-items: center;
		gap: 4px;
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		letter-spacing: 0.05em;
		padding: 2px 8px;
		line-height: 1;
		cursor: pointer;
		list-style: none;
	}
	.mode-caption {
		color: var(--rb-text-dim);
		font-size: 0.85em;
	}
	.mode-dd::-webkit-details-marker {
		display: none;
	}
	.mode-picker {
		position: relative;
		z-index: 20;
	}
	.mode-picker[open] > .mode-dd {
		border-color: var(--rb-accent);
		color: var(--rb-text);
	}
	.mode-menu {
		/* Fixed positioning escapes the topbar's deliberate overflow clip. */
		position: fixed;
		z-index: 100;
		top: calc(100% + 5px);
		left: 0;
		width: 300px;
		padding: 7px;
		background: var(--rb-bg); /* UX-MENU-01 */
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.55);
	}
	.mode-menu-heading {
		margin: 1px 3px 6px;
		color: var(--rb-text-dim);
		font-size: 9px;
		font-weight: 650;
		letter-spacing: 0.07em;
		text-transform: uppercase;
	}
	.mode-card {
		display: grid;
		grid-template-columns: 52px minmax(0, 1fr) auto;
		align-items: center;
		gap: 7px;
		width: 100%;
		min-height: 48px;
		padding: 5px;
		border: 1px solid transparent;
		border-radius: 2px;
		background: transparent;
		color: var(--rb-text);
		font: inherit;
		text-align: left;
		text-decoration: none;
	}
	a.mode-card:hover,
	a.mode-card:focus-visible {
		border-color: var(--rb-accent);
		background: color-mix(in srgb, var(--rb-accent) 12%, transparent);
		outline: none;
	}
	.mode-copy {
		display: grid;
		gap: 2px;
		min-width: 0;
		font-size: 9px;
		line-height: 1.25;
	}
	.mode-copy strong {
		font-size: 10px;
		letter-spacing: 0.03em;
	}
	.mode-gain {
		color: var(--rb-text);
	}
	.mode-lose {
		color: var(--rb-text-dim);
	}

	.feature-icons {
		display: flex;
		align-items: center;
	}
	/* One-button chrome. Single-click mode drops it so each icon reads alone. */
	.feature-icons:not(.single-click) .icon-cluster,
	.feature-icons:not(.single-click) .icon-row {
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		cursor: pointer;
	}
	.feature-icons:not(.single-click) .tb-icon {
		pointer-events: none;
	}
	/* TOPVIEW / PR #4923: the 2-deck toggle stays a real control in the one-button
	   strip, so its centre must pass elementFromPoint (PERF-UI-06 at 1864px). */
	.feature-icons:not(.single-click) .icon-cluster > :global(.explainer:has(.tb-deck-layout)) {
		pointer-events: none;
	}
	.feature-icons:not(.single-click) .icon-cluster .tb-deck-layout {
		pointer-events: auto;
		cursor: pointer;
	}
	.feature-icons.single-click .tb-icon:not(:disabled) {
		cursor: pointer;
	}
	.icon-cluster {
		display: flex;
		align-items: center;
		gap: 2px;
	}
	/* Rows 2 and 3 hang under the top bar (the bar itself is one line and
	   clips). Hidden with the inert cluster icons on a narrow or LESS bar. */
	.icon-cluster-extra {
		position: fixed;
		z-index: 40;
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 1px;
	}
	.icon-row {
		display: flex;
		align-items: center;
		gap: 2px;
	}
	.feature-menu {
		position: fixed;
		z-index: 100;
		width: 260px;
		padding: 7px;
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.55);
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: 10px;
	}
	.feature-menu-heading {
		margin: 1px 3px 6px;
		color: var(--rb-text-dim);
		font-size: 9px;
		font-weight: 650;
		letter-spacing: 0.07em;
		text-transform: uppercase;
	}
	.feature-menu-row {
		display: flex;
		align-items: center;
		gap: 4px;
		margin: 0 0 4px;
	}
	.feature-menu-rowlabel {
		width: 52px;
		color: var(--rb-text-dim);
		font-size: 8px;
		letter-spacing: 0.04em;
		text-transform: uppercase;
	}
	.feature-toggle {
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: 9px;
		padding: 2px 6px;
		line-height: 1.2;
		cursor: pointer;
	}
	.feature-toggle.on {
		color: var(--rb-accent);
		border-color: color-mix(in srgb, var(--rb-accent) 55%, var(--rb-border));
	}
	.feature-menu-note {
		margin: 4px 3px 1px;
		color: var(--rb-text-dim);
		font-size: 8px;
		line-height: 1.35;
	}

	/* The width tiers hide this wrapper; TrackInfoButton styles its own button. */
	.info-slot {
		display: flex;
	}
	.tb-icon {
		display: flex;
		align-items: center;
		justify-content: center;
		background: transparent;
		border: none;
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: 9px;
		padding: 2px 3px;
		line-height: 1;
	}
	.tb-icon.active {
		color: var(--rb-accent);
	}
	.tb-icon.theme-toggle {
		cursor: pointer;
	}
	.tb-icon.theme-toggle.on {
		color: var(--rb-accent);
	}
	.tb-icon.theme-toggle:hover {
		color: var(--rb-text);
	}
	.tb-icon.fx {
		border: 1px solid var(--rb-border);
		padding: 2px 4px;
	}
	.tb-icon.fx.on {
		color: var(--rb-accent);
		border-color: var(--rb-accent);
	}
	/* MIXUX-15653: the arrow sits flush against the speaker, a 14 px wide hit area. */
	.tb-icon.levels-btn {
		min-width: 14px;
		width: 14px;
		margin-left: -4px;
		padding: 0;
	}
	.tb-icon.mute-btn {
		border: 1px solid var(--rb-border);
		cursor: pointer;
		letter-spacing: 0.06em;
		padding: 2px 4px;
	}
	.tb-icon.mute-btn:hover {
		color: var(--rb-text);
	}
	/* Muted is a loud state on purpose: a silent app must never look normal. */
	.tb-icon.mute-btn.muted {
		border-color: var(--rb-danger, #d24b4b);
		color: var(--rb-danger, #d24b4b);
	}

	.link-btn {
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		letter-spacing: 0.08em;
		padding: 2px 8px;
		line-height: 1;
	}

	.bsm-toggle {
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: 9px;
		letter-spacing: 0.04em;
		padding: 2px 6px;
		line-height: 1.2;
		cursor: pointer;
	}
	.bsm-toggle.on {
		color: var(--rb-accent-text);
		border-color: color-mix(in srgb, var(--rb-accent) 55%, var(--rb-border));
		box-shadow: 0 0 0 1px color-mix(in srgb, var(--rb-accent) 25%, transparent);
	}
	/* PAD is on by default, so its on state is always visible: accent text on the
	   raised panel is 3.47:1 in the default skin (under AA), so the label stays
	   full-strength text and the accent border and glow carry "on". */
	.bsm-toggle.topbar-slot-pad.on {
		color: var(--rb-text);
	}
	.bsm-toggle:hover {
		color: var(--rb-text);
	}
	.bsm-toggle:disabled {
		cursor: not-allowed;
		opacity: 0.55;
	}
	.lyrics-compact-chip {
		display: none;
		align-items: center;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: color-mix(in srgb, var(--rb-orange) 18%, var(--rb-panel-raised));
		color: var(--rb-orange);
		font-family: var(--rb-font);
		font-size: 8px;
		letter-spacing: 0.04em;
		line-height: 1.2;
		padding: 2px 5px;
		white-space: nowrap;
	}
	@media (max-height: 799px) {
		.lyrics-compact-chip {
			display: inline-flex;
		}
	}
	/* MIDI label: LIVE status button. grey = unsupported/denied/idle,
	 * amber pulse = permission prompt pending, green = mapped device up. */
	.midi-label {
		background: transparent;
		border: none;
		padding: 0;
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		letter-spacing: 0.08em;
		line-height: 1;
		cursor: pointer;
	}
	.midi-label.st-grey {
		color: var(--rb-text-dim);
		opacity: 0.6;
	}
	.midi-label.st-grey:hover {
		opacity: 1;
	}
	.midi-label.st-green {
		color: var(--rb-green);
		opacity: 1;
	}
	.midi-label.st-red {
		color: var(--rb-red);
		opacity: 1;
	}
	.midi-glyph {
		margin-left: 3px;
		vertical-align: middle;
		flex: none;
	}
	.midi-label.st-amber {
		color: var(--rb-orange);
		opacity: 1;
		animation: midi-pulse 1s ease-in-out infinite;
	}
	@keyframes midi-pulse {
		0%,
		100% {
			opacity: 1;
		}
		50% {
			opacity: 0.35;
		}
	}

	.free-badge {
		/* Pin 4dec889975f8: hide the Free badge until paid tiers exist. */
		display: none;
		background: var(--rb-yellow);
		color: #14171d;
		font-size: var(--rb-fs-label);
		font-weight: 600;
		border-radius: 2px;
		padding: 1px 6px;
		line-height: 1.4;
	}

	.master-slider-wrap {
		display: flex;
		flex-direction: column;
		flex: 0 0 auto;
		gap: 2px;
	}
	.master-slider {
		position: relative;
		width: 80px;
		height: 14px;
		cursor: ew-resize;
		touch-action: none;
		outline: none;
		flex: 0 0 auto;
	}
	.output-health-bar {
		width: 80px;
		height: 1px;
		flex: 0 0 auto;
		background: transparent;
	}
	.output-health-bar.ok {
		background: var(--rb-accent);
		opacity: 0.5;
	}
	.output-health-bar.dead {
		/* --rb-danger is never defined (see StemsPrompt.svelte); --rb-red is the
		   palette's real danger colour (theme.css). */
		background: var(--rb-red, #e55);
		opacity: 1;
		height: 2px;
		margin-top: -0.5px;
	}
	.output-health-bar.unknown {
		background: var(--rb-text-dim);
		opacity: 0.25;
	}
	.output-health-fault {
		display: flex;
		align-items: center;
		gap: 6px;
		max-width: 280px;
		font-size: 10px;
		line-height: 1.2;
		color: var(--rb-red, #e55);
	}
	.output-health-fault-copy {
		flex: 1 1 auto;
	}
	.output-health-switch-btn {
		flex: 0 0 auto;
		font-size: 10px;
		padding: 1px 6px;
		border: 1px solid currentColor;
		background: transparent;
		color: inherit;
		cursor: pointer;
	}
	.output-health-switch-btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.master-track {
		position: absolute;
		left: 0;
		right: 0;
		top: 50%;
		height: 3px;
		margin-top: -1.5px;
		background: var(--rb-inset);
		border: 1px solid var(--rb-border);
	}
	.master-fill {
		position: absolute;
		left: 0;
		top: 50%;
		height: 3px;
		margin-top: -1.5px;
		background: var(--rb-accent);
	}
	.master-thumb {
		position: absolute;
		top: 3px;
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--rb-chrome);
		border: 1px solid var(--rb-border);
	}
	.master-takeover-ghost {
		position: absolute;
		top: 3px;
		width: 8px;
		height: 8px;
		border: 1px dashed #f2b84b;
		border-radius: 50%;
		pointer-events: none;
	}
	.master-slider:focus-visible .master-thumb {
		box-shadow: 0 0 4px var(--rb-accent-glow);
	}

	.clock {
		font-size: 11px;
		color: var(--rb-text);
		font-variant-numeric: tabular-nums;
	}
	/* SETNOTE-6340g: holds the toggle's size so the bar does not shift when it is upgraded. */
	set-notes-toggle {
		display: inline-flex;
		flex: 0 0 22px;
		height: 20px;
	}
	/* The traffic-light inset and drag region come from the shell (lib/shell/titlebar-inset.css, #16454). */

	a.mode-card:focus-visible {
		/* A11Y-11403: keyboard focus ring paired with this file's outline reset. */
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
	}
	.master-slider:focus-visible {
		/* A11Y-11403: keyboard focus ring paired with this file's outline reset. */
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
	}

	/* A11Y-11811: reduced motion (OS or Appearance); mirrors app.css. */
	@media (prefers-reduced-motion: reduce) {
		:where(*) {
			animation-duration: 0.01ms;
			animation-iteration-count: 1;
			transition-duration: 0.01ms;
		}
	}
	:global(html[data-reduce-motion]) :where(*) {
		animation-duration: 0.01ms;
		animation-iteration-count: 1;
		transition-duration: 0.01ms;
	}

	.lighting-chip {
		font-size: 11px;
		padding: 0 6px;
		border-radius: 4px;
		opacity: 0.85;
		white-space: nowrap;
	}
	.lighting-on {
		color: var(--ok, #4caf50);
	}
	.lighting-no_feed {
		color: var(--warn, #e0a030);
	}
</style>
