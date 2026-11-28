/**
 * TOPBAR-02 (the maintainer, Sun 11 Oct 2026): the top bar B2B LINK button is neutral
 * (the normal top-bar button) unless it is actively LINKED or PAIRED. Purple
 * (`--rb-link`) means one of:
 *   linked  Link is joined, healthy, and at least one other peer is in the session;
 *   paired  a paired Open DJ laptop answers live over the PEER connection.
 * Joined but alone, faulted, off, or a stale PEER answer: neutral.
 */
import { peerFreshness, type PeerStoreView } from './b2b-peer';

export interface LinkButtonToneInput {
	tempo: { enabled: boolean; connected: boolean; error: string | null; peers: number | null };
	peer: Pick<PeerStoreView, 'reason' | 'answer' | 'liveness' | 'livenessAtMs'>;
	nowMs: number;
}

/** True while the B2B LINK button should wear the Link purple. */
export function linkButtonLinked({ tempo, peer, nowMs }: LinkButtonToneInput): boolean {
	const linked = tempo.enabled && tempo.connected && tempo.error === null && (tempo.peers ?? 0) > 0;
	const paired = peer.reason === null && peer.answer !== null && peerFreshness(peer, nowMs).live;
	return linked || paired;
}
