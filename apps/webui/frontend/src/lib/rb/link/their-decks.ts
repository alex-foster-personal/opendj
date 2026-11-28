/**
 * B2BDECKS-01..03 (the maintainer, Mon 12 Oct 2026: "each person to know exactly what's on the other
 * person's decks"): the THEIR DECKS tab, pure half. One card per loaded deck of the other
 * laptop with everything that deck reports (track, artwork, position, BPM, key, playing,
 * MASTER, ON AIR, EQ, filter, channel fader, level) plus their crossfader, master FX and
 * take-over role, and the age of that state.
 *
 * Reads only the PEER store (`b2b-peer.svelte.ts`, which polls `GET
 * /api/v1/b2b/peer/now-playing`); every per-value rule is the PEER row's own
 * (`b2b-peer.ts`), so the tab and the row can never disagree. No Svelte, no DOM, no
 * fetch: tests/unit/their-decks.test.mjs covers every state.
 *
 * Fail closed, as the row does: a value the peer did not send is `--` with a title
 * naming it, a state the engine does not call live (LINKROLE-02) is never shown as live, and with no
 * peer there are no cards, only the named reason.
 */
import {
	formatClock,
	peerDeckOnAir,
	peerFreshness,
	peerMixView,
	peerPlayheadFraction,
	peerReadouts,
	projectPeerPosition,
	type PeerBuildVerdict,
	type PeerDeck,
	type PeerMixView,
	type PeerOnAir,
	type PeerReadout,
	type PeerNowPlaying,
	type PeerStoreView
} from './b2b-peer';

/** What the tab shows above the cards. */
export type TheirDecksState =
	'not_paired' | 'flag_off' | 'waiting' | 'offline' | 'stale' | 'empty' | 'live';

export interface TheirDeckCard {
	deck: number;
	stableId: string;
	title: string;
	artist: string;
	playing: boolean;
	isMaster: boolean;
	onAir: PeerOnAir;
	/** 0..1 of the track played, null when position or duration is unknown. */
	progress: number | null;
	progressTitle: string;
	elapsed: PeerReadout;
	remaining: PeerReadout;
	bpm: PeerReadout;
	key: PeerReadout;
	keyCamelot: string | null;
	mix: PeerMixView;
	/** The crossfader side this channel is assigned to, or `--`. */
	assign: PeerReadout;
	/** Path of the proxied cover (`GET /api/v1/b2b/peer/artwork/{deck}`), new per track. */
	artworkPath: string;
}

export interface TheirDecksView {
	state: TheirDecksState;
	/** Cards are shown dimmed (never as live) unless `live`. */
	live: boolean;
	/** One plain line for the state; the raw reason, error and URL only in `headlineTitle`. */
	headline: string;
	headlineTitle: string;
	machine: string;
	age: PeerReadout;
	role: PeerReadout | null;
	/** B2BROOM-02: whether the partner plays to the room; null with no cards. */
	speakers: PeerReadout | null;
	/** LINKCLOCK-02: the partner's audio clock while it is not healthy (being rebuilt, failed), else null. */
	clock: PeerReadout | null;
	/** LINKBUILD-01: the partner's build while its Link rules differ or are not stated, else null. */
	build: PeerReadout | null;
	crossfader: PeerMixView['crossfader'] | null;
	fx: PeerMixView['fx'] | null;
	cards: TheirDeckCard[];
}

/** The proxied cover of the peer's deck. The track id is only a cache key (the peer resolves the deck). */
export function peerArtworkPath(deck: number, stableId: string): string {
	return `/api/v1/b2b/peer/artwork/${deck}?track=${encodeURIComponent(stableId)}`;
}

function _stateOf(view: PeerStoreView, live: boolean): TheirDecksState {
	switch (view.reason) {
		case 'no_peer_url':
			return 'not_paired';
		case 'flag_off':
			return 'flag_off';
		case 'not_started':
			return view.answer === null ? 'waiting' : 'stale';
		case 'unreachable':
		case 'peer_refused':
		case 'peer_error':
		case 'no_page':
			return 'offline';
		case 'stale':
			return 'stale';
		case null:
			if (view.answer === null) return 'waiting';
			if (!live) return 'stale';
			return view.answer.decks.length === 0 ? 'empty' : 'live';
		default: {
			const unhandled: never = view.reason;
			throw new Error(`Unhandled peer reason: ${String(unhandled)}`);
		}
	}
}

function _headline(state: TheirDecksState, who: string, Who: string): string {
	switch (state) {
		case 'not_paired':
			return 'Not paired. Pair with the other laptop on the B2B PARTNER tab to see their decks.';
		case 'flag_off':
			return 'Link is off in this build, so their decks cannot be read.';
		case 'waiting':
			return `Waiting for the first answer from ${who}.`;
		case 'offline':
			return `${Who} is offline. Showing the last decks we saw, not live.`;
		case 'stale':
			return `No fresh answer from ${who}. Showing the last decks we saw, not live.`;
		case 'empty':
			return `${Who} has no track loaded.`;
		case 'live':
			return `Live from ${who}.`;
		default: {
			const unhandled: never = state;
			throw new Error(`Unhandled their-decks state: ${String(unhandled)}`);
		}
	}
}

/**
 * LINKROLE-02: age of the partner's deck state at `nowMs`, the same number the liveness verdict
 * judges (the engine's age plus the time since it reached this page). Null before any answer.
 */
export function peerStateAgeMs(view: PeerStoreView, nowMs: number): number | null {
	if (view.answer === null) return null;
	return peerFreshness(view, nowMs).ageMs;
}

function _age(view: PeerStoreView, nowMs: number, who: string): PeerReadout {
	const ageMs = peerStateAgeMs(view, nowMs);
	if (ageMs === null || view.answer === null || view.receivedAtMs === null) {
		return { text: '--', title: `Age of ${who}'s deck state: no answer yet` };
	}
	const sinceAnswer = Math.max(0, nowMs - view.receivedAtMs);
	const rtt = view.rttMs === null ? '' : `, round trip ${view.rttMs.toFixed(0)} ms`;
	return {
		text: `${(ageMs / 1000).toFixed(1)} s`,
		title:
			`Age of ${who}'s deck state: ${(ageMs / 1000).toFixed(1)} s = their page published it ` +
			`${view.answer.mirror_age_ms.toFixed(0)} ms before their engine answered, plus ${(sinceAnswer / 1000).toFixed(1)} s ` +
			`since that answer reached this laptop${rtt}. Older than ${((view.liveness?.max_age_ms ?? 0) / 1000).toFixed(1)} s is shown as not live (this engine's limit).`
	};
}

function _role(view: PeerStoreView, who: string): PeerReadout | null {
	const link = view.answer?.link ?? null;
	if (link === null) return null;
	return link.role === 'on_air'
		? {
				text: 'LEADS',
				title: `${who} has taken over: their laptop leads the session tempo (take-over ${link.took_seq ?? '--'}).`
			}
		: {
				text: 'FOLLOWING',
				title: `${who} follows the session tempo (take-over ${link.took_seq ?? '--'}).`
			};
}

/**
 * LINKCLOCK-02: the partner's audio clock while it is wrong or being rebuilt, so their drift has a
 * named reason here; null while healthy, unmeasured, or not reported (an older page).
 */
export function peerClockNotice(
	clock: PeerNowPlaying['audio_clock'] | null,
	who: string
): PeerReadout | null {
	if (clock === null || clock === undefined) return null;
	const why = clock.reason ?? 'no reason sent';
	switch (clock.state) {
		case 'healthy':
		case 'unmeasured':
			return null;
		case 'suspect':
		case 'mispaced':
			return {
				text: 'THEIR CLOCK OFF',
				title: `${who}'s audio clock is off speed (${why}), so their decks may drift from the beat until it recovers.`
			};
		case 'recovering':
			return {
				text: 'THEIR CLOCK REBUILDING',
				title: `${who}'s audio clock is being rebuilt${clock.recovery_step === null ? '' : ` (${clock.recovery_step})`}: ${why}. Their decks may skip or drift for a moment.`
			};
		case 'failed':
			return {
				text: 'THEIR CLOCK FAILED',
				title: `${who}'s audio clock could not be recovered: ${why}. Their decks may be off the beat.`
			};
		default: {
			const unhandled: never = clock.state;
			throw new Error(`Unhandled audio clock state: ${String(unhandled)}`);
		}
	}
}

/**
 * LINKBUILD-01: the engine's verdict on the partner's build, while it matters: different Link rules
 * (take-over and ON AIR may disagree) or a partner that does not state them (an older build).
 * Null for the same rules, a commit difference alone (information only), or no verdict.
 */
export function peerBuildNotice(
	build: PeerBuildVerdict | null | undefined,
	who: string
): PeerReadout | null {
	if (build === null || build === undefined) return null;
	switch (build.verdict) {
		case 'same':
		case 'different_build':
			return null;
		case 'different_rules':
			return {
				text: 'RULES DIFFER',
				title: `${build.message}. ${who}'s laptop and this one should run the same build.`
			};
		case 'unknown':
			return { text: 'THEIR BUILD OLDER', title: `${build.message}.` };
		default: {
			const unhandled: never = build.verdict;
			throw new Error(`Unhandled peer build verdict: ${String(unhandled)}`);
		}
	}
}

function _speakers(view: PeerStoreView, who: string): PeerReadout {
	const room = view.answer?.room ?? null;
	if (room === null)
		return {
			text: 'SPEAKERS --',
			title: `Speakers on ${who}'s laptop: not reported by peer (an older build)`
		};
	const path = room.room_path === 'room_only' ? 'the room output only' : 'the whole output';
	return room.speakers_on
		? { text: 'SPEAKERS ON', title: `${who}'s laptop plays to the room (Speakers on, ${path}).` }
		: {
				text: 'SPEAKERS OFF',
				title: `${who}'s laptop does not play to the room (Speakers off on ${path}); their headphones still hear it.`
			};
}

function _card(
	deck: PeerDeck,
	view: PeerStoreView,
	nowMs: number,
	live: boolean,
	who: string
): TheirDeckCard {
	const answer = view.answer;
	if (answer === null || view.receivedAtMs === null)
		throw new Error('a deck card needs a peer answer');
	// Frozen at the sample when not live: a dead peer's playhead must not run on.
	const positionS = projectPeerPosition(deck, view.receivedAtMs, live ? nowMs : view.receivedAtMs);
	const readouts = peerReadouts(deck, positionS, who);
	const progress = peerPlayheadFraction(positionS, deck.duration_s);
	const name = `${who}'s deck ${deck.deck}`;
	const assign = deck.crossfader_assign ?? null;
	return {
		deck: deck.deck,
		stableId: deck.stable_id,
		title: deck.title ?? '--',
		artist: deck.artist ?? '--',
		playing: deck.playing,
		isMaster: deck.is_master,
		// LINK-107: the tag says whose output it is; the demo partner is never heard.
		onAir: peerDeckOnAir(deck, who, answer.demo === true),
		progress,
		progressTitle:
			progress === null
				? `Progress of ${name}: unknown (no position or duration)`
				: `Progress of ${name}: ${(progress * 100).toFixed(0)}% played`,
		elapsed: {
			text: positionS === null ? '--:--' : formatClock(positionS),
			title:
				positionS === null
					? `Position of ${name}: unknown`
					: `Position of ${name}: ${formatClock(positionS)}${deck.duration_s === null ? '' : ` of ${formatClock(deck.duration_s)}`}${live && deck.playing ? ', advancing at its tempo between answers' : ''}`
		},
		remaining: readouts.remaining,
		bpm: readouts.bpm,
		key: readouts.key,
		keyCamelot: deck.key_camelot,
		mix: peerMixView(deck, answer, who),
		assign:
			assign === null
				? { text: '--', title: `Crossfader side of ${name}: not reported by peer` }
				: {
						text: assign,
						title: `Crossfader side of ${name}: ${assign === 'THRU' ? 'THRU (ignores the crossfader)' : assign}`
					},
		artworkPath: peerArtworkPath(deck.deck, deck.stable_id)
	};
}

/** Everything the THEIR DECKS tab paints at `nowMs`, from the PEER store. `who` is display-safe. */
export function theirDecksView(view: PeerStoreView, nowMs: number, who: string): TheirDecksView {
	const fresh = peerFreshness(view, nowMs);
	const live = view.reason === null && view.answer !== null && fresh.live;
	const state = _stateOf(view, live);
	const Who = who.length === 0 ? who : who[0].toUpperCase() + who.slice(1);
	const raw = [view.message, view.peerUrl === null ? null : `Peer URL: ${view.peerUrl}`].filter(
		(x): x is string => x !== null
	);
	const showCards = view.answer !== null && state !== 'not_paired' && state !== 'flag_off';
	const cards = showCards
		? [...view.answer!.decks]
				.sort((a, b) => a.deck - b.deck)
				.map((d) => _card(d, view, nowMs, live, who))
		: [];
	// Master FX are deck-independent: the same view the row builds (from any card).
	const fx = cards.length > 0 ? cards[0].mix.fx : null;
	const xf = view.answer?.crossfader;
	const crossfader: PeerMixView['crossfader'] | null = !showCards
		? null
		: typeof xf === 'number' && Number.isFinite(xf)
			? {
					known: true,
					frac: Math.max(0, Math.min(1, xf)),
					title: `Crossfader on ${who}'s mixer: ${xf.toFixed(2)} (0 = full A, 1 = full B)`
				}
			: { known: false, frac: 0, title: `Crossfader on ${who}'s mixer: not reported by peer` };
	return {
		state,
		live,
		headline: _headline(state, who, Who),
		headlineTitle: [_headline(state, who, Who), ...raw].join('\n'),
		machine: who,
		age: _age(view, nowMs, who),
		role: showCards ? _role(view, who) : null,
		speakers: showCards ? _speakers(view, who) : null,
		clock: showCards ? peerClockNotice(view.answer?.audio_clock ?? null, who) : null,
		build: showCards ? peerBuildNotice(view.peerBuild, who) : null,
		crossfader,
		fx,
		cards
	};
}
