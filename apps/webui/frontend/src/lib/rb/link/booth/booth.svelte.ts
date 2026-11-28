/**
 * Shared booth store, a THIN subscriber (contract v3 "Authority", "Frontend"; slice S1b).
 *
 * The ENGINE (`apps/b2b_booth`) holds the booth: epoch, ordered log, grab lease, turn lock,
 * settings, refusal reasons. This store only (1) keeps one stream to its own engine open
 * (`GET /api/v1/b2b/booth/stream`, a WebSocket; reconnects and starts again from the snapshot the
 * engine sends first) and re-emits what arrives, and (2) sends this laptop's intents to its own
 * engine: up the same socket as `{id, intent}` / `{id, position}` frames while it is open (one kept
 * connection, no request per knob move), else `POST /api/v1/b2b/booth/intent` / `/position`, the
 * same engine handlers. It decides nothing; the transport rule it
 * keeps (one control or sample in flight per key, the newest replacing an unsent older one) is
 * the same newest-wins rule the engine keeps toward the partner.
 *
 * CONSUMER API (the mirror slice S2b and the UI slice build on this):
 *
 *   const store = new BoothStore({ clock })              // or the page singleton `boothStore({ clock })`
 *   const stop = store.watch()                           // connect the engine stream (reconnects itself)
 *   store.view                                           // $state BoothView (state, side, role, units...)
 *   const off = store.subscribe(listener, { replay })    // BoothEvent stream, see below
 *   await store.propose(op)          -> { refused, seq, pid }   // a discrete input (load, play, grab...)
 *   store.sendControl({unit, ctl, value})                // a continuous input; refusals arrive as events
 *   store.sendPosition(deck, posFrames, rate, atLinkUs?) // the AUDIO laptop's 20 Hz samples
 *   await store.answerGrab(unit, 'yield' | 'refuse')     // the holder's answer to a pending grab
 *   store.noteOnAir(side)                                // the Link role moved (ON AIR)
 *   await store.setSettings({ lock_half_on_turn?, audio_laptop?, two_outputs? })
 *   store.holds(unit) / store.role / store.committed()
 *   store.catchUp()                  -> { seq, ops, controls, positions }   // S2c: a late consumer's start
 *
 * Changes from the wave-1 store (for S2b): `propose` and `answerGrab` return a Promise (the
 * engine's answer is the truth); `sendControl` returns nothing (a refusal arrives as a `refusal`
 * event and `view.last_refusal`); `sendPosition` takes an optional sample time; events carry an
 * optional `trace` (per-hop latency stamps). Controls and positions arrive on THIS laptop's Link
 * clock (the engine converted them).
 *
 * BoothEvent, delivered in the engine's order:
 *   { type: 'epoch', epoch }            a (new) epoch began: forget the previous one's state;
 *   { type: 'op', committed, trace? }   every committed discrete op, strictly in seq order, once;
 *   { type: 'control', control, trace? } the partner's newest continuous value of a (unit, ctl);
 *   { type: 'position', position }      a position sample from the audio laptop;
 *   { type: 'settings', settings, role } after any committed `setting` (role: audio | control);
 *   { type: 'units', units }            holders / pending / turn lock after any lease, onair or setting op;
 *   { type: 'decks', decks }            each deck's applied state and this laptop's track resolution (B2BBOOTH-107);
 *   { type: 'state', state }            off | opening | live | degraded;
 *   { type: 'refusal', reason, op?, pid? } the engine refused this laptop's intent, with its reason
 *                                       (`pid`: the proposal the inviter refused, as `propose` returned it).
 * `replay: true` first delivers the current epoch, state, settings, units, then every committed op so far.
 */
import { API_BASE } from '$lib/api/base';

import {
	BOOTH_UNITS,
	type BoothControl,
	type BoothDeckView,
	type BoothOp,
	type BoothPosition,
	type BoothPush,
	type BoothRefusal,
	type BoothRole,
	type BoothSettings,
	type BoothSide,
	type BoothSnapshotPush,
	type BoothState,
	type BoothTrace,
	type BoothUnit,
	type CommittedOp,
	type DeckNo,
	type UnitView
} from './booth-protocol';

export const BOOTH_PATH = '/api/v1/b2b/booth';
/** Reconnect backoff for the stream (ms); a 403 (booth flag off) waits the longest step. */
export const STREAM_BACKOFF_MS = [250, 500, 1000, 2000, 5000] as const;

export interface BoothView {
	state: BoothState;
	side: BoothSide | null;
	role: BoothRole | null;
	epoch: string | null;
	seq: number;
	onair: BoothSide | null;
	settings: BoothSettings | null;
	units: Record<BoothUnit, UnitView>;
	/** Each deck's applied state and resolution, as the engine last pushed it (B2BBOOTH-107). */
	decks: BoothDeckView[];
	/** The stream to this laptop's engine. */
	stream: 'idle' | 'connecting' | 'open' | 'closed';
	/** The last intent the engine refused, with its reason. */
	last_refusal: { op: string; reason: BoothRefusal | string } | null;
}

export type BoothEvent =
	| { type: 'epoch'; epoch: string | null }
	| { type: 'op'; committed: CommittedOp; trace?: BoothTrace }
	| { type: 'control'; control: BoothControl; trace?: BoothTrace }
	| { type: 'position'; position: BoothPosition }
	| { type: 'settings'; settings: BoothSettings; role: BoothRole }
	| { type: 'units'; units: Record<BoothUnit, UnitView> }
	| { type: 'decks'; decks: BoothDeckView[] }
	| { type: 'state'; state: BoothState }
	| { type: 'refusal'; reason: BoothRefusal | string; op?: string; pid?: number };

export type BoothListener = (event: BoothEvent, receivedLinkUs: number | null) => void;

/** B2BBOOTH-121: what Start / Leave got back: the engine's refusal code and message, or nulls. */
export interface BoothDoorResult {
	refused: string | null;
	message: string | null;
}

export interface IntentResult {
	refused: BoothRefusal | string | null;
	seq: number | null;
	pid: number | null;
}

/** The slice of `WebSocket` this store uses (tests pass a fake through `socket`). */
export interface BoothSocket {
	onopen: (() => void) | null;
	onmessage: ((event: { data: string }) => void) | null;
	onclose: ((event: { code: number }) => void) | null;
	onerror: (() => void) | null;
	send(data: string): void;
	close(): void;
}

export interface BoothStoreOptions {
	/** This laptop's Link host time in microseconds (`linkNowUs`), or null before the first ping. */
	clock: () => number | null;
	/** Engine base URL (default: this page's API base). */
	base?: string;
	socket?: (url: string) => BoothSocket;
	fetch?: typeof fetch;
}

type Body = Record<string, unknown>;

function emptyUnits(): Record<BoothUnit, UnitView> {
	const units = {} as Record<BoothUnit, UnitView>;
	for (const unit of BOOTH_UNITS)
		units[unit] = {
			holder: null,
			pending: null,
			locked: false,
			locked_by: null,
			lease_until_us: null
		};
	return units;
}

function streamUrl(base: string): string {
	const origin = base === '' ? window.location.origin : base;
	const url = new URL(`${BOOTH_PATH}/stream`, origin);
	url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
	return url.toString();
}

/** Newest-wins sender: at most one request in flight per key; a newer body replaces an unsent older one. */
class Coalescer {
	private readonly inFlight = new Set<string>();
	private readonly pending = new Map<string, Body>();
	replaced = 0;

	constructor(private readonly send: (body: Body) => Promise<void>) {}

	put(key: string, body: Body): void {
		if (this.inFlight.has(key)) {
			if (this.pending.has(key)) this.replaced += 1;
			this.pending.set(key, body);
			return;
		}
		this.inFlight.add(key);
		void this.send(body)
			.catch((error: unknown) =>
				console.error(`[booth] ${key}: ${error instanceof Error ? error.message : String(error)}`)
			)
			.finally(() => {
				this.inFlight.delete(key);
				const next = this.pending.get(key);
				if (next !== undefined) {
					this.pending.delete(key);
					this.put(key, next);
				}
			});
	}
}

export class BoothStore {
	readonly view: BoothView = $state({
		state: 'off',
		side: null,
		role: null,
		epoch: null,
		seq: 0,
		onair: null,
		settings: null,
		units: emptyUnits(),
		decks: [],
		stream: 'idle',
		last_refusal: null
	});

	private readonly options: BoothStoreOptions;
	private readonly base: string;
	private readonly listeners = new Set<BoothListener>();
	private history: CommittedOp[] = [];
	/** The engine's newest control per (unit, ctl), either side, and position per deck, this epoch:
	 * what a (re)installing mirror rebuilds the decks from (`catchUp`, slice S2c). */
	private readonly latestControls = new Map<string, BoothControl>();
	private readonly latestPositions = new Map<number, BoothPosition>();
	private socket: BoothSocket | null = null;
	private watching = false;
	private attempt = 0;
	private retry: ReturnType<typeof setTimeout> | null = null;
	private readonly controls: Coalescer;
	private readonly positions: Coalescer;
	private open = false;
	private nextId = 1;
	private readonly waiting = new Map<
		number,
		{ resolve: (result: IntentResult) => void; reject: (error: Error) => void }
	>();

	constructor(options: BoothStoreOptions) {
		this.options = options;
		this.base = options.base ?? API_BASE;
		this.controls = new Coalescer((body) =>
			this.send('intent', body).then((r) => this.noteRefusal(r, 'control'))
		);
		this.positions = new Coalescer((body) => this.send('position', body).then(() => undefined));
	}

	get role(): BoothRole | null {
		return this.view.role;
	}

	holds(unit: BoothUnit): boolean {
		return this.view.side !== null && this.view.units[unit].holder === this.view.side;
	}

	/** Committed ops of this epoch so far, in seq order (for a late consumer). */
	committed(): CommittedOp[] {
		return this.history.slice();
	}

	/** Everything this epoch so far, for a consumer that starts late (the mirror after a page
	 * reload): the committed ops up to `seq`, the newest control per (unit, ctl) of EITHER side
	 * (a reloaded page lost its own DJ's values too) and the newest position per deck. Read it and
	 * subscribe in the same task: every later event then arrives once, through the subscription. */
	catchUp(): {
		seq: number;
		ops: CommittedOp[];
		controls: BoothControl[];
		positions: BoothPosition[];
	} {
		return {
			seq: this.view.seq,
			ops: this.history.slice(),
			controls: [...this.latestControls.values()],
			positions: [...this.latestPositions.values()]
		};
	}

	subscribe(listener: BoothListener, options: { replay?: boolean } = {}): () => void {
		this.listeners.add(listener);
		if (options.replay) {
			const now = this.options.clock();
			listener({ type: 'epoch', epoch: this.view.epoch }, now);
			listener({ type: 'state', state: this.view.state }, now);
			if (this.view.settings !== null && this.view.role !== null)
				listener({ type: 'settings', settings: this.view.settings, role: this.view.role }, now);
			listener({ type: 'units', units: this.view.units }, now);
			for (const committed of this.history) listener({ type: 'op', committed }, now);
		}
		return () => this.listeners.delete(listener);
	}

	private emit(event: BoothEvent, now: number | null): void {
		for (const listener of this.listeners) listener(event, now);
	}

	// ------------------------------------------------------------- the stream

	/** Keep the engine stream open until the returned stop is called. */
	watch(): () => void {
		if (!this.watching) {
			this.watching = true;
			this.connect();
		}
		return () => this.unwatch();
	}

	unwatch(): void {
		this.watching = false;
		if (this.retry !== null) clearTimeout(this.retry);
		this.retry = null;
		this.socket?.close();
		this.socket = null;
		this.view.stream = 'closed';
	}

	private connect(): void {
		const make =
			this.options.socket ?? ((url: string) => new WebSocket(url) as unknown as BoothSocket);
		this.view.stream = 'connecting';
		const socket = make(streamUrl(this.base));
		this.socket = socket;
		socket.onopen = () => {
			this.attempt = 0;
			this.open = true;
			this.view.stream = 'open';
		};
		socket.onmessage = (message) => this.onPush(JSON.parse(message.data) as BoothPush);
		socket.onerror = () => undefined; // onclose follows and reconnects
		socket.onclose = () => {
			if (this.socket !== socket) return;
			this.socket = null;
			this.open = false;
			this.view.stream = 'closed';
			// Frames sent up a socket that closed have no answer coming; say so, never guess they applied.
			for (const [id, waiter] of this.waiting) {
				this.waiting.delete(id);
				waiter.resolve({ refused: 'stream_closed', seq: null, pid: null });
			}
			if (!this.watching) return;
			const delay = STREAM_BACKOFF_MS[Math.min(this.attempt, STREAM_BACKOFF_MS.length - 1)];
			this.attempt += 1;
			this.retry = setTimeout(() => {
				this.retry = null;
				if (this.watching) this.connect();
			}, delay);
		};
	}

	/** One frame from the engine. Exported through `onPush` so tests drive it without a socket. */
	onPush(push: BoothPush): void {
		const now = this.options.clock();
		switch (push.type) {
			case 'snapshot':
				this.applySnapshot(push, now);
				return;
			case 'op':
				if (push.committed.seq <= this.view.seq) return; // already delivered (a reconnect overlap)
				this.history.push(push.committed);
				this.view.seq = push.committed.seq;
				if (push.committed.op.op === 'onair') this.view.onair = push.committed.op.side;
				this.emit(
					push.trace
						? { type: 'op', committed: push.committed, trace: push.trace }
						: { type: 'op', committed: push.committed },
					now
				);
				return;
			case 'control':
				this.latestControls.set(`${push.control.unit}|${push.control.ctl}`, push.control);
				this.emit(
					push.trace
						? { type: 'control', control: push.control, trace: push.trace }
						: { type: 'control', control: push.control },
					now
				);
				return;
			case 'position':
				this.latestPositions.set(push.position.deck, push.position);
				this.emit(push, now);
				return;
			case 'settings':
				this.view.settings = push.settings;
				this.view.role = push.role;
				this.emit(push, now);
				return;
			case 'units':
				this.view.units = push.units;
				this.emit(push, now);
				return;
			case 'decks':
				this.view.decks = push.decks;
				this.emit(push, now);
				return;
			case 'state':
				this.view.state = push.state;
				this.emit(push, now);
				return;
			case 'refusal':
				this.view.last_refusal = { op: 'proposal', reason: push.reason };
				this.emit({ type: 'refusal', reason: push.reason, pid: push.pid }, now);
				return;
			case 'answer': {
				const waiter = push.id === null ? undefined : this.waiting.get(push.id);
				if (waiter === undefined) {
					console.error(`[booth] an answer for no frame this page sent: ${JSON.stringify(push)}`);
					return;
				}
				this.waiting.delete(push.id as number);
				// Same rule as the POST path: 409 is the engine's refusal; anything else is a defect, loudly.
				if (push.refused !== null && push.status !== 409)
					waiter.reject(
						new Error(
							`booth: the engine refused a frame (${push.status ?? 'no status'} ${push.refused}): ${push.message ?? ''}`
						)
					);
				else
					waiter.resolve({ refused: push.refused, seq: push.seq ?? null, pid: push.pid ?? null });
				return;
			}
			default: {
				const exhaustive: never = push;
				throw new Error(`booth: unhandled push ${JSON.stringify(exhaustive)}`);
			}
		}
	}

	private applySnapshot(push: BoothSnapshotPush, now: number | null): void {
		const sameEpoch = push.epoch !== null && push.epoch === this.view.epoch;
		this.view.side = push.side;
		if (!sameEpoch) {
			this.history = [];
			this.latestControls.clear();
			this.latestPositions.clear();
			this.view.seq = 0;
			this.view.epoch = push.epoch;
			this.emit({ type: 'epoch', epoch: push.epoch }, now);
		}
		this.view.state = push.state;
		this.view.onair = push.onair ?? null;
		this.view.settings = push.settings ?? null;
		this.view.role = push.role ?? null;
		this.view.units = push.units ?? emptyUnits();
		this.emit({ type: 'state', state: push.state }, now);
		if (push.settings !== undefined && push.role !== undefined)
			this.emit({ type: 'settings', settings: push.settings, role: push.role }, now);
		this.emit({ type: 'units', units: this.view.units }, now);
		this.view.decks = push.decks ?? [];
		this.emit({ type: 'decks', decks: this.view.decks }, now);
		for (const committed of push.ops) {
			if (committed.seq <= this.view.seq) continue;
			this.history.push(committed);
			this.view.seq = committed.seq;
			this.emit({ type: 'op', committed }, now);
		}
		for (const control of push.controls ?? []) {
			this.latestControls.set(`${control.unit}|${control.ctl}`, control);
			if (control.side !== push.side) this.emit({ type: 'control', control }, now);
		}
		for (const position of push.positions ?? []) {
			this.latestPositions.set(position.deck, position);
			this.emit({ type: 'position', position }, now);
		}
	}

	// ------------------------------------------------------------- intents

	private async post(path: string, body: Body): Promise<IntentResult> {
		const send = this.options.fetch ?? fetch;
		const response = await send(`${this.base}${BOOTH_PATH}${path}`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(body),
			cache: 'no-store'
		});
		const answer = (await response.json()) as {
			seq?: number | null;
			pid?: number | null;
			detail?: { code?: string; message?: string };
		};
		if (response.ok) return { refused: null, seq: answer.seq ?? null, pid: answer.pid ?? null };
		const code = answer.detail?.code ?? `http_${response.status}`;
		if (response.status === 409) return { refused: code, seq: null, pid: null };
		throw new Error(
			`booth: POST ${BOOTH_PATH}${path} answered ${response.status} ${code}: ${answer.detail?.message ?? ''}`
		);
	}

	/** Up the stream socket while it is open (answered on it), else the same handler by POST. */
	private send(kind: 'intent' | 'position', body: Body): Promise<IntentResult> {
		const socket = this.socket;
		if (socket === null || !this.open)
			return this.post(kind === 'intent' ? '/intent' : '/position', body);
		const id = this.nextId++;
		return new Promise((resolve, reject) => {
			this.waiting.set(id, { resolve, reject });
			socket.send(JSON.stringify({ id, [kind]: body }));
		});
	}

	private noteRefusal(result: IntentResult, op: string): void {
		if (result.refused === null) return;
		this.view.last_refusal = { op, reason: result.refused };
		this.emit({ type: 'refusal', reason: result.refused, op }, this.options.clock());
	}

	private stamp(body: Body): Body {
		const now = this.options.clock();
		return now === null ? body : { ...body, t_page_us: Math.round(now) };
	}

	/** A discrete input. The engine decides; its answer (or its refusal reason) is the truth. */
	async propose(op: BoothOp): Promise<IntentResult> {
		const result = await this.send('intent', this.stamp({ kind: 'op', op }));
		this.noteRefusal(result, op.op);
		return result;
	}

	/** A continuous input: newest wins per (unit, ctl), at most one in flight to the engine. */
	sendControl(control: { unit: BoothUnit; ctl: string; value: number }): void {
		this.controls.put(
			`${control.unit}|${control.ctl}`,
			this.stamp({ kind: 'control', unit: control.unit, ctl: control.ctl, value: control.value })
		);
	}

	/** The audio laptop's position sample for a deck (the mirror slice calls this at 20 Hz). */
	sendPosition(deck: DeckNo, posFrames: number, rate: number, atLinkUs?: number): void {
		const at = atLinkUs ?? this.options.clock();
		if (at === null) return; // no Link clock yet: a sample with no time would mislead the partner
		this.positions.put(`pos:${deck}`, {
			deck,
			pos_frames: posFrames,
			at_link_us: Math.round(at),
			rate
		});
	}

	answerGrab(unit: BoothUnit, answer: 'yield' | 'refuse'): Promise<IntentResult> {
		return this.propose({ op: answer, unit });
	}

	/** The Link role moved: the turn lock moves with it on both laptops (the engine commits `onair`). */
	noteOnAir(side: BoothSide): void {
		if (this.view.side !== null && this.view.onair !== side)
			void this.propose({ op: 'onair', side });
	}

	/** B2BBOOTH-121, "Start shared booth": this laptop's engine opens its side and invites the partner's
	 * engine to open the other (`POST /booth/start`); the audio laptop is this one unless `partner`. */
	start(audioLaptop: 'this' | 'partner'): Promise<BoothDoorResult> {
		return this.door('POST', '/start', { audio_laptop: audioLaptop });
	}

	/** B2BBOOTH-121, "Leave booth": ends the booth on both laptops (`DELETE /booth`), back to solo. */
	leave(): Promise<BoothDoorResult> {
		return this.door('DELETE', '', null);
	}

	/** A front-door call: the engine's refusal (409, or 502 naming the partner's reason) is a result, not a throw. */
	private async door(
		method: 'POST' | 'DELETE',
		path: string,
		body: Body | null
	): Promise<BoothDoorResult> {
		const send = this.options.fetch ?? fetch;
		const response = await send(`${this.base}${BOOTH_PATH}${path}`, {
			method,
			headers: { 'Content-Type': 'application/json' },
			...(body === null ? {} : { body: JSON.stringify(body) }),
			cache: 'no-store'
		});
		const answer = (await response.json()) as { detail?: { code?: string; message?: string } };
		if (response.ok) return { refused: null, message: null };
		const refused = answer.detail?.code ?? `http_${response.status}`;
		const message =
			answer.detail?.message ?? `${method} ${BOOTH_PATH}${path} answered ${response.status}`;
		if (response.status === 409 || response.status === 502) return { refused, message };
		throw new Error(
			`booth: ${method} ${BOOTH_PATH}${path} answered ${response.status} ${refused}: ${message}`
		);
	}

	async setSettings(settings: {
		lock_half_on_turn?: boolean;
		audio_laptop?: BoothSide;
		two_outputs?: boolean;
	}): Promise<IntentResult> {
		const side = this.view.side;
		if (side === null) return { refused: 'not_open', seq: null, pid: null };
		return this.propose({ op: 'setting', side, ...settings });
	}
}

let _page: BoothStore | null = null;

/** The page's booth store (created on first use with the given clock). */
export function boothStore(options?: BoothStoreOptions): BoothStore {
	if (_page === null) {
		if (options === undefined)
			throw new Error('booth: the page store needs its Link clock on first use');
		_page = new BoothStore(options);
	}
	return _page;
}
