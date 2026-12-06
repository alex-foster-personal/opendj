<script lang="ts">
	import '../app.css';
	import '$lib/rb/theme.css';
	import '$lib/shell/admin-shell.css';
	import '$lib/shell/titlebar-inset.css';
	import { isReplayBuild } from '$lib/odj/odj-mode';
	import { onMount, setContext } from 'svelte';
	import { afterNavigate, goto } from '$app/navigation';
	import { settleParkedGigEngine } from '$lib/rb/gig-engine-park';
	import { installGigLeaveHandle, syncGigKeptPlaying } from '$lib/rb/gig-leave-guard.svelte';
	import { page } from '$app/stores';
	import ToastStack from '$lib/components/rb/ToastStack.svelte';
	import { announcer } from '$lib/a11y/announce';
	import { health, pushToast, refreshHealth, TOAST_DEFAULT_MS, toasts } from '$lib/stores.svelte';
	import { selectVisibleToasts } from '$lib/toast-tray-policy';
	import BannerWarning from '$lib/components/BannerWarning.svelte';
	import EngineReconnectBanner from '$lib/components/EngineReconnectBanner.svelte';
	import { connectShellEngineState } from '$lib/rb/engine-connection.svelte';
	import {
		isSettingsOverlayOpen,
		loadSettingsOverlay,
		prefetchSettingsOverlay
	} from '$lib/components/settings/settings-overlay-loader';
	import {
		isStageOverlayOpen,
		loadStageOverlay,
		prefetchStageOverlay
	} from '$lib/components/lyrics/stage-overlay-loader';
	import UserBauble from '$lib/components/UserBauble.svelte';
	import LibraryTopBar from '$lib/components/library/LibraryTopBar.svelte';
	import AccountOverlay from '$lib/components/account/AccountOverlay.svelte';
	import SignInOverlay from '$lib/components/account/SignInOverlay.svelte';
	import {
		installHotkeysOverlayHotkeys,
		isHotkeysOverlayOpen,
		loadHotkeysOverlay,
		prefetchHotkeysOverlay
	} from '$lib/components/rb/hotkeys/install-hotkeys-overlay';
	import { deferSetNotesHost } from '$lib/set-notes/loader';
	import QuitConfirmOverlay from '$lib/components/shell/QuitConfirmOverlay.svelte';
	import { ensureEarlyShellQuitGate, installQuitGate } from '$lib/shell/quit-gate';

	ensureEarlyShellQuitGate();
	import PreflightScreen from '$lib/components/preflight/PreflightScreen.svelte';
	import {
		LIBRARY_ATTACHED_CHECK_ID,
		checkPreflight,
		preflightGate,
		shouldBlockOnPreflight
	} from '$lib/preflight/preflight.svelte';
	import { bootGateYielded } from '$lib/overlays/overlay-stack';
	import { shouldAutoOpenEmptyLibrarySetup } from '$lib/preflight/fresh-install';
	import { shouldShowPreflightStrip } from '$lib/preflight/boot-copy';
	import { accountOverlay } from '$lib/account/overlay.svelte';
	import { signInOverlay } from '$lib/auth/sign-in-overlay.svelte';
	import { runFirstRunGate } from '$lib/setup/first-run-gate.svelte';
	import { openSetupOverlay, setupOverlay } from '$lib/setup/overlay.svelte';
	import { settingsOverlay } from '$lib/settings/overlay.svelte';
	import { finalSetupRefusal } from '$lib/setup/setup-api';
	import { SETUP_HOST_ROUTE, SETUP_ROUTE } from '$lib/setup/run-setup';
	import { preserveUrlSearchOnRedirect } from '$lib/setup/wizard-rules';
	import { installBootLandingRedirect } from '$lib/rb/boot-landing';
	import { readBootStampMirror, touchLastGigAt } from '$lib/rb/last-gig-stamp';
	import { performanceContextFromSearch } from '$lib/rb/app-mode';
	import {
		isLibraryWorkspaceRoutePath,
		isOjSkillsRoutePath,
		isSecondScreenRoutePath,
		isPerformanceRoutePath,
		isTrackifyRoutePath,
		rootLayoutRunsMainWindowLoops
	} from '$lib/rb/performance-preset';
	import { refreshReduceMotionFromDisk, setAppMode, uiPrefs } from '$lib/rb/prefs.svelte';
	import {
		applyReducedMotionAttr,
		setReduceMotionPref,
		watchReducedMotionMedia
	} from '$lib/motion/reduced-motion';
	import { SHELL_NAV_CONTEXT, sidebarNavLinks, type ShellNav } from '$lib/shell/sidebar-nav';
	import { startAppInstruments } from '$lib/rb/app-init';
	import { installShellCommandPoll } from '$lib/rb/shell-commands';
	import { installShellNavigationPoll } from '$lib/rb/shell-navigation';
	import { backstageEnabled } from '$lib/shell/backstage-flag';
	import { buildFlags } from '$lib/api/store-build.svelte';
	import { cmdkV2Enabled } from '$lib/rb/cmdk-flag';
	import { installSettingsHotkeys } from '$lib/settings/hotkeys';
	import {
		isRunButtonActionPending,
		runButtonAction,
		runButtonActionGate
	} from '$lib/ui/run-button-action';
	import { connect as connectEventsBus, subscribeKind } from '$lib/api/events-bus';
	import { capabilities } from '$lib/api/capabilities.svelte';
	import { entitlements } from '$lib/api/entitlements.svelte';
	import BuildIdentity from '$lib/components/rb/BuildIdentity.svelte';
	import BrandLaunch from '$lib/components/BrandLaunch.svelte';
	import BootGlass from '$lib/launch/BootGlass.svelte';
	import { noteLaunchMilestone, openLaunchModeGate, startLaunch } from '$lib/launch/launch-state.svelte';
	import { resolveLaunchEnable } from '$lib/launch/launch-enable';
	import { nativeShellKind } from '$lib/shell/native-shell';
	import { prefersReducedMotion } from '$lib/motion/reduced-motion';
	import { bootTracksPrefetch } from '$lib/rb/library-boot-hydration';
	import type { Component } from 'svelte';
	import { deferFeedbackPinShell } from '$lib/rb/feedback-pin-shell-boot';
	import { bootScheduler } from '$lib/rb/boot-scheduler';
	import { deferLoad } from '$lib/assistant/sidebar-toggle';
	import FeedbackPinTopbarControls from '$lib/components/rb/FeedbackPinTopbarControls.svelte';
	import { installSingleHoverTooltip } from '$lib/ui/single-hover-tooltip';

	const visibleToasts = $derived(selectVisibleToasts(toasts));
	const replayShell = isReplayBuild();

	if (!replayShell) {
		void import('$lib/audio-engine/engine-bridge').then((bridge) => bridge.installAudioEngineBridge());
	}

	let { children } = $props();

	// PERFMODE-16116: a Gig left for a backstage page kept playing; settle it on the next real destination.
	afterNavigate(({ to }) => {
		if (to !== null) settleParkedGigEngine(to.url.pathname);
		// GIGLEAVE-16473: the green RETURN TO GIG follows whether a kept set still plays.
		syncGigKeptPlaying();
	});

	// The comment-pin layer (markers, the reopened card, the draft bubble) and
	// the topbar pin button are imported inside a deferred boot task, like the
	// consent dialog: static imports charged them, the feedback store and its
	// helpers to the library page's first-paint budget (#3892 put it at 268,926
	// against 258,048). Nothing is lost by the wait: the layer is what hydrates
	// the store, and until it has, the store reports 'unknown' and arming is a
	// no-op, so the button could only have said "probing" and done nothing.
	// The `m` hotkey is installed by the same task for the same reason: arming
	// is a no-op before the layer has hydrated the store, so an earlier
	// listener could only have swallowed the key and done nothing with it.
	let FeedbackPinLayer: Component | null = $state(null);
	let FeedbackPinShellButton: Component | null = $state(null);
	let FeedbackDock: Component | null = $state(null);
	/** LAUNCH-MON16 start menu, loaded only when the launch screen plays. */
	let StartMenu: Component | null = $state(null);
	/** Why the pin shell never arrived, or null while it is loading or loaded. */
	let pinShellError: string | null = $state(null);

	const navLinks = $derived(sidebarNavLinks(uiPrefs.show_dev_ui));
	/** shell.backstage (default OFF): the Backstage sidebar replaces the flat list. */
	const backstageOn = $derived(backstageEnabled());
	// Lazy so the flag-off default keeps the "library" initial-load bundle budget.
	let BackstageNav = $state<typeof import('$lib/shell/BackstageNav.svelte').default>();
	$effect(() => {
		if (replayShell) return;
		if (backstageOn) void import('$lib/shell/BackstageNav.svelte').then((m) => (BackstageNav = m.default));
	});
	// #9467: the v2 Cmd K palette on every route. Lazy so neither the bar nor its
	// wiring is charged to any route's first load; loads only once cmdk.v2 is declared on.
	let CommandPaletteHost = $state<
		typeof import('$lib/components/rb/CommandPaletteHost.svelte').default | null
	>(null);
	let commandPaletteRequested = false;
	$effect(() => {
		if (replayShell) return;
		if (commandPaletteRequested || (buildFlags.loaded && !cmdkV2Enabled())) return;
		commandPaletteRequested = true;
		void import('$lib/components/rb/CommandPaletteHost.svelte').then(
			(m) => {
				CommandPaletteHost = m.default;
			},
			(error: unknown) => {
				console.warn('[cmdk] palette failed to load', error);
			}
		);
	});
	setContext<ShellNav>(SHELL_NAV_CONTEXT, {
		get links() {
			return navLinks;
		},
		selectMode: setAppMode
	});

	// /performance is a pixel-faithful full-window rekordbox clone; it must
	// bypass the app shell (sidebar/topbar/padding) - RECON-FRONTEND 5,
	// option (a). Toasts stay global as the app-wide error surface.
	const isPerformance = $derived(isPerformanceRoutePath($page.url.pathname));
	const isTrackify = $derived(isTrackifyRoutePath($page.url.pathname));
	// LIBWS-01: Library mode's Crate Desk is full-window too, on the same
	// browser chrome as Gig.
	const isLibraryWorkspace = $derived(isLibraryWorkspaceRoutePath($page.url.pathname));
	const isSecondScreen = $derived(isSecondScreenRoutePath($page.url.pathname));
	const isOjSkillsWindow = $derived(isOjSkillsRoutePath($page.url.pathname));
	const isFullBleedRoute = $derived(
		isPerformance || isTrackify || isLibraryWorkspace || isSecondScreen || isOjSkillsWindow
	);

	/** The assistant's door, loaded by a deferred boot task; see the template note. */
	let AgentSidebarMount: typeof import('$lib/components/assistant/AgentSidebarMount.svelte').default | null =
		$state(null);

	// OJ is mirrored on every main-window route. The performance installer has
	// priority over this fallback, independent of the current route pathname.
	$effect(() => {
		if (replayShell || !rootLayoutRunsMainWindowLoops($page.url.pathname)) return;
		let disposed = false;
		let stop: (() => Promise<void>) | null = null;
		void import('$lib/assistant/oj-ui-mirror')
			.then((module) => {
				if (!disposed) stop = module.installOjUiMirror();
			})
			.catch((error: unknown) => {
				if (!disposed)
					pushToast('OJ state mirror failed to load. Reload the page to retry.', 'error', TOAST_DEFAULT_MS, error);
			});
		return () => {
			disposed = true;
			void stop?.();
		};
	});

	const setupOpen = $derived(setupOverlay.open);
	// The wizard component also draws the "Setup incomplete" note, which lives
	// in the state AFTER a close (`open` false, `incomplete` true), so the
	// mount guard below has to cover that state or the note can never render
	// (Codex review of #3862 at 1ac37b0c, P2).
	const setupMounted = $derived(setupOverlay.open || setupOverlay.incomplete);
	// The first-run wizard is a separate chunk (see the bundle-budget note on
	// SetupOverlay), and the request for it starts only when the wizard
	// mounts: a normal library boot never fetches it, which is what the
	// budget's library surface (the files first paint downloads) measures. An
	// import() at script level would start the fetch on every boot before
	// `setupMounted` was consulted (Codex review of #3862 at 1fb0cc41, P1).
	// The promise is kept once made, so a close and reopen awaits the same
	// load rather than a second request.
	//
	// A chunk that cannot be fetched (a stale client after a deploy, a dropped
	// connection) must not strand first run: `setupOpen` makes the preflight
	// gate yield to the wizard, so a rejected promise left in place would show
	// nothing at all, and reopening would await the same rejection. So the
	// failure is reported the way the pin shell's is (an error toast, which
	// also reaches the client-error log with the cause attached), and the
	// await below renders a retry surface from its catch branch.
	type SetupOverlayModule = typeof import('$lib/components/setup/SetupOverlay.svelte');
	let setupOverlayModule: Promise<SetupOverlayModule> | null = null;
	function loadSetupOverlay(): Promise<SetupOverlayModule> {
		if (setupOverlayModule === null) {
			setupOverlayModule = import('$lib/components/setup/SetupOverlay.svelte');
			setupOverlayModule.catch((error: unknown) => {
				const message = error instanceof Error ? error.message : String(error);
				pushToast(`Setup failed to load: ${message}`, 'error', TOAST_DEFAULT_MS, error);
			});
		}
		return setupOverlayModule;
	}
	// The retry is a fresh document, not a second import(): the browser keeps
	// a failed module fetch in its module map, so re-importing the same URL
	// rejects again without touching the network (measured in Chromium, Thu 24
	// Sep 2026: the second import() put no request on the wire). /setup is the
	// door that reopens the wizard in the new document, and in the stale-deploy
	// case the new document also carries the new chunk URLs.
	let setupRetryAction = $state<string | null>(null);
	const setupRetryGate = runButtonActionGate(
		() => setupRetryAction,
		(value) => {
			setupRetryAction = value;
		}
	);

	function retrySetupOverlay(): void {
		void runButtonAction(setupRetryGate, 'setup-retry', () => {
			window.location.assign(SETUP_ROUTE);
		});
	}
	// The hotkeys cheatsheet, the stage view and Set notes are lazy chunks with one
	// failure shape: an error toast naming the overlay, raised again on every
	// open that fails (each loader forgets a failed attempt).
	function overlayLoadFailureReporter(overlay: string): (error: unknown) => void {
		return (error: unknown): void => {
			const message = error instanceof Error ? error.message : String(error);
			pushToast(
				`${overlay} failed to load: ${message}. Reload the page to retry.`,
				'error',
				TOAST_DEFAULT_MS,
				error
			);
		};
	}
	const reportHotkeysOverlayLoadFailure = overlayLoadFailureReporter('Hotkeys overlay');
	const reportStageOverlayLoadFailure = overlayLoadFailureReporter('Stage view');
	const reportSettingsOverlayLoadFailure = overlayLoadFailureReporter('Settings');

	const yieldBootGate = $derived(
		bootGateYielded({
			setup: setupOpen,
			settings: settingsOverlay.open,
			account: accountOverlay.open,
			signIn: signInOverlay.open
		})
	);
	const blockOnPreflight = $derived(shouldBlockOnPreflight(preflightGate.status, yieldBootGate));
	const hideCheckIds = $derived(
		setupOpen && preflightGate.checks.some((check) => check.id === LIBRARY_ATTACHED_CHECK_ID)
			? [LIBRARY_ATTACHED_CHECK_ID]
			: []
	);
	// Issue #2653: keep the non-blocking strip up while library-attached still
	// needs setup, even after the boot gate cleared on a dismissed-empty pass.
	const showPreflightIndicator = $derived(
		shouldShowPreflightStrip(blockOnPreflight, preflightGate.cleared, preflightGate.checks)
	);

	// Keep html[data-theme] in sync (prefs module also applies on load/set).
	$effect(() => {
		if (replayShell) return;
		if (typeof document === 'undefined') return;
		document.documentElement.dataset.theme = uiPrefs.theme;
		document.documentElement.style.colorScheme = uiPrefs.theme;
	});

	// A11Y-11811: html[data-reduce-motion] follows the OS media query OR the Appearance pref.
	$effect(() => {
		if (replayShell) return;
		if (typeof document === 'undefined') return;
		setReduceMotionPref(uiPrefs.reduce_motion);
		applyReducedMotionAttr(document.documentElement);
		const offMedia = watchReducedMotionMedia(() => applyReducedMotionAttr(document.documentElement));
		const offPrefs = subscribeKind('ui_prefs', () => void refreshReduceMotionFromDisk());
		return () => {
			offMedia();
			offPrefs();
		};
	});

	// OPS-10 launch screen: the engine's first answer is a real milestone.
	$effect(() => {
		if (health.lastOkAt !== null) noteLaunchMilestone('engine_health');
	});

	// The events socket exists on the engine only. Connecting against a legacy
	// boot buys nothing but a reconnect loop against a route that is not there,
	// so the bus waits for the probe. connect() is idempotent, and this effect
	// re-runs if a later probe finally identifies an engine, so a daemon that
	// was down at page load still gets a bus without any polling here.
	$effect(() => {
		if (replayShell) return;
		if (!capabilities.events) return;
		// One bus for the page lifetime: never torn down on navigation.
		connectEventsBus();
	});

	// PERFMODE-11: stamp Gig activity at most once per minute without blocking paint.
	$effect(() => {
		if (replayShell) return;
		if (!isPerformance) return;
		// PERFMODE-16456: Practice shares the route but is not a gig.
		if (performanceContextFromSearch($page.url.search) === 'practice') return;
		touchLastGigAt();
	});

	/**
	 * THE first-run gate, at the root so there is exactly one of it.
	 *
	 * It used to live on the library page, which meant the ask only existed on
	 * one route and only over an empty table. Setup is now an OVERLAY, so the
	 * gate raises it and puts the performance view behind it -- the app the
	 * user just installed, visible, with one step left.
	 *
	 * The daemon decides, not the browser: `should_show_wizard` is computed
	 * engine-side (and is already false for a developer checkout), so a
	 * reload, a second tab and an agent all get the same answer. The rule
	 * itself lives in $lib/setup/first-run, under test.
	 */
	function openSetupForFirstRun(): void {
		openSetupOverlay();
		// Already on a performance route (the packaged shell's landing
		// route) means no navigation at all; the overlay is simply raised.
		if (!isPerformance) void goto(preserveUrlSearchOnRedirect(SETUP_HOST_ROUTE, $page.url.search));
	}

	function raiseSetupOnFirstRun(): void {
		void runFirstRunGate().then((show) => {
			if (show !== true) return;
			// A probe started before dismissal can resolve after the operator
			// walked away. Honour that close instead of reopening.
			if (setupOverlay.holdEmptyReopen) return;
			openSetupForFirstRun();
		});
	}

	// Empty-library auto-open. holdEmptyReopen blocks the stale `fail` that
	// is still on screen for one poll after Skip or Start playing (#3422).
	$effect(() => {
		if (replayShell) return;
		if (isSecondScreen) return;
		if (isOjSkillsWindow) return;
		const open = shouldAutoOpenEmptyLibrarySetup(
			preflightGate.checks,
			setupOpen,
			setupOverlay.holdEmptyReopen
		);
		if (!open || finalSetupRefusal() !== null) return;
		openSetupForFirstRun();
	});

	// Poll while the incomplete note is up, same 3s cadence as the boot gate.
	$effect(() => {
		if (replayShell) return;
		if (!setupOverlay.incomplete) return;
		void checkPreflight();
		const preflightId = setInterval(() => void checkPreflight(), 3_000);
		return () => clearInterval(preflightId);
	});

	// Run as soon as the client router is live; onMount alone is too late for
	// domcontentloaded e2e and causes a visible library flash on cold open.
	$effect(() => {
		if (replayShell) return;
		if (typeof window === 'undefined') return;
		installBootLandingRedirect({
			goto,
			getPathname: () => $page.url.pathname,
			getSearch: () => $page.url.search,
			readBootStamp: readBootStampMirror
		});
	});

	onMount(() => {
		if (replayShell) return () => {};
		// THE capability probe: one health GET, before anything daemon-specific
		// decides whether it is real. Every other surface reads the answer.
		void capabilities.probe();
		// The entitlement set, once, for the same reason: `planRefusal()` is
		// read synchronously by controls all over the app, so the one request
		// behind it fires here rather than per surface. Memoized on success.
		void entitlements.load();
		// SECONDSCREEN-11713: rootLayoutRunsMainWindowLoops gates shell polls, instruments, quit, setup.
		const mainWindow = rootLayoutRunsMainWindowLoops($page.url.pathname);
		// OPS-10 / OPS-33 amended Mon 16 Nov 2026: the launch screen, every launch,
		// lifted by real readiness. It only OBSERVES the boot prefetch that
		// +layout.ts already started at module load (PERF-UI-03): nothing waits for it.
		const launchSetup = resolveLaunchEnable({
			shellKind: nativeShellKind(),
			search: window.location.search,
			pathname: window.location.pathname,
			mainWindow
		});
		// The start menu is its own chunk, fetched only when the launch screen plays
		// (it lifts after 2.4 s at the earliest), so it costs first paint nothing.
		let uninstallStartMenu: () => void = () => {};
		if (launchSetup.enabled) {
			void import('$lib/launch/start-menu-chunk').then((chunk) => {
				if (unmounted) return;
				StartMenu = chunk.StartMenu;
				uninstallStartMenu = chunk.installStartMenu(
					// Path plus search: Practice and Gig share /performance (PERFMODE-16467).
					() => $page.url.pathname + $page.url.search,
					(href) => goto(href)
				);
			}).catch((error: unknown) => {
				// RESCUE-17257: no menu can be shown, so the route already open is the mode; restore may run.
				console.error('[start-menu] the start menu chunk failed to load; opening the restore gate on the current route', error);
				openLaunchModeGate();
			});
		}
		startLaunch({ ...launchSetup, reducedMotion: prefersReducedMotion() });
		noteLaunchMilestone('engine_origin');
		const boot = bootTracksPrefetch();
		void boot.prefsPromise.finally(() => noteLaunchMilestone('ui_prefs')).catch(() => undefined);
		void boot.tracksPromise.finally(() => noteLaunchMilestone('library_rows')).catch(() => undefined);
		if (boot.indexSettled === null) noteLaunchMilestone('library_index', 'not_needed');
		else void boot.indexSettled.then(() => noteLaunchMilestone('library_index'));
		if (mainWindow) raiseSetupOnFirstRun();
		refreshHealth();
		const uninstallSettings = installSettingsHotkeys();
		const uninstallHotkeysOverlay = installHotkeysOverlayHotkeys();
		prefetchHotkeysOverlay(reportHotkeysOverlayLoadFailure);
		prefetchStageOverlay(reportStageOverlayLoadFailure);
		prefetchSettingsOverlay(reportSettingsOverlayLoadFailure);
		const uninstallQuitGate = mainWindow ? installQuitGate() : () => {};
		// Page-lifetime instruments: usage heartbeat + the DevTools perf log
		// globals the e2e latency floor reads. See $lib/rb/app-init.
		const stopInstruments = mainWindow ? startAppInstruments() : () => {};
		const uninstallShellNavigation = mainWindow ? installShellNavigationPoll() : () => {};
		const uninstallShellCommands = mainWindow ? installShellCommandPoll() : () => {};
		const uninstallGigLeave = installGigLeaveHandle((href) => goto(href));
		const disconnectEngineState = connectShellEngineState();
		let unmounted = false;
		let uninstallCommentPinHotkeys: (() => void) | null = null;
		deferFeedbackPinShell(
			(shell) => {
				if (unmounted) return;
				FeedbackPinLayer = shell.layer;
				FeedbackPinShellButton = shell.shellButton;
				FeedbackDock = shell.dock;
				uninstallCommentPinHotkeys = shell.installCommentPinHotkeys();
			},
			(error) => {
				if (unmounted) return;
				pinShellError = error instanceof Error ? error.message : String(error);
				pushToast(`Comment pins failed to load: ${pinShellError}`, 'error', TOAST_DEFAULT_MS, error);
			}
		);
		deferLoad(
			'assistant-mount:load',
			() => import('$lib/components/assistant/AgentSidebarMount.svelte'),
			(mount) => {
				noteLaunchMilestone('oj');
				if (!unmounted) AgentSidebarMount = mount.default;
			},
			(error) => {
				noteLaunchMilestone('oj');
				if (unmounted) return;
				const message = error instanceof Error ? error.message : String(error);
				pushToast(`Assistant failed to load: ${message}`, 'error', TOAST_DEFAULT_MS, error);
			},
			bootScheduler
		);
		// Set notes (SETNOTE-6340/6340b): mounts itself after boot, see set-notes/loader.ts.
		const stopSetNotes = deferSetNotesHost(overlayLoadFailureReporter('Set notes'));
		// CRASH-16130: one quiet line when crashes were recorded since last launch; its own chunk, after boot.
		if (mainWindow)
			bootScheduler.defer('crash-launch-notice', () => {
				void import('$lib/crash/crash-launch-notice')
					.then((mod) => mod.offerCrashesOnLaunch({ fetch: (url, init) => fetch(url, init), toast: (m, level) => pushToast(m, level) }))
					.catch((error: unknown) => pushToast(`Could not check for recorded crashes: ${String(error)}`, 'warn'));
			});
		const id = setInterval(refreshHealth, 30_000);
		const uninstallHoverTooltip = installSingleHoverTooltip();
		return () => {
			uninstallHoverTooltip();
			uninstallStartMenu();
			uninstallSettings();
			uninstallHotkeysOverlay();
			uninstallQuitGate();
			stopInstruments();
			uninstallShellNavigation();
			uninstallShellCommands();
			uninstallGigLeave();
			disconnectEngineState();
			unmounted = true;
			uninstallCommentPinHotkeys?.();
			stopSetNotes();
			clearInterval(id);
		};
	});
</script>

<svelte:head>
	<title>Open DJ</title>
</svelte:head>

{#if replayShell}
	{@render children()}
	<ToastStack items={visibleToasts} />
{:else if blockOnPreflight}
	<!-- PREFLIGHT-01 (#771): the boot gate. Nothing else renders until a real
	     `pass` arrives from GET /api/v1/preflight -- no skip/continue-anyway,
	     see PreflightScreen.svelte for the polling policy. While first-run
	     setup is open the gate yields so the wizard is not buried. -->
	<PreflightScreen
		mode="boot"
		blocking
		navigate={goto}
		pathname={$page.url.pathname}
		hideCheckIds={hideCheckIds}
	/>
{:else}

{#if health.bindWarning}
	<BannerWarning message={health.bindWarning} />
{/if}
<EngineReconnectBanner />

{#if isFullBleedRoute}
	<!-- Nothing but the route: the way out of /performance is the top bar's
	     mode picker (Library). Library mode's Crate Desk at / is full-bleed
	     too (LIBWS-01), so its top bar's Pages menu carries the sidebar links. -->
	{@render children()}
{:else}
<!-- WEBUI-ADMIN-01: backstage pages wear the product: .perf-root carries the
     rb skin tokens, admin-shell.css maps the old shell tokens onto them, and
     the bar is Library's own (mode selector first, MORE PAGES). Engine
     internals (lock holder, bind host) live in GET /api/v1/health and on the
     backstage Health page, not in the header. -->
<div class="admin-shell perf-root" class:with-backstage-nav={backstageOn && BackstageNav} data-testid="admin-shell">
	<div class="admin-topbar">
		<LibraryTopBar />
		<div class="admin-topbar-tail">
			<FeedbackPinTopbarControls />
			{#if FeedbackPinShellButton}
				<FeedbackPinShellButton />
			{:else if pinShellError}
				<span
					class="fb-shell-pin-slot fb-shell-pin-failed"
					role="img"
					aria-label="Comment pins failed to load"
					title={`Comment pins failed to load: ${pinShellError}. Reload the page to retry.`}>!</span
				>
			{:else}
				<!-- Holds the button's 28px so the topbar does not shift when it arrives. -->
				<span class="fb-shell-pin-slot" aria-hidden="true"></span>
			{/if}
			<UserBauble />
		</div>
	</div>
	{#if backstageOn && BackstageNav}
		<aside class="sidebar">
			<BackstageNav showDev={uiPrefs.show_dev_ui} url={$page.url} />
		</aside>
	{/if}
	<main class="content">
		{@render children()}
	</main>
	<!-- The bottom tray: the build identity, out of the header. -->
	<footer class="app-tray" aria-label="status tray">
		<BuildIdentity />
	</footer>
</div>
{/if}

{/if}

{#if showPreflightIndicator}
	<PreflightScreen
		mode="boot"
		blocking={false}
		navigate={goto}
		pathname={$page.url.pathname}
		hideCheckIds={hideCheckIds}
	/>
{/if}

<!-- Settings: mounted at the root so it works on /performance too, but only
     while open, from a lazy chunk (see settings-overlay-loader.ts). Opening it
     yields the blocking boot gate at once, so while a cold chunk is in flight
     the setup backdrop covers the app in its place (Sol + Codex P2, PR #6829). -->
{#if isSettingsOverlayOpen()}
	{#await loadSettingsOverlay(reportSettingsOverlayLoadFailure)}
		<div class="setup-load-backdrop" role="presentation">
			<div class="setup-load-pending" role="status" aria-label="Settings is loading">Loading settings&hellip;</div>
		</div>
	{:then { default: SettingsOverlay }}
		<SettingsOverlay />
	{:catch}
		<!-- Already reported as an error toast by reportSettingsOverlayLoadFailure. -->
	{/await}
{/if}
<!-- STAGE lyric view: mounted at the root so it survives navigation, but only
     while open, from a lazy chunk (see stage-overlay-loader.ts). -->
{#if isStageOverlayOpen()}
	{#await loadStageOverlay(reportStageOverlayLoadFailure) then { default: StageOverlay }}
		<StageOverlay />
	{:catch}
		<!-- Already reported as an error toast by reportStageOverlayLoadFailure. -->
	{/await}
{/if}
<!-- The first-run wizard, over whatever route is on screen. Mounted at the
     root for the same reason SettingsOverlay is: /performance bypasses the app
     shell, and the one surface a brand new user meets cannot be missing there
     of all places. Imported lazily (the payback named in
     scripts/bundle-budget.mjs): the wizard renders only while the overlay is
     open or has just been dismissed with an empty library (the incomplete
     note), and its own effects early-return while closed, so keeping it off
     the first paint changes nothing a user or an agent can observe while it
     is closed. While it is OPEN and the chunk is still in flight, the
     backdrop below covers the app: `setupOpen` has already yielded the boot
     gate, so without it a fresh install could use the app for the length of
     the download (Codex review of #3862 at 079105b3, P2). -->
{#if setupMounted}
	{#await loadSetupOverlay()}
		<div class="setup-load-backdrop" role="presentation">
			<div class="setup-load-pending" role="status" aria-label="Setup is loading">Loading setup&hellip;</div>
		</div>
	{:then { default: SetupOverlay }}
		<SetupOverlay />
	{:catch error}
		<!-- The chunk did not arrive. Same backdrop the wizard uses, so the ask
		     still sits over the app rather than vanishing, and one action that
		     fetches the chunk again (see retrySetupOverlay). -->
		<div class="setup-load-backdrop" role="presentation">
			<div class="setup-load-failed" role="alertdialog" aria-label="Setup failed to load">
				<p class="setup-load-failed-reason">
					Setup failed to load: {error instanceof Error ? error.message : String(error)}
				</p>
				<button
					type="button"
					class="setup-load-retry"
					onclick={retrySetupOverlay}
					disabled={isRunButtonActionPending(setupRetryGate)}
					aria-busy={isRunButtonActionPending(setupRetryGate, 'setup-retry')}
				>
					Reload and retry
				</button>
			</div>
		</div>
	{/await}
{/if}
<!-- The account panel, mounted at the root for the same reason as the two
     above: the user bauble is drawn on /performance too, and its Account door
     must open something there. -->
<AccountOverlay />
<SignInOverlay />
<!-- Hotkeys overlay (LIBUX-04): "/" hold and "?" toggle. Mounted at the root
     for the same reason SettingsOverlay is: /performance bypasses the app
     shell, and the cheatsheet has to work there too. -->
{#if isHotkeysOverlayOpen()}
	{#await loadHotkeysOverlay(reportHotkeysOverlayLoadFailure) then { default: HotkeysOverlay }}
		<HotkeysOverlay />
	{:catch}
		<!-- Already reported as an error toast by reportHotkeysOverlayLoadFailure. -->
	{/await}
{/if}
<QuitConfirmOverlay />
<!-- At the root so every route, full-bleed or not, gets the v2 Cmd K palette (#9467). -->
{#if CommandPaletteHost && cmdkV2Enabled() && !blockOnPreflight}
	<CommandPaletteHost />
{/if}
<!-- The assistant (Cmd+I, AISIDE-7892j): at the root so full-bleed routes get it
     too. Imported by a deferred boot task, so it and its flag read cost first
     paint nothing; the mount shows nothing unless `assistant.sidebar` is on. -->
{#if AgentSidebarMount && !isOjSkillsWindow}
	<AgentSidebarMount />
{/if}
<!-- The diagnostics consent dialog (OBS-05) is mounted by $lib/telemetry-consent
     from a deferred boot task, so neither it nor its module is on the
     first-paint path or in the library page's bundle budget. -->

<ToastStack items={visibleToasts} />
<div
	class="a11y-announcer-sr-only"
	aria-live="polite"
	aria-atomic="true"
	data-testid="a11y-announcer"
	use:announcer
></div>
<!-- OJ-SKILLS: the skills editor window is a tool window; the launch, start menu and feedback
     layers belong to the main window and would cover its footer. -->
{#if !isOjSkillsWindow}
	{#if FeedbackPinLayer}
		<FeedbackPinLayer />
	{/if}
	{#if FeedbackDock}
		<FeedbackDock />
	{/if}
	{#if StartMenu}
		<StartMenu />
	{/if}
	<BrandLaunch />
	<BootGlass />
{/if}

<style>
	.app-tray {
		grid-column: 1 / -1;
		display: flex;
		align-items: center;
		min-height: 20px;
		padding: 0 0.35rem;
		background: var(--rb-panel);
		border-top: 1px solid var(--rb-border);
	}
	/* Same box as FeedbackPinShellButton's .fb-shell-pin, empty until it loads. */
	.fb-shell-pin-slot {
		flex: none;
		width: 28px;
		height: 28px;
	}
	.fb-shell-pin-failed {
		display: grid;
		place-items: center;
		color: var(--danger);
		font-weight: 700;
		cursor: help;
	}
	/* Same box and layer as SetupOverlay's .su-backdrop / .su-panel, minus the
	   wizard: what the user sees when the wizard's chunk could not be fetched. */
	.setup-load-backdrop {
		position: fixed;
		inset: 0;
		z-index: 380;
		display: flex;
		align-items: center;
		justify-content: center;
		padding: 3vh 1rem;
		background: rgba(0, 0, 0, 0.55);
	}
	.setup-load-pending {
		padding: 1rem 1.5rem;
		border: 1px solid var(--border, #2a3140);
		border-radius: 8px;
		background: var(--surface, #121720);
		color: var(--muted, #9aa4b2);
	}
	.setup-load-failed {
		display: grid;
		gap: 0.75rem;
		max-width: 32rem;
		padding: 1.25rem 1.5rem;
		border: 1px solid var(--danger);
		border-radius: 8px;
		background: var(--surface, #121720);
	}
	.setup-load-failed-reason {
		margin: 0;
		color: var(--danger);
	}
	.setup-load-retry {
		justify-self: start;
	}
	/* SETNOTE-6340g: holds the toggle's size so the bar does not shift when it is upgraded. */
	set-notes-toggle {
		display: inline-flex;
		flex: 0 0 22px;
		height: 20px;
	}
	.a11y-announcer-sr-only {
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
</style>
