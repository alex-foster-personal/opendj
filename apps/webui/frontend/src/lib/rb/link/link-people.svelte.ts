/**
 * B2B Link people, live half: the one place the LINK button, the panel and the
 * agent mirror get who is linked (M-03/04/12/14), plus the two people toasts:
 * "<name> joined the Link session" (M-71) and the EQ hint result (M-28).
 * Pure decisions live in `link-people.ts`.
 */
import { DECK_IDS } from '$lib/player/constants';
import { getDeckState } from '$lib/player/state.svelte';
import { pushToast } from '$lib/stores.svelte';
import { linkSession } from './link-session-state.svelte';
import { peerDecks } from './b2b-peer.svelte';
import { peerFreshness, primaryPeerDeck } from './b2b-peer';
import { PEER_FALLBACK_NAME, peerDisplayName, type Shout } from './b2b-shout';
import { shoutStore } from './b2b-shout.svelte';
import { localDjName } from './b2b-name.svelte';
import {
	beatInBarAt,
	linkPeopleRows,
	peerBeatInBar,
	type PeoplePeer,
	type PersonMaster,
	type PersonRow
} from './link-people';
import { LINK_QUANTUM_DEFAULT } from './link-view';

/** The peer's DJ name for UI copy, capitalized; null when there is no peer answer. */
export function peerDjName(): string | null {
	const answer = peerDecks.answer;
	if (answer === null) return null;
	const raw = peerDisplayName(answer.machine);
	return raw === PEER_FALLBACK_NAME ? raw : raw.charAt(0).toUpperCase() + raw.slice(1);
}

function _localMaster(): PersonMaster | null {
	const deck = DECK_IDS.find(
		(d) => getDeckState(d).is_master && getDeckState(d).stable_id !== null
	);
	if (deck === undefined) return null;
	const st = getDeckState(deck);
	return { deck, title: st.title, key: st.key };
}

function _peer(nowMs: number): PeoplePeer | null {
	const answer = peerDecks.answer;
	const name = peerDjName();
	if (answer === null || name === null) return null;
	const deck = primaryPeerDeck(answer);
	return {
		name,
		live: peerFreshness(peerDecks, nowMs).live,
		master:
			deck === null || !deck.is_master
				? null
				: { deck: deck.deck, title: deck.title, key: deck.key_camelot }
	};
}

/** Who is linked, now. Read inside a $derived; pass a ticking `nowMs` so a stale PEER answer turns to -- on time. */
export function currentPeopleRows(nowMs: number): PersonRow[] {
	return linkPeopleRows({
		view: linkSession,
		localName: localDjName(),
		localMaster: _localMaster(),
		peer: _peer(nowMs)
	});
}

/** M-03: each DJ's master-deck beat in the bar (0-based), null when unknown. Cheap: one binary search. */
export function peopleBeatsInBar(nowMs: number): { local: number | null; peer: number | null } {
	const quantum = linkSession.quantum > 0 ? linkSession.quantum : LINK_QUANTUM_DEFAULT;
	const master = DECK_IDS.find((d) => getDeckState(d).is_master);
	const st = master === undefined ? null : getDeckState(master);
	const local =
		st === null || st.anlz === null || !st.playing
			? null
			: beatInBarAt(st.anlz.beatgrid.beats, st.position_ms);
	const answer = peerDecks.answer;
	const deck = answer === null ? null : primaryPeerDeck(answer);
	let peer: number | null = null;
	if (
		deck !== null &&
		deck.playing &&
		peerDecks.receivedAtMs !== null &&
		peerFreshness(peerDecks, nowMs).live
	) {
		const elapsed = Math.min(Math.max(nowMs - peerDecks.receivedAtMs, 0), 2000);
		const beat =
			deck.beat === null || deck.current_bpm === null
				? deck.beat
				: deck.beat + (elapsed * deck.current_bpm) / 60000;
		peer = peerBeatInBar(beat, quantum);
	}
	return { local, peer };
}

// ----- toasts -------------------------------------------------------------------

/** M-71 copy. */
export function joinedToastText(name: string): string {
	return `${name} joined the Link session. Tempo and beat are shared now.`;
}

/** M-28 copy: the result of an EQ hint, seen on the sender's laptop. */
export function eqHintResultText(name: string, deck: number, band: string): string {
	return `${name} killed the ${band} on deck ${deck}.`;
}

/** A knob at or under this (0..1, 0.5 flat) reads as killed: the mock's kill threshold. */
export const EQ_KILL_AT = 0.02;
/** Watch an EQ hint's deck this long after it is sent. */
export const EQ_HINT_WATCH_MS = 60_000;
/** How long the join toast waits for the PEER answer to name who joined. */
export const JOIN_NAME_WAIT_MS = 2000;

/** EQ hints sent from here still being watched, newest last. */
export function watchedEqHints(
	outgoing: readonly Shout[],
	nowMs: number,
	toasted: ReadonlySet<string>
): Shout[] {
	return outgoing.filter(
		(s) =>
			s.eq_hint != null &&
			s.reply !== 'down' &&
			!toasted.has(s.id) &&
			nowMs - s.at_ms <= EQ_HINT_WATCH_MS
	);
}

/**
 * Install the people toasts (call once from the live LINK button; returns the
 * cleanup). Polls the stores twice a second; allocates only on a change.
 */
export function installLinkPeopleToasts(): () => void {
	let lastPeers = linkSession.connected ? linkSession.peers : 0;
	let joinTimer: ReturnType<typeof setTimeout> | null = null;
	const toastedHints = new Set<string>();
	// A hint toasts only after its knob was seen up and then killed, never for a knob already down.
	const seenUp = new Set<string>();
	const timer = setInterval(() => {
		const peers = linkSession.enabled && linkSession.connected ? linkSession.peers : 0;
		if (peers > lastPeers && joinTimer === null) {
			const started = Date.now();
			const fire = () => {
				const name = peerDjName();
				if (
					(name === null || name === PEER_FALLBACK_NAME) &&
					Date.now() - started < JOIN_NAME_WAIT_MS
				) {
					joinTimer = setTimeout(fire, 250);
					return;
				}
				joinTimer = null;
				pushToast(
					joinedToastText(name === null || name === PEER_FALLBACK_NAME ? 'Another DJ' : name),
					'info',
					undefined,
					undefined,
					{},
					'link-peer-joined'
				);
			};
			fire();
		}
		lastPeers = peers;
		const feed = shoutStore.feed;
		const answer = peerDecks.answer;
		if (feed === null || answer === null) return;
		for (const shout of watchedEqHints(feed.outgoing, Date.now(), toastedHints)) {
			const hint = shout.eq_hint!;
			const deck = answer.decks.find((d) => d.deck === hint.deck);
			const value = deck?.eq?.[hint.band];
			if (typeof value !== 'number') continue;
			if (value > EQ_KILL_AT) seenUp.add(shout.id);
			else if (seenUp.has(shout.id)) {
				toastedHints.add(shout.id);
				pushToast(
					eqHintResultText(peerDjName() ?? 'The other DJ', hint.deck, hint.band),
					'info',
					undefined,
					undefined,
					{},
					'link-eq-hint-result'
				);
			}
		}
	}, 500);
	return () => {
		clearInterval(timer);
		if (joinTimer !== null) clearTimeout(joinTimer);
	};
}
