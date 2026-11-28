/**
 * Shared booth wire TYPES (contract v3 "Messages", "Frontend": `booth-protocol.ts` is types only).
 *
 * The engine (`apps/b2b_booth`) validates and decides everything; the page sends intents to its own
 * engine (`POST /api/v1/b2b/booth/intent`, `/position`) and renders what the engine pushes on
 * `GET /api/v1/b2b/booth/stream` (`BoothPush`). Shapes here mirror `apps/b2b_booth/protocol.py`.
 * Times are Link host time in microseconds (`*_link_us`) on THIS laptop's clock: the engine
 * converts the partner's times before pushing them.
 */

export type BoothSide = 'inviter' | 'joiner';
export type BoothRole = 'audio' | 'control';
export type DeckNo = 1 | 2 | 3 | 4;
export type BoothUnit =
	| 'deck:1'
	| 'deck:2'
	| 'deck:3'
	| 'deck:4'
	| 'strip:1'
	| 'strip:2'
	| 'strip:3'
	| 'strip:4'
	| 'xfader'
	| 'master';
export type BoothState = 'off' | 'opening' | 'live' | 'degraded';

export const BOOTH_UNITS: readonly BoothUnit[] = [
	'deck:1',
	'deck:2',
	'deck:3',
	'deck:4',
	'strip:1',
	'strip:2',
	'strip:3',
	'strip:4',
	'xfader',
	'master'
];

export function otherSide(side: BoothSide): BoothSide {
	return side === 'inviter' ? 'joiner' : 'inviter';
}

// ----------------------------------------------------------------- discrete ops

export interface BoothTrack {
	sha256: string;
	bytes: number;
	title: string;
	artist: string;
	bpm: number | null;
	key: string | null;
	duration_s: number;
	owner_track_id: string;
}

export interface PositionedFields {
	deck: DeckNo;
	at_link_us: number;
	pos_frames: number;
}

export type GrabReason = 'unheld' | 'lapsed' | 'yield' | 'silence';

export type BoothOp =
	| { op: 'load'; deck: DeckNo; track: BoothTrack }
	| ({ op: 'play' | 'pause' | 'cue' | 'seek' | 'hotcue' } & PositionedFields)
	| ({ op: 'loop'; loop: { in: number; out: number } } & PositionedFields)
	| { op: 'loop_off'; deck: DeckNo }
	| { op: 'grab'; unit: BoothUnit; phase: 'ask' | 'granted'; reason?: GrabReason }
	| { op: 'yield' | 'refuse' | 'release' | 'locked'; unit: BoothUnit }
	| { op: 'onair'; side: BoothSide }
	| {
			op: 'setting';
			side: BoothSide;
			lock_half_on_turn?: boolean;
			audio_laptop?: BoothSide;
			two_outputs?: boolean;
	  }
	| { op: 'end' }
	/** B2BBOOTH-124: the audio laptop's page has deck `deck`'s committed load `seq` (0: none) loaded, at `pos_frames`. */
	| { op: 'ready'; deck: DeckNo; seq: number; pos_frames: number };

/** One op as committed by the inviter's engine: `seq` monotonic per epoch from 1. */
export interface CommittedOp {
	seq: number;
	by: BoothSide;
	op: BoothOp;
	pid: number | null;
	/** Present when a partner time could not be put on this laptop's clock yet. */
	clock?: 'unknown';
}

// ----------------------------------------------------------------- continuous controls

/** The controls that travel; `cue_bus`, `cue_volume`, `cue_mix` and `master_out_level` are this
 * laptop's own outputs and never do (the engine refuses them `local_only`). */
export type BoothCtl =
	| 'tempo'
	| 'pitch_bend'
	| 'jog'
	| 'trim'
	| 'eq.low'
	| 'eq.mid'
	| 'eq.high'
	| 'filter'
	| 'fader'
	| 'xfader'
	| 'master_gain'
	| `fx.${number}.on`
	| `fx.${number}.amount`;

export interface BoothControl {
	side: BoothSide;
	unit: BoothUnit;
	ctl: BoothCtl;
	value: number;
	/** Per (unit, ctl) monotonic from the holder; the engine keeps the newest. */
	cseq: number;
	at_link_us: number;
	clock?: 'unknown';
}

export interface BoothPosition {
	deck: DeckNo;
	pos_frames: number;
	at_link_us: number;
	rate: number;
	clock?: 'unknown';
}

// ----------------------------------------------------------------- engine state

export interface BoothSettings {
	audio_laptop: BoothSide;
	two_outputs: boolean;
	lock_half_on_turn: Record<BoothSide, boolean>;
}

export interface UnitView {
	holder: BoothSide | null;
	pending: BoothSide | null;
	/** Under the turn lock now: a grab by the other DJ than `locked_by` ends `locked`. */
	locked: boolean;
	locked_by: BoothSide | null;
	lease_until_us: number | null;
}

/** Why the engine refused an intent (`409 {detail: {code}}`, or a pushed `refusal`). */
export type BoothRefusal =
	| 'ended'
	| 'not_holder'
	| 'not_your_setting'
	| 'already_held'
	| 'already_asked'
	| 'no_pending_grab'
	| 'too_late'
	| 'not_open'
	| 'stale_epoch'
	| 'clock_unknown'
	| 'bad_time'
	| 'not_audio_laptop'
	| 'local_only'
	/** B2BBOOTH-124: a ready report for an older load (a control laptop's is `not_audio_laptop`). */
	| 'stale_ready'
	/** B2BBOOTH-120: a load on a deck the turn lock covers (the engine grabs only what it may). */
	| 'locked';

/** Latency stamps (us, this laptop's Link clock): page input, its engine, the inviter's commit, this engine's receipt. */
export interface BoothTrace {
	page_us?: number | null;
	engine_us?: number | null;
	inviter_us?: number | null;
	peer_us?: number | null;
}

// ----------------------------------------------------------------- the push stream

/** B2BBOOTH-99: how THIS laptop resolved a deck's track (null with no track or no transfer wired). */
export interface BoothDeckResolution {
	state: string;
	stable_id?: string | null;
	reason?: string | null;
	percent?: number | null;
}

/** B2BBOOTH-99: a deck as the committed log left it, times on this laptop's clock (`clock: 'unknown'` when a joiner cannot convert yet). */
export interface BoothDeckView {
	deck: DeckNo;
	track: BoothTrack | null;
	playing: boolean;
	pos_frames: number | null;
	at_link_us: number | null;
	loop: unknown;
	clock?: 'unknown';
	resolution: BoothDeckResolution | null;
}

export interface BoothSnapshotPush {
	type: 'snapshot';
	state: BoothState;
	epoch: string | null;
	side: BoothSide | null;
	seq?: number;
	ops: CommittedOp[];
	controls?: BoothControl[];
	positions?: BoothPosition[];
	settings?: BoothSettings;
	role?: BoothRole;
	units?: Record<BoothUnit, UnitView>;
	onair?: BoothSide;
	decks?: BoothDeckView[];
}

export type BoothPush =
	| BoothSnapshotPush
	| { type: 'op'; committed: CommittedOp; trace?: BoothTrace }
	| { type: 'control'; control: BoothControl; trace?: BoothTrace }
	| { type: 'position'; position: BoothPosition }
	| { type: 'settings'; settings: BoothSettings; role: BoothRole }
	| { type: 'units'; units: Record<BoothUnit, UnitView> }
	| { type: 'decks'; decks: BoothDeckView[] }
	| { type: 'state'; state: BoothState }
	| { type: 'refusal'; pid: number; reason: BoothRefusal }
	/** The engine's answer to an `{id, intent}` or `{id, position}` frame this page sent up the socket. */
	| {
			type: 'answer';
			id: number | null;
			refused: BoothRefusal | string | null;
			status?: number;
			seq?: number | null;
			pid?: number | null;
			message?: string;
	  };
