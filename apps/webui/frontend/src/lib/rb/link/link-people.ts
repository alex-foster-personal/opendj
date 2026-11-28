/**
 * B2B Link people, pure half (mock v5 V3-1, V3-3, V4-2): who is linked, as
 * faces in the LINK button (M-04 / M-40), one beat-meter row per DJ (M-03),
 * the lock dot (M-05), the panel chip (M-12) and the people list (M-14).
 * No Svelte, no DOM, so the button, the panel, the agent mirror and the unit
 * tests read the same rows.
 *
 * Honest about what Link carries: Link reports a peer COUNT only. A name,
 * a turn and a master track exist only for the Open DJ laptop the PEER row
 * reads (`peer`); any other Link app is a counted row with `--` fields whose
 * titles say why. Role words are YOUR TURN / THEIR TURN (the maintainer, Sat 10 Oct
 * 2026, 20:37 BST): only the DJ whose turn it is carries the tag.
 */
import type { LinkSessionView } from './link-session-state.svelte';
import { effectiveLockState, linkHasPeer, linkPresence } from './link-view';
import { PEER_FALLBACK_NAME } from './b2b-shout';

export type FaceKind = 'me' | 'them' | 'other';

export interface Face {
	id: 'local' | 'peer' | 'others';
	initial: string;
	kind: FaceKind;
	title: string;
}

export interface PersonMaster {
	deck: number;
	title: string | null;
	key: string | null;
}

export interface PeoplePeer {
	/** The peer's DJ name as shown (peerDisplayName), never a hostname. */
	name: string;
	/** True while the PEER row's answer is fresh. */
	live: boolean;
	master: PersonMaster | null;
}

export interface PeopleInput {
	view: Pick<LinkSessionView, 'enabled' | 'connected' | 'peers' | 'role'> & {
		engineLink?: LinkSessionView['engineLink'];
	};
	/** This laptop's DJ name, null when none is set yet (the panel asks). */
	localName: string | null;
	localMaster: PersonMaster | null;
	peer: PeoplePeer | null;
}

export interface PersonRow {
	id: Face['id'];
	face: Face;
	name: string;
	nameTitle: string;
	/** YOUR TURN on the leader's row when it is this laptop, THEIR TURN when it is the peer; null for a follower. */
	turn: { label: 'YOUR TURN' | 'THEIR TURN'; title: string } | null;
	master: { text: string; title: string };
	/** Which meter row (M-03) belongs to this person, null when Link carries no beat for them. */
	meter: 'local' | 'peer' | null;
}

const UNKNOWN = '--';

/** First letter, upper case; `?` when there is no name yet. */
export function faceInitial(name: string | null): string {
	const trimmed = name?.trim() ?? '';
	return trimmed === '' || trimmed === PEER_FALLBACK_NAME ? '?' : trimmed.charAt(0).toUpperCase();
}

function _master(master: PersonMaster | null, whose: string): PersonRow['master'] {
	if (master === null)
		return { text: UNKNOWN, title: `${whose} master deck: no track on a master deck` };
	const title = master.title ?? 'untitled';
	return {
		text: `master D${master.deck}: ${title}${master.key === null ? '' : ` · ${master.key}`}`,
		title: `${whose} master deck ${master.deck}: ${title}${master.key === null ? ', key unknown' : `, key ${master.key}`}`
	};
}

/** The people rows, this laptop first. Empty until Link is joined: the B2B session, or after a
 * page reload the engine's joined Link (LINK-98), which names people but claims no turn. */
export function linkPeopleRows(input: PeopleInput): PersonRow[] {
	const { view } = input;
	const presence = linkPresence(view);
	if (!presence.enabled) return [];
	const leading = !presence.adopted && presence.connected && view.role === 'on_air';
	const localName = input.localName ?? 'No name yet';
	const rows: PersonRow[] = [
		{
			id: 'local',
			face: {
				id: 'local',
				initial: faceInitial(input.localName),
				kind: 'me',
				title: `${localName} (you)`
			},
			name: `${localName} (you)`,
			nameTitle:
				input.localName === null
					? 'This laptop has no DJ name yet: type one above, the other DJ sees it.'
					: 'Your DJ name: the other DJ sees it on faces, bubbles and the PEER row.',
			turn: leading
				? {
						label: 'YOUR TURN',
						title: 'Your turn: the Link session follows your master deck, tempo and bar 1.'
					}
				: null,
			master: _master(input.localMaster, 'Your'),
			meter: 'local'
		}
	];
	if (!presence.connected) return rows;
	let counted = presence.peers;
	// The Open DJ peer counts as one of Link's peers only while Link has any.
	if (input.peer !== null && presence.peers > 0) {
		const peer = input.peer;
		counted -= 1;
		// One laptop leads at a time. While this one follows with a single peer, the peer leads.
		const theirTurn = !presence.adopted && !leading && presence.peers === 1;
		rows.push({
			id: 'peer',
			face: { id: 'peer', initial: faceInitial(peer.name), kind: 'them', title: peer.name },
			name: peer.name,
			nameTitle: `${peer.name}: the other DJ, read over the paired connection (PEER row)`,
			turn: theirTurn
				? {
						label: 'THEIR TURN',
						title: `${peer.name}'s turn: the Link session follows their master deck. Take over to lead.`
					}
				: null,
			master: peer.live
				? _master(peer.master, `${peer.name}'s`)
				: {
						text: UNKNOWN,
						title: `${peer.name}'s master deck: unknown, the engine no longer calls the PEER answer live`
					},
			meter: peer.live ? 'peer' : null
		});
	}
	if (counted > 0) {
		const name = counted === 1 ? '1 other Link app' : `${counted} other Link apps`;
		rows.push({
			id: 'others',
			face: { id: 'others', initial: String(counted), kind: 'other', title: name },
			name,
			nameTitle: `Link peers with no paired Open DJ connection (rekordbox, Traktor, djay, another laptop): ${counted}. Link reports them by count only.`,
			turn: null,
			master: { text: UNKNOWN, title: 'Master track unknown: Link carries tempo and beat only' },
			meter: null
		});
	}
	return rows;
}

/** The faces in the LINK button (M-04): just yours until someone links. */
export function linkFaces(rows: PersonRow[]): Face[] {
	return rows.map((row) => row.face);
}

// ----- lock dot (M-05) ---------------------------------------------------------

export interface LockDot {
	tone: 'ok' | 'warn' | 'bad';
	word: string;
	title: string;
}

/**
 * The LINK button's dot: green locked, amber settling, red alone. The word goes
 * in the hover. Null while Link is off (no dot at all).
 */
export function linkLockDot(view: LinkSessionView): LockDot | null {
	if (!view.enabled) return null;
	if (!linkHasPeer(view)) {
		return {
			tone: 'bad',
			word: 'alone',
			title: 'Not linked: no one else is in the Link session yet. Click to open B2B Link.'
		};
	}
	const state = effectiveLockState(view);
	if (view.role === 'on_air' || state === 'locked') {
		return {
			tone: 'ok',
			word: 'locked',
			title:
				view.role === 'on_air'
					? 'Linked. Your turn: the session follows your master deck.'
					: 'Linked. Your decks: locked to the shared beat.'
		};
	}
	if (state === 'lost' || state === 'no_carabiner' || state === 'no_peers' || state === 'off') {
		return {
			tone: 'bad',
			word: state === 'lost' ? 'lost' : 'alone',
			title: 'Connection lost. Playing on at the last tempo.'
		};
	}
	return {
		tone: 'warn',
		word: state === 'drift' ? 'drifted' : 'settling',
		title: `Linked. Your decks: ${state === 'drift' ? 'drifted, correcting' : 'settling onto the beat'}.`
	};
}

// ----- panel chip (M-12) -------------------------------------------------------

export interface PanelChip {
	label: string;
	tone: 'ok' | 'warn' | 'bad' | 'off';
	title: string;
}

/** The panel header chip: "linked · 2 people", "not linked", or "off". */
export function linkPanelChip(view: LinkSessionView, rows: PersonRow[]): PanelChip {
	const presence = linkPresence(view);
	if (presence.adopted) {
		const others = presence.connected ? presence.peers : 0;
		return {
			label: 'Link on · press JOIN',
			tone: 'warn',
			title: `Link is on on this laptop (${others} other peer${others === 1 ? '' : 's'}), but this page has not joined B2B yet: press JOIN to lock tempo and bar phase.`
		};
	}
	if (!view.enabled)
		return {
			label: 'off',
			tone: 'off',
			title: 'Link is off on this laptop. Press JOIN to share tempo with the other laptop.'
		};
	if (!linkHasPeer(view))
		return {
			label: 'not linked',
			tone: 'bad',
			title: 'Joined, but no one else is in the Link session yet.'
		};
	const people = 1 + view.peers;
	const known = rows.filter((r) => r.id !== 'others').length;
	return {
		label: `linked · ${people} people`,
		tone: 'ok',
		title: `${people} people in the Link session: you and ${view.peers} other${view.peers === 1 ? '' : 's'}${known < people ? ' (Link counts every app; names come only from a paired Open DJ laptop)' : ''}.`
	};
}

// ----- beat meters (M-03) ------------------------------------------------------

/** Beat within the bar (0-based) at `positionMs` from an ANLZ grid of `{t seconds, n 1..4}`; null before the first beat. */
export function beatInBarAt(
	beats: ReadonlyArray<{ t: number; n: number }>,
	positionMs: number
): number | null {
	const t = positionMs / 1000;
	if (beats.length === 0 || t < beats[0].t) return null;
	let lo = 0;
	let hi = beats.length - 1;
	if (t >= beats[hi].t) return beats[hi].n - 1;
	while (hi - lo > 1) {
		const mid = (lo + hi) >> 1;
		if (beats[mid].t <= t) lo = mid;
		else hi = mid;
	}
	return beats[lo].n - 1;
}

/** The peer's master-deck beat in the bar from its fractional grid beat (beat 0 = the grid's first beat, a downbeat). */
export function peerBeatInBar(beat: number | null, quantum: number): number | null {
	if (beat === null || !(quantum > 0)) return null;
	return ((Math.floor(beat) % quantum) + quantum) % quantum;
}
