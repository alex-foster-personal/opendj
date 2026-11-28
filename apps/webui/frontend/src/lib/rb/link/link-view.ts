/**
 * B2B Link UI, pure half (LINK-20..23): what the B2B panel, the sync lane and
 * the per-deck LINK badge show for a given `LinkSessionView`
 * (private-path-redacted). No Svelte, no DOM, no globals, so every label,
 * countdown and grid position here is unit-tested and the agent mirror reads
 * the very same values the screen paints.
 *
 * Per-frame helpers (`interpolateBeat`, `fillSyncLaneGrid`) allocate nothing:
 * the lane hands in preallocated typed arrays and gets a count back.
 */
import type {
	LinkArmView,
	LinkDeckView,
	LinkLockState,
	LinkRole,
	LinkSessionView
} from './link-session-state.svelte';

export type LinkTone = 'off' | 'bad' | 'warn' | 'ok';

export interface LinkChip {
	label: string;
	title: string;
	tone: LinkTone;
}

/** One plain-English line per lock state; `title` is what hovering the chip says. */
export const LINK_LOCK_CHIPS: Readonly<Record<LinkLockState, LinkChip>> = {
	off: {
		label: 'off',
		title: 'Link is off on this machine. Press LINK to join the session.',
		tone: 'off'
	},
	no_carabiner: {
		label: 'no carabiner',
		title:
			'The Carabiner sidecar is not answering, so there is no Link session to join. Run `just link-up`.',
		tone: 'bad'
	},
	no_peers: {
		label: 'no peers',
		title:
			'Carabiner is up but no other Link app is on this network yet. Check both laptops are on the same Wi-Fi or LAN (not only Tailscale or another VPN), with Link on. If they are, macOS may be blocking Open DJ from the local network: System Settings > Privacy & Security > Local Network.',
		tone: 'bad'
	},
	searching: {
		label: 'searching',
		title: 'Joined the session; reading its tempo and beat before locking.',
		tone: 'warn'
	},
	locking: {
		label: 'locking',
		title: 'Pulling the followed deck onto the session tempo and bar.',
		tone: 'warn'
	},
	locked: {
		label: 'locked',
		title: 'The followed deck is on the session tempo and its bars line up with the Link bar.',
		tone: 'ok'
	},
	drift: {
		label: 'drift',
		title:
			'The followed deck has slipped off the Link beat by more than the lock tolerance; correcting.',
		tone: 'warn'
	},
	lost: {
		label: 'lost',
		title:
			'Lost the Link session (Carabiner or the other peer dropped). Decks keep playing at their last tempo.',
		tone: 'bad'
	},
	out_of_range: {
		label: 'out of range',
		title:
			'This deck cannot reach the Link session tempo inside its pitch range, even at half or double time, so Link does not hold it: it plays at its own tempo. Widen the pitch range or pick a closer track.',
		tone: 'warn'
	}
};

/** The backend answers 503 "has not reported the session yet" for a moment
 * after Link is switched on. That is connecting, not a fault. */
const _CONNECTING = /has not reported the session yet/i;

export function linkIsConnecting(view: LinkSessionView): boolean {
	return !view.connected && view.lastError !== null && _CONNECTING.test(view.lastError);
}

/** The lock state the UI shows: `searching` while connecting, else the store's. */
export function effectiveLockState(view: LinkSessionView): LinkLockState {
	return linkIsConnecting(view) ? 'searching' : view.lockState;
}

/**
 * LINK-103: the words for a held deck that is on the session BEAT but not its bar, or null
 * when the bar is aligned, unknown, or the deck is still pulling in (`locking`: no verdict
 * yet). The lock never walks whole beats (WP8 P1-3), so this offset stays until a beat-jump
 * or a master change re-anchors it (LINK-102); it is shown instead of a silent "locked".
 */
function linkBarLockLabel(
	lockState: LinkLockState,
	barOffsetBeats: number | null | undefined
): string | null {
	if (lockState !== 'locked' && lockState !== 'drift') return null;
	if (barOffsetBeats === null || barOffsetBeats === undefined || barOffsetBeats === 0) return null;
	return `beat-locked, bar ${barOffsetBeats > 0 ? '+' : ''}${barOffsetBeats}`;
}

function _barLockChip(label: string, barOffsetBeats: number): LinkChip {
	const n = Math.abs(barOffsetBeats);
	return {
		label,
		title: `On the Link beat, but this deck's bar is ${n} beat${n === 1 ? '' : 's'} ${barOffsetBeats > 0 ? 'ahead of' : 'behind'} the session bar. The lock holds the beat and never walks a whole beat, so beat-jump to land the phrase.`,
		tone: 'warn'
	};
}

/** The lock chip for this view (connecting reads as searching, never an error). */
export function linkLockChip(view: LinkSessionView): LinkChip {
	const state = effectiveLockState(view);
	const bar = linkBarLockLabel(state, view.barOffsetBeats);
	return bar === null ? LINK_LOCK_CHIPS[state] : _barLockChip(bar, view.barOffsetBeats as number);
}

export const LINK_ROLE_LABELS: Readonly<Record<LinkRole, { label: string; title: string }>> = {
	on_air: {
		// LINK-111: who leads the Link tempo, never ON AIR (that is the room's audio, per deck).
		label: 'LEADS',
		title: 'This laptop leads: the Link session follows its master deck, tempo and bar 1.'
	},
	following: {
		label: 'FOLLOWING',
		title:
			'This laptop follows: its decks phase-lock to the Link session tempo and bar. Press Take over to lead.'
	}
};

export type LinkRolePillKind = LinkRole | 'solo';

/** The top bar role pill: LEADS / FOLLOWING, or SOLO when no other peer is in
 * the session (a role means nothing alone). */
export function linkRolePill(view: LinkSessionView): {
	kind: LinkRolePillKind;
	label: string;
	title: string;
} {
	if (!view.connected || view.peers === 0) {
		return {
			kind: 'solo',
			label: 'SOLO',
			title:
				'No other Link peer, so this laptop plays on its own clock. LEADS and FOLLOWING start when a peer joins.'
		};
	}
	return { kind: view.role, ...LINK_ROLE_LABELS[view.role] };
}

/** Link has a peer: play arms a quantized start on the next bar by default. */
export function linkHasPeer(view: LinkSessionView): boolean {
	return view.connected && view.peers > 0;
}

export type LinkPlayAction = 'link_arm' | 'link_cancel' | 'link_play_now' | 'engine';

/**
 * What a play click does with Link on (LINK-22). When the store says play
 * waits for the bar (`quantizedDefault`, from `linkQuantizedPlayDefault()`: a
 * live B2B session with a peer), starting a paused deck arms a quantized start
 * on the next session bar; clicking an armed deck cancels it. Shift (instant)
 * or Cmd/Ctrl (the local QUANTIZED LAUNCH, LATENCY-02) and pausing keep the
 * engine's own play path.
 */
export function linkPlayAction(
	view: LinkSessionView,
	deck: number,
	deckPlaying: boolean,
	modifier: boolean,
	quantizedDefault: boolean
): LinkPlayAction {
	// LINK-115: Shift (or Cmd/Ctrl) on an armed deck plays now, as its title says; a plain click cancels.
	if (view.armed !== null && view.armed.deck === deck)
		return modifier ? 'link_play_now' : 'link_cancel';
	if (deckPlaying || modifier || !quantizedDefault) return 'engine';
	return 'link_arm';
}

/** The play button's title while Link decides what a click does (LINK-22), or null for the deck's own. */
export function linkPlayTitle(
	view: LinkSessionView,
	deck: number,
	deckPlaying: boolean,
	quantizedDefault: boolean
): string | null {
	if (view.armed !== null && view.armed.deck === deck) return linkArmTitle(view.armed);
	if (!deckPlaying && linkHasPeer(view) && quantizedDefault)
		return 'Play on the next Link bar (Link has a peer). Shift+click plays now.';
	return null;
}

/** LINK-115: the play button's title while a quantized play is in flight: what it waits on and its bound. */
export function linkArmTitle(armed: LinkArmView): string {
	const tail = 'Click to cancel, Shift+click to play now.';
	if (armed.stage === 'waiting_grid')
		return `Waiting for this track's beat grid (asked for it); plays unsynced if it is not here within a bar. ${tail}`;
	if (armed.stage === 'scheduling') return `Placing the start on the next Link bar. ${tail}`;
	return `Armed: starts on the next Link bar; plays now with the reason shown if it has not started by then. ${tail}`;
}

export const LINK_QUANTUM_DEFAULT = 4;

// ----- readouts -------------------------------------------------------------

export interface LinkReadout {
	text: string;
	title: string;
}

function _ms(value: number | null, signed: boolean): string {
	if (value === null) return '--';
	const fixed = Math.abs(value) < 10 ? value.toFixed(1) : value.toFixed(0);
	return signed && value > 0 ? `+${fixed} ms` : `${fixed} ms`;
}

/** LINK-15: the whole-beat bar offset the lock does not walk, with its fix; empty when aligned. */
function _barOffsetHint(barOffsetBeats: number | null): string {
	if (barOffsetBeats === null || barOffsetBeats === 0) return '';
	const n = Math.abs(barOffsetBeats);
	return `. Its bar is ${n} beat${n === 1 ? '' : 's'} ${barOffsetBeats > 0 ? 'ahead of' : 'behind'} the session bar: kicks line up, beat-jump to land the phrase`;
}

export function linkReadouts(view: LinkSessionView): {
	bpm: LinkReadout;
	peers: LinkReadout;
	phaseError: LinkReadout;
	jitter: LinkReadout;
	rtt: LinkReadout;
} {
	return {
		bpm: {
			text: view.bpm === null ? '--' : view.bpm.toFixed(2),
			title:
				view.bpm === null
					? 'Link session tempo: unknown until connected'
					: `Link session tempo: ${view.bpm.toFixed(3)} BPM`
		},
		peers: {
			text: String(view.peers),
			title: `Other Link apps in this session (not counting this laptop): ${view.peers}`
		},
		phaseError: {
			text:
				view.role === 'on_air' && view.connected ? 'n/a, leading' : _ms(view.phaseErrorMs, true),
			title:
				view.role === 'on_air' && view.connected
					? 'Phase error: not applicable while this laptop leads. The session follows the master deck on this laptop, so there is nothing to be off from.'
					: view.phaseErrorMs === null
						? 'Phase error: unknown (no followed deck locked to the session)'
						: `Phase error: the followed deck is ${Math.abs(view.phaseErrorMs).toFixed(1)} ms ${view.phaseErrorMs >= 0 ? 'ahead of' : 'behind'} the Link beat${_barOffsetHint(view.barOffsetBeats)}`
		},
		jitter: {
			text: _ms(view.offsetJitterMs, false),
			title:
				view.offsetJitterMs === null
					? 'Clock jitter: unknown (no ping to the Link clock yet).'
					: `Clock jitter: the page-to-Link clock offset measured by the last pings spreads over ${view.offsetJitterMs.toFixed(2)} ms. The lock uses the fastest ping, so this is the worst case; a few ms is normal on Wi-Fi.`
		},
		rtt: {
			text: _ms(view.rttMs, false),
			title:
				view.rttMs === null
					? 'Round trip: unknown (no ping to the Link clock yet)'
					: `Round trip to the Link clock through the daemon: ${view.rttMs.toFixed(2)} ms. The clock mapping is good to about half of this.`
		}
	};
}

/** Why Link is not running, in words, or null when it is connected. */
export function linkDisconnectedReason(view: LinkSessionView): string | null {
	if (view.connected) return null;
	if (linkIsConnecting(view)) return 'Connecting to the Link session...';
	if (view.lastError !== null) return view.lastError;
	if (!view.enabled) {
		const engine = view.engineLink;
		if (engine?.enabled && engine.connected) {
			const peers = engine.peers ?? 0;
			return `Link is on (${peers} other peer${peers === 1 ? '' : 's'}). Press JOIN to lock tempo and bar phase (B2B).`;
		}
		return 'Link is off. Press JOIN to share tempo with the other laptop.';
	}
	return linkLockChip(view).title;
}

// ----- beat math ------------------------------------------------------------

/** Project a sampled session beat forward to `nowMs` at the session tempo.
 * Projection is capped at `maxProjectMs` past the sample, so a store that stops
 * updating freezes instead of running on (never past what was measured). */
export function interpolateBeat(
	sampleBeat: number | null,
	sampleAtMs: number,
	bpm: number | null,
	nowMs: number,
	maxProjectMs = 1000
): number | null {
	if (sampleBeat === null || bpm === null || !(bpm > 0)) return null;
	const elapsedMs = Math.min(Math.max(nowMs - sampleAtMs, 0), maxProjectMs);
	return sampleBeat + (elapsedMs * bpm) / 60000;
}

/** Remembers when the store's beat last changed, so a frame can project from it. */
export interface BeatSampler {
	beat: number | null;
	atMs: number;
}

export function createBeatSampler(): BeatSampler {
	return { beat: null, atMs: 0 };
}

/** The session beat at `nowMs`: re-anchors when the store publishes a new beat
 * (its sample time is the first frame that saw it), then projects. Mutates the
 * sampler in place, allocates nothing. */
export function sampleBeatNow(
	sampler: BeatSampler,
	storeBeat: number | null,
	bpm: number | null,
	nowMs: number
): number | null {
	if (storeBeat !== sampler.beat) {
		sampler.beat = storeBeat;
		sampler.atMs = nowMs;
	}
	return interpolateBeat(sampler.beat, sampler.atMs, bpm, nowMs);
}

/** Phase in [0, quantum). */
export function phaseInQuantum(beat: number, quantum: number): number {
	const q = quantum > 0 ? quantum : LINK_QUANTUM_DEFAULT;
	return ((beat % q) + q) % q;
}

/** Quantized play countdown: 4-3-2-1 beats until the armed bar, null when nothing
 * is pending or the start beat has already passed. */
export function quantizedCountdown(
	beatNow: number | null,
	atBeat: number | null,
	quantum: number
): number | null {
	if (beatNow === null || atBeat === null || beatNow >= atBeat) return null;
	const q = quantum > 0 ? quantum : LINK_QUANTUM_DEFAULT;
	return Math.min(q, Math.max(1, Math.ceil(atBeat - beatNow)));
}

// ----- sync lane grid -------------------------------------------------------

/** Capacity the lane preallocates: 24 s at 300 BPM is 120 beats, plus slack. */
export const SYNC_LANE_MAX_LINES = 256;

/**
 * Fill `xs` / `downbeat` with the session beat lines visible in a window of
 * `windowS` wall seconds centered on `beatNow` (the fixed playhead, same time
 * base as WaveRow: px per wall second = width / windowS). Bar lines (every
 * `quantum` beats from `barAnchorBeat`, the MASTER grid's downbeat, LINK-108)
 * get `downbeat[i] = 1`. Returns how many were written.
 */
export function fillSyncLaneGrid(
	xs: Float32Array,
	downbeat: Uint8Array,
	beatNow: number,
	bpm: number,
	quantum: number,
	widthPx: number,
	windowS: number,
	barAnchorBeat: number
): number {
	if (!(bpm > 0) || !(widthPx > 0) || !(windowS > 0)) return 0;
	const q = quantum > 0 ? quantum : LINK_QUANTUM_DEFAULT;
	const pxPerBeat = (60 / bpm) * (widthPx / windowS);
	const center = widthPx / 2;
	const halfBeats = (windowS / 2) * (bpm / 60);
	const first = Math.ceil(beatNow - halfBeats);
	const last = Math.floor(beatNow + halfBeats);
	let n = 0;
	for (let b = first; b <= last && n < xs.length; b++) {
		xs[n] = center + (b - beatNow) * pxPerBeat;
		const fromAnchor = b - barAnchorBeat;
		downbeat[n] = fromAnchor - q * Math.floor(fromAnchor / q) === 0 ? 1 : 0;
		n++;
	}
	return n;
}

// ----- deck badge -----------------------------------------------------------

export interface DeckLinkBadge {
	visible: boolean;
	label: string;
	title: string;
	tone: LinkTone;
	countdown: number | null;
}

/**
 * The LINK badge on one deck, while Link is on. No peer: `LINK off` (the deck
 * runs on its own tempo). The deck the session drives is the store's
 * `lockedDeck`: ON AIR it `LEADS`; FOLLOWING it shows its lock, `LOCKED` once
 * locked. Other decks show no lock badge. The countdown shows on whichever deck
 * the quantized play is armed for.
 */
export function deckLinkBadge(
	view: LinkSessionView,
	deck: number,
	beatNow: number | null
): DeckLinkBadge {
	const armedHere = view.armed !== null && view.armed.deck === deck;
	const countdown = armedHere
		? quantizedCountdown(beatNow, view.armed!.atBeat, view.quantum)
		: null;
	const hidden: DeckLinkBadge = { visible: false, label: '', title: '', tone: 'off', countdown };
	if (!view.enabled) return hidden;
	if (!linkHasPeer(view)) {
		return {
			visible: true,
			label: 'LINK off',
			title: 'No Link peer, so this deck runs on its own tempo.',
			tone: 'off',
			countdown
		};
	}
	if (view.lockedDeck !== deck) {
		// LINK-103: a BEAT SYNC follower held on the beat but off the bar says so.
		const follower: LinkDeckView | undefined = view.followers?.[deck];
		const bar =
			follower === undefined ? null : linkBarLockLabel(follower.lockState, follower.barOffsetBeats);
		if (follower === undefined || bar === null) return hidden;
		const chip = _barLockChip(bar, follower.barOffsetBeats as number);
		return {
			visible: true,
			label: bar.toUpperCase(),
			title: `BEAT SYNC on the Link session: ${chip.title}`,
			tone: 'warn',
			countdown
		};
	}
	if (view.role === 'on_air') {
		const bar = linkBarLockLabel(effectiveLockState(view), view.barOffsetBeats);
		if (bar !== null) {
			const offset = view.barOffsetBeats as number;
			return {
				visible: true,
				label: `LEADS, BAR ${offset > 0 ? '+' : ''}${offset}`,
				title: `This deck sets the Link session tempo (this laptop leads), but the session bar 1 could not be moved onto its bar 1. ${_barLockChip(bar, offset).title}`,
				tone: 'warn',
				countdown
			};
		}
		return {
			visible: true,
			label: 'LEADS',
			title: 'This deck sets the Link session tempo and bar 1 (this laptop leads).',
			tone: 'ok',
			countdown
		};
	}
	const chip = linkLockChip(view);
	return {
		visible: true,
		label:
			effectiveLockState(view) === 'locked' && chip.label === LINK_LOCK_CHIPS.locked.label
				? 'LOCKED'
				: chip.label.toUpperCase(),
		title: `Following the Link session: ${chip.title}`,
		tone: chip.tone,
		countdown
	};
}

/** Title for the countdown next to play. */
export function countdownTitle(countdown: number): string {
	return `Starts on the next Link bar: ${countdown} beat${countdown === 1 ? '' : 's'} to go. Click play again to cancel, Shift+click for an instant start.`;
}

// ----- agent mirror ---------------------------------------------------------

/** The store's gate answers the mirror reports beside the view (they read store internals). */
export interface LinkMirrorGates {
	quantizedPlayDefault: boolean;
	tempoLockedReason: string | null;
	/** Page time now (ms), for the armed play's time left; omitted before a session ran. */
	nowMs?: number;
}

/** What the B2B UI shows, as plain data for `ui-mirror` (`link_session`). */
export function linkSessionMirror(
	view: LinkSessionView,
	beatNow: number | null,
	gates: LinkMirrorGates
): Record<string, unknown> {
	const chip = linkLockChip(view);
	return {
		enabled: view.enabled,
		connected: view.connected,
		peers: view.peers,
		bpm: view.bpm,
		quantum: view.quantum,
		beat: beatNow,
		phase: beatNow === null ? view.phase : phaseInQuantum(beatNow, view.quantum),
		role: view.role,
		role_label: linkRolePill(view).label,
		quantized_play_default: gates.quantizedPlayDefault,
		tempo_locked_reason: gates.tempoLockedReason,
		locked_deck: view.lockedDeck,
		role_reason: view.roleReason,
		tempo_notice: view.tempoNotice,
		lock_state: effectiveLockState(view),
		lock_chip: chip.label,
		phase_error_ms: view.phaseErrorMs,
		// BSYNC-01: why the session cannot hold the followed deck, or null.
		range_note: view.rangeNote ?? null,
		// LINK-103: the bar offset the lock does not walk, and its words (null when aligned).
		bar_offset_beats: view.barOffsetBeats ?? null,
		bar_lock_label: linkBarLockLabel(effectiveLockState(view), view.barOffsetBeats),
		followers: _followersMirror(view.followers),
		offset_raw_ms: view.offsetMs,
		offset_jitter_ms: view.offsetJitterMs,
		rtt_ms: view.rttMs,
		armed:
			view.armed === null
				? null
				: {
						deck: view.armed.deck,
						atBeat: view.armed.atBeat,
						stage: view.armed.stage,
						reason: view.armed.reason,
						// LINK-115: time left before it plays now instead (null without a page clock).
						deadline_in_ms:
							gates.nowMs === undefined ? null : Math.round(view.armed.deadlineMs - gates.nowMs),
						countdown: quantizedCountdown(beatNow, view.armed.atBeat, view.quantum),
						title: linkArmTitle(view.armed)
					},
		// LINK-115: how the last quantized play ended, and why (agents read played-now reasons here).
		last_arm: view.lastArm ?? null,
		last_error: view.lastError,
		// LINKCLOCK-01: structured, for agents and the drop policy.
		clock_issue: view.clockIssue,
		disconnected_reason: linkDisconnectedReason(view),
		sync_lane_visible: syncLaneVisible(view)
	};
}

function _followersMirror(
	followers: LinkSessionView['followers'] | undefined
): Record<number, Record<string, unknown>> {
	const out: Record<number, Record<string, unknown>> = {};
	for (const [deck, view] of Object.entries(followers ?? {})) {
		out[Number(deck)] = {
			lock_state: view.lockState,
			bar_offset_beats: view.barOffsetBeats,
			bar_lock_label: linkBarLockLabel(view.lockState, view.barOffsetBeats),
			range_note: view.rangeNote ?? null
		};
	}
	return out;
}

/** The sync lane label: `LINK`, or `LINK no peers` (greyed) with nobody to share a beat with. */
export function syncLaneLabel(view: LinkSessionView): {
	text: string;
	live: boolean;
	title: string;
} {
	return linkHasPeer(view)
		? {
				text: 'LINK',
				live: true,
				title: `Link session grid, ${view.quantum} beats to the bar, on the same time base as your waveforms. Red lines are bar 1. Not a deck: no load, play or cues.`
			}
		: {
				text: 'LINK no peers',
				live: false,
				title:
					'Link session grid. No other Link peer yet, so this is only your own clock. Not a deck: no load, play or cues.'
			};
}

/** The sync lane shows whenever Link is on, so a dropped session is visible as an empty lane. */
export function syncLaneVisible(view: LinkSessionView): boolean {
	return view.enabled;
}

/** Link as the page shows it: the B2B session's own state, else (LINK-98) the engine's. */
export interface LinkPresence {
	enabled: boolean;
	connected: boolean;
	peers: number;
	/** True when read from the engine (LINK-54) because the B2B session is not running on this page. */
	adopted: boolean;
}

/**
 * LINK-98: after a page reload the engine is still joined but the B2B session has not started on
 * this page (JOIN stays explicit, LINK-54). The page shows the engine's joined state, read only:
 * who is linked and the PEER row, with no turn and no lock until JOIN starts the session.
 */
export function linkPresence(
	view: Pick<LinkSessionView, 'enabled' | 'connected' | 'peers'> & {
		engineLink?: LinkSessionView['engineLink'];
	}
): LinkPresence {
	if (view.enabled)
		return { enabled: true, connected: view.connected, peers: view.peers, adopted: false };
	const engine = view.engineLink;
	if (engine?.enabled === true)
		return { enabled: true, connected: engine.connected, peers: engine.peers ?? 0, adopted: true };
	return { enabled: false, connected: false, peers: 0, adopted: false };
}

/** The Link lanes track (the PEER row): while the session runs, or the engine is joined (LINK-98). */
export function linkLanesVisible(view: LinkSessionView): boolean {
	return linkPresence(view).enabled;
}
