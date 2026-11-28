/**
 * Virtual USB (VUSB-05/06, private-path-redacted): the B2B peer's lent
 * playlists, shown in the USBs tab as one more stick.
 *
 * The borrower's engine serves the peer in the Play from USB wire shapes, so
 * the stick tree, panes and deck load are reused unchanged. What is new is
 * only the id namespace, which this module owns:
 *
 * - volume id `peer:<lender_id>`, volume uuid `peer-<lender_id>`
 * - track id `usb-peer-<lender_id>-<lender_stable_id>` (still in the `usb-`
 *   family, so every stick rule applies: read only, no library-only reads)
 * - pane id `usbpl:peer-<lender_id>:<node>` (usb-row-wire's own format)
 *
 * A physical stick's uuid is uppercase hex 8-4-4-4-12 and its track ids are
 * `usb-<UUID>-<n>`, so neither can start `peer` / `usb-peer-`.
 *
 * Pure and runeless so node tests load it directly.
 */

export const PEER_VOLUME_PREFIX = 'peer:';
export const PEER_UUID_PREFIX = 'peer-';
const LENDER_ID_RE = /^[0-9a-f]{12}$/;

export function isPeerVolumeId(volumeId: string): boolean {
	return volumeId.startsWith(PEER_VOLUME_PREFIX);
}

export function isPeerVolumeUuid(volumeUuid: string): boolean {
	return volumeUuid.startsWith(PEER_UUID_PREFIX);
}

/** `peer:<lender_id>` -> `peer-<lender_id>`; anything else is refused. */
export function peerVolumeUuid(volumeId: string): string {
	const lender = volumeId.slice(PEER_VOLUME_PREFIX.length);
	if (!isPeerVolumeId(volumeId) || !LENDER_ID_RE.test(lender)) {
		throw new Error(`${volumeId} is not a peer volume id (peer:<12 hex>)`);
	}
	return `${PEER_UUID_PREFIX}${lender}`;
}

/** The volume id a stick view is keyed by, from the uuid its library names. */
export function usbVolumeIdForUuid(volumeUuid: string): string {
	return isPeerVolumeUuid(volumeUuid)
		? `${PEER_VOLUME_PREFIX}${volumeUuid.slice(PEER_UUID_PREFIX.length)}`
		: `vol:${volumeUuid}`;
}

/** GET path of one stick library: the peer's through the b2b routes. */
export function usbLibraryPathForUuid(volumeUuid: string): string {
	const volumeId = usbVolumeIdForUuid(volumeUuid);
	const base = isPeerVolumeUuid(volumeUuid) ? '/api/v1/b2b/usb/volumes/' : '/api/v1/usb/volumes/';
	return `${base}${encodeURIComponent(volumeId)}/library`;
}

// ------------------------------------------------------------- the peer row

export interface PeerUsbVolume {
	id: string;
	name: string;
	lender_id: string;
	present: boolean;
	playlists: number | null;
	tracks: number | null;
	/** Digest of what the lender lends; it moves on any lend, unlend, rename or membership change. */
	revision: string;
}

export interface PeerUsbVolumesWire {
	volumes: PeerUsbVolume[];
	reason: string | null;
	message: string | null;
}

function _obj(raw: unknown, where: string): Record<string, unknown> {
	if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
		throw new Error(`peer usb: ${where} is not an object`);
	}
	return raw as Record<string, unknown>;
}

function _str(o: Record<string, unknown>, key: string, where: string): string {
	const v = o[key];
	if (typeof v !== 'string') throw new Error(`peer usb: ${where}.${key} is not a string`);
	return v;
}

function _bool(o: Record<string, unknown>, key: string, where: string): boolean {
	const v = o[key];
	if (typeof v !== 'boolean') throw new Error(`peer usb: ${where}.${key} is not a boolean`);
	return v;
}

function _nullableStr(o: Record<string, unknown>, key: string, where: string): string | null {
	return o[key] === null ? null : _str(o, key, where);
}

/** An explicit `null` (count unknown) or a non-negative integer; anything else is drift. */
function _count(o: Record<string, unknown>, key: string, where: string): number | null {
	const v = o[key];
	if (v === null) return null;
	if (typeof v !== 'number' || !Number.isInteger(v) || v < 0) {
		throw new Error(`peer usb: ${where}.${key} is not a count or null`);
	}
	return v;
}

/** GET /api/v1/b2b/usb/volumes, validated: a guessed volume would open the wrong library. */
export function parsePeerVolumes(raw: unknown): PeerUsbVolumesWire {
	const o = _obj(raw, 'volumes answer');
	if (!Array.isArray(o['volumes'])) throw new Error('peer usb: volumes is not an array');
	const volumes = o['volumes'].map((entry, i) => {
		const v = _obj(entry, `volumes[${i}]`);
		const id = _str(v, 'id', `volumes[${i}]`);
		peerVolumeUuid(id);
		return {
			id,
			name: _str(v, 'name', `volumes[${i}]`),
			lender_id: _str(v, 'lender_id', `volumes[${i}]`),
			present: _bool(v, 'present', `volumes[${i}]`),
			playlists: _count(v, 'playlists', `volumes[${i}]`),
			tracks: _count(v, 'tracks', `volumes[${i}]`),
			revision: _str(v, 'revision', `volumes[${i}]`)
		};
	});
	return {
		volumes,
		reason: _nullableStr(o, 'reason', 'volumes answer'),
		message: _nullableStr(o, 'message', 'volumes answer')
	};
}

/**
 * What the borrower's open peer tree depends on, from one volumes poll: the lender, its
 * lend revision and whether it is reachable. A lend change, or the peer going away or
 * coming back (which flips which tracks are present), makes the tree's cached manifest
 * stale. Null when no stick is listed.
 */
export function peerManifestSignature(wire: PeerUsbVolumesWire): string | null {
	const volume = wire.volumes[0];
	const reach = wire.reason === null ? 'live' : 'offline';
	return volume === undefined ? null : `${volume.id}|${volume.revision}|${reach}`;
}

const PEER_REASON_WORDS: ReadonlyMap<string, string> = new Map([
	['no_peer_url', 'No B2B peer linked'],
	['peer_unreachable', 'Peer unreachable'],
	['peer_refused', 'Peer refused (token, or LINK off there)'],
	['VUSB_PEER_ERROR', 'Peer USB error'],
	['VUSB_EXPORT_MALFORMED', 'Peer sent a bad playlist list']
]);

/** What the USBs tab draws for the peer: one stick row, or an inert row naming why not. */
export type PeerUsbRowView =
	| { kind: 'stick'; volume: PeerUsbVolume; title: string }
	| { kind: 'inert'; text: string; title: string };

export function peerUsbRowView(
	wire: PeerUsbVolumesWire | null,
	error: string | null
): PeerUsbRowView {
	if (error !== null) {
		return {
			kind: 'inert',
			text: 'Peer USB unavailable',
			title: `GET /api/v1/b2b/usb/volumes failed: ${error}`
		};
	} else if (wire === null) {
		return {
			kind: 'inert',
			text: 'Looking for the peer...',
			title: 'Asking this engine for the B2B peer'
		};
	}
	const volume = wire.volumes[0];
	if (volume === undefined) {
		const reason = wire.reason ?? 'unknown';
		return {
			kind: 'inert',
			text: PEER_REASON_WORDS.get(reason) ?? `Peer USB unavailable (${reason})`,
			title: wire.message ?? reason
		};
	}
	const lent =
		volume.tracks === 0
			? 'lends nothing yet'
			: `lends ${volume.playlists ?? '?'} playlists, ${volume.tracks ?? '?'} tracks`;
	// Listed with a reason: the peer is unreachable and this is the last export seen.
	const offline =
		wire.reason === null
			? ''
			: ` Offline (${wire.message ?? wire.reason}): only cached tracks load.`;
	return {
		kind: 'stick',
		volume,
		title: `${volume.name} ${lent}. Tracks are copied into this laptop's peer cache when loaded, never into your library.${offline}`
	};
}

// ------------------------------------------------------------- lending

export interface LendShare {
	playlist_id: string;
	name: string | null;
	track_count: number;
	shared_at: string;
	missing: boolean;
}

export function parseShares(raw: unknown): LendShare[] {
	const o = _obj(raw, 'shares answer');
	if (!Array.isArray(o['shares'])) throw new Error('peer usb: shares is not an array');
	return o['shares'].map((entry, i) => {
		const s = _obj(entry, `shares[${i}]`);
		const count = s['track_count'];
		if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) {
			throw new Error(`peer usb: shares[${i}].track_count is not a count`);
		}
		return {
			playlist_id: _str(s, 'playlist_id', `shares[${i}]`),
			name: _nullableStr(s, 'name', `shares[${i}]`),
			track_count: count,
			shared_at: _str(s, 'shared_at', `shares[${i}]`),
			missing: _bool(s, 'missing', `shares[${i}]`)
		};
	});
}

/** My playlists that are not lent yet, by name, for the "Lend a playlist" picker. */
export function lendCandidates(
	playlists: readonly { playlist_id: string; name: string }[],
	shares: readonly LendShare[]
): { playlist_id: string; name: string }[] {
	const lent = new Set(shares.map((s) => s.playlist_id));
	return playlists
		.filter((p) => !lent.has(p.playlist_id))
		.map((p) => ({ playlist_id: p.playlist_id, name: p.name }))
		.sort((a, b) => a.name.localeCompare(b.name) || a.playlist_id.localeCompare(b.playlist_id));
}

/** One lent row's label: a deleted playlist says so instead of vanishing. */
export function shareLabel(share: LendShare): string {
	return share.missing || share.name === null
		? `${share.playlist_id} (deleted)`
		: `${share.name} (${share.track_count})`;
}
