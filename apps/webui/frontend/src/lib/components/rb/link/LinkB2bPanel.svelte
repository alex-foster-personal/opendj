<script lang="ts">
	/**
	 * LINK-20 / LINK-40 / LINK-41: the B2B panel the top bar LINK button opens
	 * (loaded on first open, like the beat FX rack). Mock v5 layout, the session
	 * tempo with the approved nudge and ramp controls (LINK-40), Take over /
	 * Follow, then the plumbing folded under Details (readouts, the connection
	 * fields, Link paths). Every action is a typed dispatcher command through
	 * `send` (`link_session`, `link_role`, and the deck's own `tempo`), or a
	 * link-session-tempo call that `window.musicDjToolsLinkTempo` also reaches.
	 * Internals (env vars, ports, URLs) live in titles only, never in labels.
	 *
	 * B2BNEAR-01 (the maintainer, Sun 11 Oct 2026): two tabs. LINK is Ableton Link only (any Link app,
	 * a peer COUNT, never names; its readouts read ONE source, the engine's Link state, see
	 * `linkFacts`). B2B PARTNER is the Open DJ partner: nearby Ask / Reconnect, the code,
	 * the session, and Forget. Each active thing has its own leave: Leave Link, End B2B
	 * session, Forget <partner>. Agents: `window.musicDjToolsB2b.showTab('link' | 'b2b' | 'decks')`.
	 * B2BDECKS-01 (the maintainer, Mon 12 Oct 2026): a third tab, THEIR DECKS, the other DJ's decks read-only.
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import {
		effectiveLockState,
		linkDisconnectedReason,
		linkLockChip,
		linkReadouts
	} from '$lib/rb/link/link-view';
	import {
		dragPanelPosition,
		linkTransportRows,
		linkTransportUnknownLine,
		linkTransportWarnings,
		type LinkTransportRow
	} from '$lib/rb/link/link-panel-view';
	import { linkPanelChip } from '$lib/rb/link/link-people';
	import { currentPeopleRows } from '$lib/rb/link/link-people.svelte';
	import { b2bName, saveB2bName } from '$lib/rb/link/b2b-name.svelte';
	import { joinLinkWithoutPartner, leaveLink } from './b2b-join';
	import {
		linkSessionTempo,
		linkSessionTempoBlockReason,
		nudgeSessionTempo,
		rampSessionTempo,
		stopSessionTempo
	} from '$lib/rb/link/link-session-tempo.svelte';
	import {
		LINK_BPM_MAX,
		LINK_BPM_MIN,
		LINK_NUDGE_STEPS,
		LINK_RAMP_BAR_CHOICES,
		rampProgress
	} from '$lib/rb/link/link-session-tempo-math';
	import { linkBeatNow } from '$lib/rb/link/link-beat-now';
	import { getLinkTransports } from './link-transports-api';
	import { linkPanelUi } from './link-panel-ui.svelte';
	import B2BPairing from './B2BPairing.svelte';
	import B2BDemoButton from './B2BDemoButton.svelte';
	import { b2bDemo } from '$lib/rb/link/b2b-demo.svelte';
	import type { LinkPanelCommand } from './link-commands';
	import LinkPhaseMeter from './LinkPhaseMeter.svelte';
	import LinkTurnButton from './LinkTurnButton.svelte';
	import LinkPersonMeter from './LinkPersonMeter.svelte';
	import { setPeerUrl } from '$lib/rb/link/b2b-peer.svelte';
	import { onDestroy, onMount } from 'svelte';
	import {
		forgetPairing,
		getPairing,
		type B2bPairing as B2bPairingStatus
	} from './b2b-pairing-api';
	import { pathLabel } from './b2b-pairing-view';
	import B2bNearby from './B2bNearby.svelte';
	import B2bMulticastNotice from './B2bMulticastNotice.svelte';
	import LinkRelayStatus from './LinkRelayStatus.svelte';
	import B2bInternetPairing from './B2bInternetPairing.svelte';
	import LinkRoomOutput from './LinkRoomOutput.svelte';
	import BoothSection from '$lib/components/rb/booth/BoothSection.svelte';
	import {
		activeFromPage,
		defaultTab,
		leaveControls,
		linkAppsText,
		linkFacts,
		linkFactsTitle,
		readRememberedTab,
		rememberTab,
		type LinkPanelTab
	} from './link-tabs';

	let {
		style = '',
		send,
		onclose
	}: {
		style?: string;
		send: (command: LinkPanelCommand) => unknown;
		onclose: () => void;
	} = $props();

	const lockChip = $derived(linkLockChip(linkSession));
	const readouts = $derived(linkReadouts(linkSession));
	const reason = $derived(linkDisconnectedReason(linkSession));

	// Re-read the clock once a second for the ramp progress line and PEER freshness.
	let nowMs = $state(performance.now());
	$effect(() => {
		const timer = setInterval(() => (nowMs = performance.now()), 1000);
		return () => clearInterval(timer);
	});

	// ------------------------------------------------------ people (M-12, M-14)
	const people = $derived(currentPeopleRows(nowMs));
	const chip = $derived(linkPanelChip(linkSession, people));
	const joined = $derived(linkSession.enabled);
	// the maintainer, Sat 10 Oct 2026: before linking the panel is just INVITE and JOIN (B2BPairing); once
	// linked, people, tempo and the turn button show and those two sections fold away.
	// B2BDEMO-05: the demo card stays while a demo runs (it JOINs Link), so Exit demo is always reachable.
	const demoActive = $derived(b2bDemo.status?.active === true);

	// ------------------------------------------------------ tabs + one source per fact (B2BNEAR-01)
	const facts = $derived(linkFacts(linkSession));
	let pairing = $state<B2bPairingStatus | null>(null);
	let pairingError = $state<string | null>(null);
	const paired = $derived(pairing?.paired === true);
	const partner = $derived(pairing?.peer_label ?? null);
	const controls = $derived(leaveControls({ linkOn: joined, paired, partner }));
	const demoConflictState = $derived(
		activeFromPage({ linkOn: joined, linkPeers: facts.peers, pairedWith: paired ? partner : null })
	);
	function storage(): Storage | null {
		try {
			return window.localStorage;
		} catch {
			return null;
		}
	}
	const remembered = readRememberedTab(storage());
	const tab = $derived<LinkPanelTab>(
		linkPanelUi.tab ?? defaultTab({ paired, inSession: controls.endSession }, remembered)
	);
	function pickTab(next: LinkPanelTab): void {
		linkPanelUi.tab = next;
		rememberTab(storage(), next);
	}
	async function refreshPairing(): Promise<void> {
		try {
			pairing = await getPairing();
			pairingError = null;
		} catch (error) {
			pairingError = error instanceof Error ? error.message : String(error);
		}
	}
	let partnerBusy = $state(false);
	async function forgetPartner(): Promise<void> {
		partnerBusy = true;
		try {
			pairing = await forgetPairing();
		} catch (error) {
			pairingError = error instanceof Error ? error.message : String(error);
		} finally {
			partnerBusy = false;
		}
	}
	let pairingTimer: ReturnType<typeof setInterval> | undefined;
	onMount(() => {
		void refreshPairing();
		pairingTimer = setInterval(() => void refreshPairing(), 2000);
	});
	onDestroy(() => {
		clearInterval(pairingTimer);
		linkPanelUi.tab = null;
	});

	// ------------------------------------------------------- DJ name (M-70)
	// Agent twin: `opendj api PUT /api/v1/b2b/name --json '{"name": "Peter", "source": "typed"}'`.
	let nameInput = $state('');
	let nameError = $state<string | null>(null);
	const askName = $derived(b2bName.answer !== null && b2bName.answer.needs_name);
	async function saveName(): Promise<void> {
		if (nameInput.trim() === '') {
			nameError = 'Type a name first.';
			return;
		}
		try {
			await saveB2bName(nameInput, 'typed');
			nameError = null;
		} catch (error) {
			nameError = error instanceof Error ? error.message : String(error);
		}
	}
	// ------------------------------------------------------- session tempo (LINK-40)
	const tempoBlocked = $derived(linkSessionTempoBlockReason());
	let rampTo = $state<number | null>(null);
	let rampBars = $state<number>(8);
	let tempoError = $state<string | null>(null);
	// The target field starts at the session tempo + 4 (the mock's example), once known.
	$effect(() => {
		if (rampTo === null && linkSession.bpm !== null)
			rampTo = Math.round((linkSession.bpm + 4) * 10) / 10;
	});
	function runTempo(action: () => unknown): void {
		try {
			action();
			tempoError = null;
		} catch (error) {
			tempoError = error instanceof Error ? error.message : String(error);
		}
	}
	const move = $derived(linkSessionTempo.move);
	const rampRunning = $derived(move !== null && move.kind === 'ramp');
	const progress = $derived.by(() => {
		void nowMs;
		if (move === null || move.kind !== 'ramp') return null;
		const beat = linkBeatNow(performance.now());
		return beat === null ? null : { ...rampProgress(move, beat), started: beat >= move.startBeat };
	});
	const tempoNote = $derived(
		tempoError ??
			linkSessionTempo.error ??
			(move !== null && move.kind === 'ramp'
				? progress === null || !progress.started
					? `Ramp to ${move.to.toFixed(2)} BPM over ${move.bars} bars starts on the next bar.`
					: `Ramping ${move.from.toFixed(2)} to ${move.to.toFixed(2)} BPM: bar ${progress.bar} of ${progress.bars}.`
				: (linkSessionTempo.notice ?? tempoBlocked))
	);

	// ---------------------------------------------------------------- roles

	// ------------------------------------------- connection fields (LINK-25)
	// Agent twin: `opendj api PUT /api/v1/b2b/peer --json '{"url": "...", "token": "..."}'`.
	let peerUrlInput = $state('');
	let peerTokenInput = $state('');
	let peerStatus = $state<string | null>(null);
	async function savePeer(): Promise<void> {
		try {
			const saved = await setPeerUrl(peerUrlInput.trim() || null, peerTokenInput.trim() || null);
			peerStatus =
				saved.url === null ? 'Peer cleared.' : `Peer set${saved.token_set ? ', with token' : ''}.`;
		} catch (error) {
			peerStatus = error instanceof Error ? error.message : String(error);
		}
	}

	// LINK-33: drag by the header. The spot lives in linkPanelUi (memory only),
	// so the panel reopens where it was left and a reload puts it back under LINK.
	let panelEl: HTMLDivElement | undefined = $state();
	let drag: {
		pointerId: number;
		startX: number;
		startY: number;
		originX: number;
		originY: number;
	} | null = null;
	const placedStyle = $derived(
		linkPanelUi.dragged === null
			? style
			: `left:${linkPanelUi.dragged.x}px;top:${linkPanelUi.dragged.y}px`
	);
	function startDrag(event: PointerEvent): void {
		if (event.button !== 0 || panelEl === undefined) return;
		if (event.target instanceof Element && event.target.closest('button') !== null) return;
		const rect = panelEl.getBoundingClientRect();
		drag = {
			pointerId: event.pointerId,
			startX: event.clientX,
			startY: event.clientY,
			originX: rect.left,
			originY: rect.top
		};
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		event.preventDefault();
	}
	function moveDrag(event: PointerEvent): void {
		if (drag === null || event.pointerId !== drag.pointerId || panelEl === undefined) return;
		linkPanelUi.dragged = dragPanelPosition(
			{ x: drag.originX, y: drag.originY },
			{ dx: event.clientX - drag.startX, dy: event.clientY - drag.startY },
			{ width: panelEl.offsetWidth, height: panelEl.offsetHeight },
			{ width: window.innerWidth, height: window.innerHeight }
		);
	}
	function endDrag(event: PointerEvent): void {
		if (drag === null || event.pointerId !== drag.pointerId) return;
		drag = null;
	}

	// LINK-32: the possible Link paths. Fetched only while the Details section is
	// open, every 10 s; the engine caches the probe for 5 s.
	const TRANSPORTS_POLL_MS = 10_000;
	let detailsOpen = $state(false);
	let transportRows = $state<LinkTransportRow[] | null>(null);
	let transportUnknown = $state<{ text: string; title: string } | null>(null);
	let transportWarnings = $state<{ text: string; title: string; severity: 'warn' | 'info' }[]>([]);
	let transportsError = $state<string | null>(null);
	$effect(() => {
		if (!detailsOpen) return;
		let alive = true;
		async function refresh(): Promise<void> {
			try {
				const answer = await getLinkTransports();
				if (!alive) return;
				transportRows = linkTransportRows(answer);
				transportUnknown = linkTransportUnknownLine(answer);
				transportWarnings = linkTransportWarnings(answer);
				transportsError = null;
			} catch (error) {
				if (!alive) return;
				transportRows = null;
				transportsError = error instanceof Error ? error.message : String(error);
			}
		}
		void refresh();
		const timer = setInterval(() => void refresh(), TRANSPORTS_POLL_MS);
		return () => {
			alive = false;
			clearInterval(timer);
		};
	});
</script>

<div
	class="link-panel"
	class:wide={tab === 'decks'}
	role="dialog"
	aria-label="B2B Link"
	tabindex="-1"
	style={placedStyle}
	bind:this={panelEl}
	data-dragged={linkPanelUi.dragged !== null ? '' : undefined}
	data-link-lock-state={effectiveLockState(linkSession)}
	data-link-role={linkSession.role}
	data-link-tab={tab}
	data-hover-card
	onkeydown={(e) => {
		if (e.key === 'Escape') onclose();
	}}
>
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div
		class="row head"
		title="Drag to move the panel out of the way. It goes back under LINK when the app reloads."
		onpointerdown={startDrag}
		onpointermove={moveDrag}
		onpointerup={endDrag}
		onpointercancel={endDrag}
		data-testid="link-panel-drag-handle"
	>
		<span class="title">B2B LINK</span>
		<span
			class="link-chip tone-{chip.tone}"
			title={`${chip.title} Lock: ${lockChip.label}. ${lockChip.title}`}
			data-testid="link-lock-chip"
			data-lock={lockChip.label}>{chip.label}</span
		>
		<button
			type="button"
			class="rb-lit-button close"
			aria-label="Close B2B Link"
			title="Close the panel; Link stays as it is."
			onclick={onclose}>X</button
		>
	</div>

	<div class="tabs" role="tablist" aria-label="Link or B2B partner">
		<button
			type="button"
			role="tab"
			class="tab"
			aria-selected={tab === 'link'}
			data-testid="link-tab-link"
			title="Ableton Link: tempo and beat with any Link app on this network (rekordbox, Traktor, Ableton, another Open DJ). No codes."
			onclick={() => pickTab('link')}>LINK</button
		>
		<button
			type="button"
			role="tab"
			class="tab"
			aria-selected={tab === 'b2b'}
			data-testid="link-tab-b2b"
			title="B2B with another Open DJ laptop: nearby laptops, invite codes, turns, shouts and the PEER row."
			onclick={() => pickTab('b2b')}>B2B PARTNER</button
		>
		<button
			type="button"
			role="tab"
			class="tab"
			aria-selected={tab === 'decks'}
			data-testid="link-tab-decks"
			title="Their decks: what the other Open DJ laptop has loaded and playing, with its EQ, filter, faders and FX. Read-only."
			onclick={() => pickTab('decks')}>THEIR DECKS</button
		>
	</div>

	<div class="body">
		<!-- B2BMCAST-04: above the tab body so it shows on both tabs; polls only while the panel is open. -->
		<B2bMulticastNotice />
		<!-- B2BRELAY-08: "Link relay engaged", why, RTT and since when; nothing while it is not. -->
		<LinkRelayStatus />
		<LinkRoomOutput />
		{#if tab === 'link'}
			<!-- B2BNEAR-01: Ableton Link only. Every readout here is the engine's Link state (linkFacts). -->
			<section class="link-state" data-testid="link-tab-panel" aria-label="Ableton Link">
				<span
					class="apps tone-{facts.on && facts.connected ? 'ok' : facts.on ? 'warn' : 'off'}"
					title={linkFactsTitle(facts)}
					data-testid="link-apps">{linkAppsText(facts)}</span
				>
				{#if controls.leaveLink}
					<button
						type="button"
						class="rb-lit-button leave"
						title="Leave Ableton Link; decks keep their current tempo. A B2B session rides on Link, so it ends too; a pairing stays until Forget."
						data-testid="link-leave"
						onclick={() => void leaveLink(send)}>Leave Link</button
					>
				{:else}
					<button
						type="button"
						class="rb-lit-button"
						title="Join the Ableton Link session through Carabiner: shares tempo and beat with any Link app on this network (Ableton Live, rekordbox, Traktor), no decks, names or shouts."
						data-testid="link-join-no-partner"
						onclick={() => void joinLinkWithoutPartner(send)}>Join Link</button
					>
				{/if}
			</section>
			{#if !joined}
				<p class="note" data-testid="link-rekordbox-hint">
					With rekordbox, Traktor or Ableton: Join Link here, press LINK there. No code.
				</p>
			{/if}
			{#if reason !== null && joined}
				<p class="status" data-testid="link-reason">{reason}</p>
			{/if}

			{#if joined}
				<!-- LINK-40: session tempo, nudge and ramp (only the ON AIR laptop moves it). -->
				<section class="tempo-block" data-testid="link-tempo" aria-label="Session tempo">
					<div class="tempo-head">
						<span class="cap">SESSION TEMPO</span>
						<span class="big num" title={readouts.bpm.title} data-testid="link-session-bpm"
							>{readouts.bpm.text}<span class="unit">{linkSession.bpm === null ? '' : ' BPM'}</span
							></span
						>
					</div>
					<LinkPhaseMeter />
					<div class="nudges" role="group" aria-label="Nudge session tempo">
						{#each LINK_NUDGE_STEPS as step (step)}
							<button
								type="button"
								class="rb-lit-button"
								disabled={tempoBlocked !== null}
								title={tempoBlocked ??
									`Session tempo ${step > 0 ? 'up' : 'down'} ${Math.abs(step)} BPM, gliding over one beat.`}
								data-testid="link-nudge"
								data-nudge={step}
								onclick={() => runTempo(() => nudgeSessionTempo(step))}
								>{step > 0 ? `+${step}` : step}</button
							>
						{/each}
					</div>
					<div class="ramp">
						<label class="cap" for="link-ramp-to">RAMP TO</label>
						<input
							id="link-ramp-to"
							class="num"
							type="number"
							step="0.1"
							min={LINK_BPM_MIN}
							max={LINK_BPM_MAX}
							bind:value={rampTo}
							disabled={tempoBlocked !== null}
							title={tempoBlocked ?? 'Target session tempo, BPM'}
							data-testid="link-ramp-to"
						/>
						<label class="cap" for="link-ramp-bars">OVER</label>
						<select
							id="link-ramp-bars"
							bind:value={rampBars}
							disabled={tempoBlocked !== null}
							title={tempoBlocked ?? 'Ramp length in bars, starting on the next bar line'}
							data-testid="link-ramp-bars"
						>
							{#each LINK_RAMP_BAR_CHOICES as bars (bars)}<option value={bars}>{bars} bars</option
								>{/each}
						</select>
						{#if rampRunning}
							<button
								type="button"
								class="rb-lit-button go"
								title="Stop the ramp; the tempo holds where it got to."
								data-testid="link-ramp-stop"
								onclick={() => stopSessionTempo()}>STOP</button
							>
						{:else}
							<button
								type="button"
								class="rb-lit-button go"
								disabled={tempoBlocked !== null || rampTo === null}
								title={tempoBlocked ??
									`Ramp the session tempo to ${rampTo ?? '--'} BPM over ${rampBars} bars, linear, from the next bar line.`}
								data-testid="link-ramp-go"
								onclick={() => runTempo(() => rampSessionTempo(Number(rampTo), rampBars))}
								>RAMP</button
							>
						{/if}
					</div>
					{#if progress !== null}
						<div
							class="prog"
							title={`Ramp progress: bar ${progress.bar} of ${progress.bars}`}
							data-testid="link-ramp-progress"
						>
							<b style={`width:${(progress.fraction * 100).toFixed(1)}%`}></b>
						</div>
					{/if}
					{#if tempoNote !== null}
						<p class="note" data-testid="link-tempo-note">{tempoNote}</p>
					{/if}
				</section>

				<!-- LINK-43: the one role control (this laptop sets the tempo, or follows it). -->
				<div class="row roles">
					<LinkTurnButton {send} size="panel" />
				</div>
			{/if}

			<details class="details" bind:open={detailsOpen} data-testid="link-details">
				<summary title="Carabiner, clock quality and the network paths Link uses">DETAILS</summary>
				<dl class="readouts">
					<dt class="group" title={linkFactsTitle(facts)}>Link (engine)</dt>
					<dd></dd>
					<dt>Carabiner</dt>
					<dd
						class="tone-{facts.connected ? 'ok' : facts.on ? 'bad' : 'off'}"
						title={facts.connected
							? 'Carabiner, the Link bridge, is answering on this laptop.'
							: 'Carabiner, the Link bridge, is not connected on this laptop.'}
						data-testid="link-detail-carabiner"
					>
						{facts.connected ? 'connected' : 'not connected'}
					</dd>
					<dt>Other Link apps</dt>
					<dd
						class="num"
						title={`Other Link apps in this session, not counting this laptop (a count; Link never names them). ${linkFactsTitle(facts)}`}
						data-testid="link-detail-peers"
					>
						{facts.peers ?? '--'}
					</dd>
					<dt
						class="group"
						title="Measured by this page's Link session while it has joined; -- before that."
					>
						Session (this page)
					</dt>
					<dd></dd>
					<dt>Phase error</dt>
					<dd class="num" title={readouts.phaseError.title}>
						{joined ? readouts.phaseError.text : '--'}
					</dd>
					<dt>Clock jitter / RTT</dt>
					<dd
						class="num"
						title={`${readouts.jitter.title} ${readouts.rtt.title}`}
						data-testid="link-clock-jitter-rtt"
					>
						{joined ? `${readouts.jitter.text} / ${readouts.rtt.text}` : '--'}
					</dd>
				</dl>

				<div class="transports" data-testid="link-transports">
					<span
						class="cap"
						title="Two answers per path: where Link peers are heard, and which path carries peer info (PEER row)."
						>LINK PATHS</span
					>
					{#if transportRows !== null}
						<ul>
							{#each transportRows as row (row.id)}
								<li class="transport tone-{row.tone}" title={row.title} data-transport={row.id}>
									<span class="t-label">{row.label}</span>
									<span class="t-status">{row.status}</span>
									{#if row.channel !== null}<span
											class="t-channel"
											title={row.channel.title}
											data-testid="link-transport-channel">{row.channel.text}</span
										>{/if}
									{#if row.rtt !== null}<span class="t-rtt num" title={row.rtt.title}
											>{row.rtt.text}</span
										>{/if}
								</li>
							{/each}
						</ul>
						{#if transportWarnings.length > 0}
							<ul class="t-warnings" data-testid="link-transport-warnings">
								{#each transportWarnings as warning (warning.text)}
									<li class="t-warning sev-{warning.severity}" title={warning.title}>
										{warning.text}
									</li>
								{/each}
							</ul>
						{/if}
						{#if transportUnknown !== null}
							<p class="note" title={transportUnknown.title} data-testid="link-transport-unknown">
								{transportUnknown.text}
							</p>
						{/if}
					{:else if transportsError !== null}
						<p class="note" title={transportsError}>Paths unknown: the probe failed.</p>
					{:else}
						<p class="note">Reading network paths...</p>
					{/if}
				</div>
			</details>
		{:else if tab === 'decks'}
			<!-- B2BDECKS-01: the other DJ's decks, read-only; lazy like the panel itself (bundle budget). -->
			{#await import('./TheirDecks.svelte') then theirDecks}
				<theirDecks.default />
			{/await}
		{:else}
			<!-- B2BNEAR-01..04: the Open DJ partner. -->
			{#if askName}
				<form
					class="namebox"
					data-testid="link-name-box"
					onsubmit={(e) => {
						e.preventDefault();
						void saveName();
					}}
				>
					<label for="link-dj-name">Your name on Link</label>
					<p class="note">
						A human you link to will see this name, so your first name or something anonymous if
						preferred.
					</p>
					<div class="row">
						<input
							id="link-dj-name"
							type="text"
							maxlength="32"
							autocomplete="nickname"
							placeholder="first name or nickname"
							bind:value={nameInput}
							data-testid="link-name-input"
						/>
						<button
							type="submit"
							class="rb-lit-button"
							data-testid="link-name-save"
							title="Save the name the other DJ sees on your face, the people list and your shouts"
							>SAVE</button
						>
					</div>
					{#if nameError !== null}<p class="note bad" data-testid="link-name-error">
							{nameError}
						</p>{/if}
				</form>
			{/if}

			{#if paired}
				<section class="partner" data-testid="b2b-partner" aria-label="B2B partner">
					<div class="row">
						<span class="dot" aria-hidden="true"></span>
						<span class="who">Paired with <strong>{partner || 'the other laptop'}</strong></span>
						<span
							class="path"
							title="Network path to the other laptop: the live route (LINK PATHS), else the path chosen when pairing. -- = not known"
							>{pathLabel(pairing?.path ?? pairing?.selected_path)}</span
						>
					</div>
					<div class="row actions">
						{#if controls.startSession}
							<button
								type="button"
								class="rb-lit-button go"
								data-testid="b2b-start-session"
								title={`Start the B2B with ${partner || 'the other laptop'}: turns Link on, then PEER row, turns and shouts`}
								onclick={() => void send({ type: 'link_session', enabled: true })}>Start B2B</button
							>
						{/if}
						{#if controls.endSession}
							<button
								type="button"
								class="rb-lit-button"
								data-testid="b2b-end-session"
								title={`End the B2B session with ${partner || 'the other laptop'}. Link turns off too (the session rides on it); the pairing stays until Forget.`}
								onclick={() => void leaveLink(send)}>End B2B session</button
							>
						{/if}
						{#if controls.forgetLabel !== null}
							<button
								type="button"
								class="rb-lit-button"
								disabled={partnerBusy}
								data-testid="b2b-forget"
								title="Forget the other laptop on this side: its token is deleted; the next B2B needs Ask, or a code"
								onclick={() => void forgetPartner()}
								>{partnerBusy ? 'Forgetting...' : controls.forgetLabel}</button
							>
						{/if}
					</div>
				</section>
			{/if}
			{#if pairingError !== null}<p class="note bad" data-testid="b2b-pairing-error">
					{pairingError}
				</p>{/if}

			{#if people.length > 0}
				<ul class="people" data-testid="link-people" aria-label="Linked DJs">
					{#each people as person (person.id)}
						<li class="person" data-person={person.id}>
							<span
								class="face kind-{person.face.kind}"
								title={person.face.title}
								aria-hidden="true">{person.face.initial}</span
							>
							<span class="p-name" title={person.nameTitle}>{person.name}</span>
							<span class="p-tags">
								{#if person.turn !== null}
									<span
										class="p-turn"
										class:yours={person.turn.label === 'YOUR TURN'}
										title={person.turn.title}
										data-testid="link-person-turn">{person.turn.label}</span
									>
								{/if}
								{#if person.meter !== null}<LinkPersonMeter
										which={person.meter}
										kind={person.face.kind}
										name={person.name}
									/>{/if}
							</span>
							<span class="p-track" title={person.master.title}>{person.master.text}</span>
						</li>
					{/each}
				</ul>
			{/if}

			<!-- B2BBOOTH-50..59 (S6): the shared booth, minimal; placement settles in the B2B UI tidy. -->
			<BoothSection />

			<B2bNearby {send} onPaired={() => void refreshPairing()} />

			{#if !paired}
				<details class="code-way" data-testid="b2b-code-way">
					<summary
						title="For laptops that cannot see each other on this network: one DJ reads a code, the other types it."
						>Not listed? Use a code</summary
					>
					<B2BPairing {send} />
				</details>
			{/if}

			<!-- B2BNET-11: pair with a DJ on another network through the relay; inert with no relay URL set. -->
			<div data-testid="b2b-internet"><B2bInternetPairing /></div>

			<!-- B2BDEMO-06: always reachable; with anything live, Try a demo opens the "Leave and start demo" modal. -->
			<div data-testid="link-demo">
				<B2BDemoButton {send} active={demoActive ? null : demoConflictState} />
			</div>

			<details class="details" data-testid="b2b-details">
				<summary title="The manual fallback address for the PEER row">DETAILS</summary>
				<div class="connection" data-testid="link-connection">
					<span
						class="cap"
						title="Manual fallback when pairing is not possible: point the PEER row at an address by hand. Pairing above sets this for you."
						>MANUAL ADDRESS</span
					>
					<div class="row peer">
						<input
							class="peer-url"
							type="text"
							placeholder="Peer address"
							aria-label="Peer address"
							title="The other laptop's Open DJ address for the PEER row: an SSH tunnel to its engine (http://127.0.0.1:17711) or its peer listener (http://<its-ip>:17710). Empty clears it."
							spellcheck="false"
							autocomplete="off"
							bind:value={peerUrlInput}
							data-testid="link-peer-url"
						/>
						<input
							class="peer-token"
							type="password"
							placeholder="Token"
							aria-label="Shared token"
							title="Shared token for the other laptop's peer listener (MDT_B2B_PEER_TOKEN on that laptop). Not needed through an SSH tunnel."
							autocomplete="off"
							bind:value={peerTokenInput}
						/>
						<button
							type="button"
							class="rb-lit-button peer-set"
							title="Point the PEER row at this address"
							onclick={() => void savePeer()}
							data-testid="link-peer-set">SET</button
						>
					</div>
					{#if peerStatus !== null}
						<p class="note" data-testid="link-peer-status">{peerStatus}</p>
					{/if}
				</div>
			</details>
		{/if}
	</div>
</div>

<style>
	/* Flat, perf density (DESIGN.md sections 3, 5, 7): 10 px minimum type, 2 to 4 px
	   radii, a 1 px --rb-border instead of a shadow, palette colors only. */
	.link-panel {
		position: fixed;
		z-index: 60;
		display: flex;
		flex-direction: column;
		width: 300px;
		max-height: calc(100vh - 48px);
		overflow: auto;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
	}
	/* B2BDECKS-01: THEIR DECKS needs room for a deck card and its mix strip. */
	.link-panel.wide {
		width: 380px;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.head {
		padding: 6px 8px;
		border-bottom: 1px solid var(--rb-border);
		cursor: grab;
		touch-action: none;
		user-select: none;
	}
	.head:active {
		cursor: grabbing;
	}
	.title {
		flex: 1;
		font-size: var(--rb-fs-browser);
		font-weight: 700;
		letter-spacing: 0.08em;
	}
	.body {
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 8px;
	}
	.cap {
		color: var(--rb-text-dim);
		letter-spacing: 0.08em;
	}
	.num {
		font-variant-numeric: tabular-nums;
	}
	.link-chip {
		padding: 2px 6px;
		border: 1px solid currentColor;
		border-radius: 3px;
		letter-spacing: 0.06em;
		line-height: 1;
	}
	.tone-ok {
		color: var(--rb-link-ok);
	}
	.tone-warn {
		color: var(--rb-link-warn);
	}
	/* Red is under 4.5:1 as text on the panel, so a bad state is a red frame with text ink. */
	.link-chip.tone-bad {
		color: var(--rb-text);
		border-color: var(--rb-link-bad);
	}
	.tone-off {
		color: var(--rb-link-off);
	}
	.status {
		margin: 0;
		padding: 5px 6px;
		border: 1px solid var(--rb-link-warn);
		border-radius: 3px;
		color: var(--rb-text);
		line-height: 1.35;
	}

	/* ---------- session tempo ---------- */
	.tempo-block {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 8px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
	}
	.tempo-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	.big {
		font-size: 20px;
		font-weight: 700;
		line-height: 1;
		color: var(--rb-text);
	}
	.unit {
		font-size: var(--rb-fs-label);
		font-weight: 500;
		color: var(--rb-text-dim);
	}
	.nudges {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 4px;
	}
	.nudges button {
		padding: 6px 0;
		font-size: var(--rb-fs-browser);
		font-weight: 600;
		color: var(--rb-text);
		font-variant-numeric: tabular-nums;
	}
	.ramp {
		display: flex;
		align-items: center;
		gap: 5px;
		white-space: nowrap;
	}
	.ramp input,
	.ramp select,
	.peer input {
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		font-family: var(--rb-font);
		font-size: var(--rb-fs-browser);
		padding: 3px 4px;
		min-width: 0;
	}
	.ramp input {
		width: 56px;
	}
	.ramp :disabled {
		opacity: 0.75;
		cursor: default;
	}
	.ramp .go {
		margin-left: auto;
	}
	.prog {
		height: 3px;
		background: var(--rb-border);
		border-radius: 1px;
		overflow: hidden;
	}
	.prog b {
		display: block;
		height: 100%;
		background: var(--rb-link-beat);
	}
	.note {
		margin: 0;
		color: var(--rb-text-dim);
		line-height: 1.35;
	}

	/* ---------- roles ---------- */
	.roles {
		align-items: stretch;
	}
	/* ---------- buttons: .rb-lit-button (theme.css) + hover one fill step lighter ---------- */
	.link-panel :global(.rb-lit-button) {
		font-size: var(--rb-fs-label);
		letter-spacing: 0.06em;
		line-height: 1;
	}
	.link-panel :global(.rb-lit-button:not(:disabled):not(.lit):not(.on-air):hover) {
		background: color-mix(in srgb, var(--rb-panel-raised) 88%, var(--rb-text));
	}
	.close {
		padding: 2px 6px;
	}

	/* ---------- details ---------- */
	.details {
		border-top: 1px solid var(--rb-border);
		padding-top: 6px;
	}
	.details summary {
		cursor: pointer;
		color: var(--rb-text-dim);
		letter-spacing: 0.08em;
	}
	.details[open] summary {
		margin-bottom: 6px;
	}
	.readouts {
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 2px 8px;
		margin: 0 0 8px;
	}
	.readouts dt {
		color: var(--rb-text-dim);
	}
	.readouts dd {
		font-variant-numeric: tabular-nums;
		margin: 0;
		text-align: right;
	}
	.readouts dd.tone-bad {
		color: var(--rb-text);
	}
	.connection {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-bottom: 8px;
	}
	.peer-url {
		flex: 1;
	}
	.peer-token {
		width: 64px;
	}
	.transports ul {
		list-style: none;
		margin: 3px 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 1px;
		color: var(--rb-text-dim);
	}
	.transport {
		display: flex;
		gap: 6px;
		align-items: baseline;
	}
	.t-label {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.t-status,
	.t-rtt {
		font-variant-numeric: tabular-nums;
	}
	.transport.tone-in-use {
		color: var(--rb-link-ok);
	}
	/* ---------- Leave Link: Link purple (the maintainer, Sat 10 Oct 2026; per-thing leave Sun 11 Oct) ---------- */
	.link-panel :global(.rb-lit-button.leave) {
		padding: 3px 10px;
		font-weight: 700;
		background: var(--rb-link);
		border-color: var(--rb-link);
		color: var(--rb-link-ink);
	}
	.link-panel :global(.rb-lit-button.leave:hover) {
		background: color-mix(in srgb, var(--rb-link) 88%, var(--rb-bg));
	}
	.linkish {
		background: none;
		border: 0;
		padding: 0;
		margin: 0 0 6px;
		color: var(--rb-text);
		text-decoration: underline;
		font: inherit;
		cursor: pointer;
	}

	/* ---------- tabs (B2BNEAR-01) ---------- */
	.tabs {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		border-bottom: 1px solid var(--rb-border);
	}
	.tab {
		padding: 6px 0;
		background: none;
		border: 0;
		border-bottom: 2px solid transparent;
		color: var(--rb-text-dim);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		font-weight: 700;
		letter-spacing: 0.08em;
		cursor: pointer;
	}
	.tab[aria-selected='true'] {
		color: var(--rb-text);
		border-bottom-color: var(--rb-link);
	}
	.tab:focus-visible {
		outline: 1px solid var(--rb-link);
		outline-offset: -2px;
	}
	.link-state {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
	}
	.apps {
		font-size: var(--rb-fs-browser);
		font-weight: 600;
	}
	.apps.tone-ok {
		color: var(--rb-text);
	}
	.readouts dt.group {
		grid-column: 1 / 3;
		margin-top: 4px;
		color: var(--rb-text);
		font-weight: 600;
		letter-spacing: 0.04em;
	}
	.readouts dt.group + dd {
		display: none;
	}
	.partner {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 6px 8px;
		border: 1px solid var(--rb-link);
		border-radius: 3px;
	}
	.partner .dot {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--rb-link-ok);
		flex: none;
	}
	.partner .who {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: var(--rb-fs-browser);
	}
	.partner .path {
		color: var(--rb-text-dim);
	}
	.partner .actions {
		flex-wrap: wrap;
		justify-content: flex-end;
	}
	.link-panel :global(.rb-lit-button.go) {
		background: var(--rb-link);
		border-color: var(--rb-link);
		color: var(--rb-link-ink);
		font-weight: 700;
	}
	.code-way summary {
		cursor: pointer;
		color: var(--rb-text);
		text-decoration: underline;
	}
	.code-way[open] summary {
		margin-bottom: 6px;
	}

	/* ---------- name on first use ---------- */
	.namebox {
		display: flex;
		flex-direction: column;
		gap: 5px;
	}
	.namebox label {
		font-size: var(--rb-fs-browser);
		font-weight: 600;
	}
	.namebox input {
		flex: 1;
		min-width: 0;
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		font-family: var(--rb-font);
		font-size: var(--rb-fs-browser);
		padding: 4px 5px;
	}
	.namebox input::placeholder {
		color: var(--rb-text-dim);
		font-style: italic;
	}
	.note.bad {
		color: var(--rb-text);
		border-left: 2px solid var(--rb-link-bad);
		padding-left: 5px;
	}

	/* ---------- people ---------- */
	.people {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.person {
		display: grid;
		grid-template-columns: 20px 1fr auto;
		gap: 2px 8px;
		align-items: center;
	}
	.face {
		grid-row: span 2;
		width: 20px;
		height: 20px;
		border-radius: 50%;
		display: grid;
		place-items: center;
		font-size: 11px;
		font-weight: 700;
	}
	.face.kind-me {
		background: var(--rb-accent);
		color: var(--rb-on-accent);
	}
	.face.kind-them {
		background: var(--rb-link-them);
		color: var(--rb-link-them-ink);
	}
	.face.kind-other {
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
	}
	.p-name {
		font-size: var(--rb-fs-browser);
		font-weight: 600;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.p-tags {
		display: inline-flex;
		align-items: center;
		gap: 6px;
	}
	.p-turn {
		padding: 2px 5px;
		border-radius: 2px;
		font-weight: 700;
		letter-spacing: 0.08em;
		line-height: 1;
		border: 1px solid var(--rb-link-them);
		color: var(--rb-text);
	}
	.p-turn.yours {
		background: var(--rb-accent);
		border-color: var(--rb-accent);
		color: var(--rb-on-accent);
	}
	.p-track {
		grid-column: 2 / 4;
		color: var(--rb-text-dim);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	/* ---------- LINK PATHS: peer info badge + warnings ---------- */
	.t-channel {
		padding: 1px 4px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text);
		white-space: nowrap;
	}
	.t-warnings {
		list-style: none;
		margin: 4px 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 3px;
	}
	.t-warning {
		padding: 3px 5px;
		border-left: 2px solid var(--rb-border);
		color: var(--rb-text);
		line-height: 1.35;
	}
	.t-warning.sev-warn {
		border-left-color: var(--rb-link-warn);
	}
</style>
