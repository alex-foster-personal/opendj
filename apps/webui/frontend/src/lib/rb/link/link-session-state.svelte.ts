/**
 * B2B Link session, eager half: the `$state` view every Link surface reads
 * (private-path-redacted). The store (`link-session.svelte.ts`) writes it,
 * and that store loads on first use (`link-session-lazy.ts`); before then only
 * the facade's `noteEngineLink` writes `engineLink`, exactly as the store does
 * while no session runs. Kept apart so the performance page can gate its Link
 * UI on `linkSession` without loading the store.
 */
export type LinkLockState =
	| 'off'
	| 'no_carabiner'
	| 'no_peers'
	| 'searching'
	| 'locking'
	| 'locked'
	| 'drift'
	| 'lost'
	| 'out_of_range';
export type LinkRole = 'on_air' | 'following';
/** One deck's hold on the session phase. */
export interface LinkDeckView {
	lockState: LinkLockState;
	phaseErrorMs: number | null;
	/** Whole beats this deck's bar is off the session bar (+ = ahead); reported, never walked. */
	barOffsetBeats: number | null;
	/** BSYNC-01: why the session cannot hold this deck (its tempo is out of the pitch range at any fold), or null. */
	rangeNote?: string | null;
}
export interface LinkSessionView {
	enabled: boolean;
	connected: boolean;
	peers: number;
	bpm: number | null;
	quantum: number;
	beat: number | null;
	phase: number | null;
	role: LinkRole;
	lockState: LinkLockState;
	phaseErrorMs: number | null;
	/** LINK-15: whole beats the followed deck's bar is off the session bar (+ = ahead); not trimmed, beat-jump to fix. */
	barOffsetBeats: number | null;
	/** BSYNC-01: why the session cannot hold the followed deck (tempo out of its pitch range at any fold), or null. */
	rangeNote?: string | null;
	/** Raw page clock minus Link host clock: two unrelated epochs, so huge and meaningless to a DJ (mirror only). */
	offsetMs: number | null;
	/** Spread of the per-ping offsets in the ping window: how much the clock mapping wobbles. */
	offsetJitterMs: number | null;
	rttMs: number | null;
	/** LINK-22/115: the quantized play in flight on one deck. `stage` waiting_grid (its beat grid
	 * was asked for), scheduling (tempo and start being placed), scheduled (starts at `atBeat`);
	 * `deadlineMs` (page ms) is when it plays now instead (link-arm-policy), `reason` what it waits on. */
	armed: LinkArmView | null;
	/** LINK-115: how the last quantized play ended (on the bar, played now and why, cancelled). */
	lastArm: LinkLastArm | null;
	lastError: string | null;
	/** LINKCLOCK-01: the page's Link clock poll is slow or silent, as a field: the drop policy reads
	 * this, never the wording of `lastError` (which lists one error of several). */
	clockIssue: LinkClockIssue;
	/** Why the role last changed on its own (another peer took the timeline), or null. */
	roleReason: string | null;
	/** The deck the session drives (master deck), or null when none is playing. */
	lockedDeck: number | null;
	/** Last tempo change a peer made while this laptop was ON AIR ("Peer changed tempo to 126.00"), for a toast. */
	tempoNotice: string | null;
	/** BEAT SYNC decks other than the master, each held on the session by its own lock. */
	followers: Record<number, LinkDeckView>;
	/** LINK-54: the engine's LINK state (GET /api/v1/link) while the B2B session is NOT running, so the
	 * panel can say "Link is on, press JOIN" when an agent joined LINK; null while B2B runs. */
	engineLink: { enabled: boolean; connected: boolean; peers: number | null } | null;
}

export type LinkArmStage = 'waiting_grid' | 'scheduling' | 'scheduled';

/** LINKCLOCK-01: the page's Link clock poll trouble: slow (late), silent (past the silent line), or none. */
export type LinkClockIssue = 'slow' | 'silent' | null;

export interface LinkArmView {
	deck: number;
	/** The session beat the deck's downbeat lands on, null until the start is scheduled. */
	atBeat: number | null;
	stage: LinkArmStage;
	deadlineMs: number;
	reason: string | null;
}

export interface LinkLastArm {
	deck: number;
	outcome: 'on_bar' | 'played_now' | 'cancelled' | 'failed';
	reason: string | null;
	/** Wall-clock ISO time it ended (UTC). */
	at: string;
}

/** `LINK_QUANTUM` (link-session-math): written out so this leaf imports nothing. */
const QUANTUM = 4;

export const linkSession = $state<LinkSessionView>({
	enabled: false,
	connected: false,
	peers: 0,
	bpm: null,
	quantum: QUANTUM,
	beat: null,
	phase: null,
	role: 'following',
	lockState: 'off',
	phaseErrorMs: null,
	barOffsetBeats: null,
	offsetMs: null,
	offsetJitterMs: null,
	rttMs: null,
	armed: null,
	lastArm: null,
	lastError: null,
	clockIssue: null,
	roleReason: null,
	lockedDeck: null,
	tempoNotice: null,
	followers: {},
	engineLink: null
});

/** Whether the Link chunk (`link-session-ui`) has loaded. Reactive, so a `$derived`
 * that asks `linkComponents()` before the chunk lands re-runs when it does. */
export const linkChunk = $state({ loaded: false });
