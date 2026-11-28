/**
 * AGENT-18: the UI-mirror publish, gated on tab leadership and the engine's
 * mirror lease. Split out of `ui-mirror.ts` (which reads the live audio engine
 * and cannot load under node:test) so the gating itself is unit tested.
 *
 * - Only the leader PUTs. Every PUT names its writer in `x-opendj-lease`; the
 *   first PUT after "Take control" (or a fresh user gesture) also carries
 *   `x-opendj-lease-takeover: 1`.
 * - A follower never PUTs blind. Every LEASE_RECHECK_MS, unless it is hidden,
 *   silent and without this browser's lock (AGENT-21), it reads `GET .../ui-mirror/lease` and CLAIMS leadership when
 *   the right tab is not leading (Mon 5 Oct 2026: an idle, backgrounded Chrome
 *   tab held the lease while an agent pane played the set, so the mirror said
 *   nothing was playing):
 *     - the lease is free (a lock holder only, so siblings never race at open);
 *     - the holder is hidden and silent (`holder_yieldable`) and this tab is visible;
 *     - this tab is playing and the holder is not (`holder_playing` false);
 *     - the operator touched this tab in the last GESTURE_CLAIM_MS and the
 *       holder is not playing (claimed with takeover).
 *   A claim that the engine refuses (409) demotes the tab again.
 * - A leader never PUTs blind either. Until a lease read or an accepted PUT
 *   has cleared it, a tab that becomes leader (a fresh page load, a reload, a
 *   promoted sibling) first reads the lease and applies the same claim rules.
 *   Tue 6 Oct 2026, main E2E run 37383098288: a reloaded page PUT into the
 *   previous page's still-live 10 s lease, and Chromium logs every 409 fetch
 *   as a console error that no catch can take back. Take control skips the
 *   read: its takeover header is the operator's decision.
 */
import { releaseBody } from '../api/release-body';
import type { TabLeadership } from './tab-leadership';

export const MIRROR_PATH = '/api/v1/state/ui-mirror';
export const LEASE_PATH = '/api/v1/state/ui-mirror/lease';
export const LEASE_HEADER = 'x-opendj-lease';
export const LEASE_TAKEOVER_HEADER = 'x-opendj-lease-takeover';
/** How often a follower asks the engine who leads and whether to claim. */
export const LEASE_RECHECK_MS = 2000;
/** A user gesture this recent makes this tab the operator's tab. */
export const GESTURE_CLAIM_MS = 10_000;

export interface MirrorLeaseState {
	held: boolean;
	holder: string | null;
	holder_playing?: boolean | null;
	holder_yieldable?: boolean | null;
	/** Taken with Take control: the engine will not hand it back to a playing tab. */
	holder_operator_claimed?: boolean | null;
}

export type ClaimDecision = { claim: false } | { claim: true; takeover: boolean; why: string };

/** Pure: should this follower claim leadership, given what the engine says? */
export function decideFollowerClaim(input: {
	lease: MirrorLeaseState;
	selfId: string;
	holdsLocalLock: boolean;
	visible: boolean;
	playing: boolean;
	gestureAgeMs: number | null;
}): ClaimDecision {
	const { lease } = input;
	if (lease.held && lease.holder === input.selfId) {
		// Our own lease outlived a lock a sibling just took: only a lock holder resumes.
		return input.holdsLocalLock ? { claim: true, takeover: false, why: 'ours' } : { claim: false };
	}
	if (!lease.held) {
		return input.holdsLocalLock ? { claim: true, takeover: false, why: 'free' } : { claim: false };
	}
	const holderPlaying = lease.holder_playing === true;
	if (input.playing && !holderPlaying && lease.holder_operator_claimed !== true) {
		return { claim: true, takeover: false, why: 'audible' };
	}
	if (input.visible && lease.holder_yieldable === true)
		return { claim: true, takeover: false, why: 'holder-hidden-idle' };
	if (input.gestureAgeMs !== null && input.gestureAgeMs <= GESTURE_CLAIM_MS && !holderPlaying) {
		return { claim: true, takeover: true, why: 'gesture' };
	}
	return { claim: false };
}

export interface LeasedMirrorPublisher {
	/** One publish tick: PUT as leader, or read the lease and maybe claim as follower. */
	publish(): void;
	/** True only while the engine has accepted this tab's latest mirror PUT. */
	isRegistered(): boolean;
	/** AGENT-19: settles when `isRegistered()` next becomes true (at once if it is). */
	whenRegistered(): Promise<void>;
	/** The engine answered 409 to an order poll: it no longer has this page on record. */
	forget(): void;
	/** Revoke callbacks immediately and settle requests before a successor may acquire the lease. */
	stop(): Promise<void>;
	/** A user gesture landed in this tab: recheck the lease on the next tick. */
	noteGesture(): void;
}

export function createLeasedMirrorPublisher(deps: {
	leadership: TabLeadership;
	clientId: string;
	build: () => Record<string, unknown>;
	/** Any deck audibly playing in THIS tab. */
	isPlaying: () => boolean;
	/** `document.visibilityState === 'visible'`. */
	isVisible: () => boolean;
	/** Called just before each leader PUT (the stall detector hangs off it). */
	beforePublish?: (nowMs: number) => void;
	now?: () => number;
}): LeasedMirrorPublisher {
	const now = deps.now ?? Date.now;
	let registered = false;
	let stopped = false;
	const pending = new Set<Promise<void>>();
	const track = (request: Promise<void>): void => {
		pending.add(request);
		void request.finally(() => pending.delete(request));
	};
	/** AGENT-19: wakes the order poll the moment a PUT is accepted, so a hidden
	 * tab never waits out a throttled timer before it starts claiming orders. */
	let registration: { promise: Promise<void>; resolve: () => void } | null = null;
	const setRegistered = (value: boolean): void => {
		registered = value;
		if (!registered || !deps.leadership.isLeader() || registration === null) return;
		registration.resolve();
		registration = null;
	};
	let leaseCheckInFlight = false;
	let lastLeaseCheckAtMs = Number.NEGATIVE_INFINITY;
	let lastGestureAtMs: number | null = null;
	/** A lease read or an accepted PUT says this leader may PUT without a 409. */
	let leaseCleared = false;
	let preflightInFlight = false;

	const decide = (lease: MirrorLeaseState): ClaimDecision =>
		decideFollowerClaim({
			lease,
			selfId: deps.clientId,
			holdsLocalLock: deps.leadership.holdsLocalLock(),
			visible: deps.isVisible(),
			playing: deps.isPlaying(),
			gestureAgeMs: lastGestureAtMs === null ? null : now() - lastGestureAtMs
		});

	/** Claim on a decision: a lock holder is promoted at once and its PUT is already cleared. */
	const claim = (decision: { takeover: boolean; why: string }): void => {
		if (stopped) return;
		console.info(`ui-mirror: claiming leadership (${decision.why})`);
		if (decision.takeover) lastGestureAtMs = null;
		leaseCleared = true;
		deps.leadership.claim({ takeover: decision.takeover });
	};

	const checkLease = (): void => {
		const nowMs = now();
		if (leaseCheckInFlight || nowMs - lastLeaseCheckAtMs < LEASE_RECHECK_MS) return;
		leaseCheckInFlight = true;
		lastLeaseCheckAtMs = nowMs;
		track(
			fetch(LEASE_PATH)
				.then(async (response) => {
					if (!response.ok) {
						releaseBody(response);
						console.error(`ui-mirror lease read failed: ${response.status}`);
						return;
					}
					const lease = (await response.json()) as MirrorLeaseState;
					if (stopped) return;
					const decision = decide(lease);
					if (decision.claim) claim(decision);
				})
				.catch(() => {
					// Engine down: stay a follower and ask again on a later tick.
				})
				.finally(() => {
					leaseCheckInFlight = false;
				})
		);
	};

	/** A new leader reads the lease before its first PUT; another browser's live lease demotes it. */
	const preflightLease = (): void => {
		if (preflightInFlight) return;
		preflightInFlight = true;
		lastLeaseCheckAtMs = now();
		track(
			fetch(LEASE_PATH)
				.then(async (response) => {
					if (!response.ok) {
						releaseBody(response);
						console.error(`ui-mirror lease read failed: ${response.status}`);
						return;
					}
					const lease = (await response.json()) as MirrorLeaseState;
					if (stopped || !deps.leadership.isLeader() || leaseCleared) return;
					const decision = decide(lease);
					if (decision.claim) {
						claim(decision);
						publish();
					} else if (typeof lease.holder === 'string') {
						deps.leadership.noteLeaseConflict(lease.holder);
					} else {
						console.error(
							`ui-mirror lease read refused a claim with no holder: ${JSON.stringify(lease)}`
						);
					}
				})
				.catch(() => {
					// Engine down: stay unconfirmed and read again on the next tick.
				})
				.finally(() => {
					preflightInFlight = false;
				})
		);
	};

	const publish = (): void => {
		if (stopped) return;
		if (!deps.leadership.isLeader()) {
			registered = false;
			leaseCleared = false;
			// A hidden, silent follower stays quiet toward the engine, unless it holds
			// this browser's lock: it is then the only tab here that can lead, and a
			// free lease must be re-claimed (AGENT-21, Tue 6 Oct 2026: a hidden lock
			// holder that had lost the lease never re-claimed it, and POST /commands
			// waited forever for a leader).
			if (deps.isVisible() || deps.isPlaying() || deps.leadership.holdsLocalLock()) checkLease();
			return;
		}
		const takeover = deps.leadership.consumeTakeover();
		if (takeover) leaseCleared = true;
		if (!leaseCleared) {
			preflightLease();
			return;
		}
		deps.beforePublish?.(now());
		const headers: Record<string, string> = {
			'content-type': 'application/json',
			[LEASE_HEADER]: deps.clientId
		};
		if (takeover) headers[LEASE_TAKEOVER_HEADER] = '1';
		track(
			fetch(MIRROR_PATH, { method: 'PUT', headers, body: JSON.stringify(deps.build()) })
				.then(async (response) => {
					if (response.status !== 409) {
						// The accepted PUT's body is never read: release it, or WebKit
						// keeps every 1 Hz Response (and its mirror-sized Request) alive.
						releaseBody(response);
						if (stopped) return;
						setRegistered(response.ok && deps.leadership.isLeader());
						if (registered) deps.leadership.noteLeaseAccepted();
						return;
					}
					// A 409's body IS read here (the refusal reason), which releases it;
					// fetch-body-release.test.mjs pins that every refusal leaves none open.
					const refusal = (await response.json()) as { reason?: string; holder?: unknown };
					if (stopped) return;
					if (refusal.reason === 'lease_held' && typeof refusal.holder === 'string') {
						setRegistered(false);
						leaseCleared = false;
						deps.leadership.noteLeaseConflict(refusal.holder);
					} else if (refusal.reason === 'stale_snapshot') {
						// Our own slow PUT overtaken by a newer one: the engine kept the
						// newer snapshot, which is the point. Nothing to demote, and the
						// page is still on record, so registration is unchanged (AGENT-19:
						// clearing it parked the order poll on a throttled timer).
						console.info('ui-mirror: an out-of-order publish was dropped by the engine');
					} else {
						setRegistered(false);
						// Not the lease: a real defect, logged rather than absorbed.
						console.error(`ui-mirror publish refused: ${JSON.stringify(refusal)}`);
					}
				})
				.catch(() => {
					// Engine down / WebKit `Load failed`: do not become an
					// unhandledrejection (Sentry OPEN-DJ-FE-F). Forget registration
					// until a later PUT is accepted, and read the lease before the next.
					registered = false;
					leaseCleared = false;
				})
		);
	};

	return {
		publish,
		isRegistered: () => registered && deps.leadership.isLeader(),
		whenRegistered: () => {
			if (registered && deps.leadership.isLeader()) return Promise.resolve();
			if (registration === null) {
				let resolve: () => void = () => {};
				const promise = new Promise<void>((done) => {
					resolve = done;
				});
				registration = { promise, resolve };
			}
			return registration.promise;
		},
		stop: () => {
			stopped = true;
			registered = false;
			return Promise.all([...pending]).then(() => undefined);
		},
		forget: () => {
			registered = false;
		},
		noteGesture: () => {
			lastGestureAtMs = now();
			lastLeaseCheckAtMs = Number.NEGATIVE_INFINITY;
		}
	};
}
