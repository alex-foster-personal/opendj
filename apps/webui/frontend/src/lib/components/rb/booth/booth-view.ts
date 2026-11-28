/**
 * Shared booth UI view model (slice S6, BOOTH-CONTRACT.md v3, PLAN.md decision 9): PURE. It turns
 * what this laptop's ENGINE pushed (the booth store's view), the engine's refusal reasons and a few
 * local readouts into the text, titles and enabled state the booth components draw. No store, no
 * DOM, no timer: the components in this folder render it and send intents; the engine decides.
 *
 * Layout is deliberately unsettled (the maintainer, Wed 14 Oct 2026: "we need to tidy up the UI for b2b
 * together"), so every concern is one small component and this model knows nothing about where
 * a row is drawn.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-50 booth state, inert with the engine's reason.
 *     [if] the engine answered 403 (flag off) [then] one inert line carries the engine's message, no unit rows
 *     [if] the engine's booth is off or opening, or the stream to the engine is not open [then] every control is inert, named why
 *     [if] the probe has not run (Link not joined) [then] nothing is shown, never a guessed state
 *   ✔︎ ✅ 🎯 B2BBOOTH-51 the audio laptop and this laptop's role, and switching it.
 *     [if] settings name this laptop's side as audio_laptop [then] it reads "this laptop" and the switch offers the partner
 *     [if] the role is control [then] the role reads control, never audio
 *   ✔︎ ✅ 🎯 B2BBOOTH-52 who holds each deck and mixer unit, by DJ name.
 *     [if] the partner holds deck 3 [then] its row names the partner, not you
 *     [if] nobody holds it [then] it reads free
 *   ✔︎ ✅ 🎯 B2BBOOTH-53 grab and release.
 *     [if] this laptop holds a unit [then] RELEASE, never GRAB
 *     [if] it does not [then] GRAB; inert while an intent for that unit is in flight
 *   ✔︎ ✅ 🎯 B2BBOOTH-54 a pending grab.
 *     [if] the partner asks for a unit this laptop holds [then] YIELD and REFUSE
 *     [if] this laptop asked [then] it reads asking the holder, GRAB inert as already asked
 *   ✔︎ ✅ 🎯 B2BBOOTH-55 the turn lock per unit and "lock my half on my turn".
 *     [if] a unit is locked by the partner's turn [then] the row says whose turn locks it
 *     [if] this DJ's lock_half_on_turn is on [then] the toggle reads ON and turns it off
 *   ✔︎ ✅ 🎯 B2BBOOTH-56 refusal reasons are the engine's.
 *     [if] the engine refused a grab with a code [then] the row shows that code, marked engine
 *     [if] this laptop's grab was committed locked or refused [then] the row says so until a later grant clears it
 *   ✔︎ ✅ 🎯 B2BBOOTH-57 per deck transfer state.
 *     [if] the resolution is receiving [then] the engine's "receiving NN%"; ready, owned or local read ready
 *     [if] the deck holds no track [then] no transfer chip
 *   ✔︎ ✅ 🎯 B2BBOOTH-58 this laptop's master (Speakers) and the cue hint.
 *     [if] the role is control [then] the hint says the headphone cue is independent of the master
 *     [if] the role is audio [then] no hint
 *   ✔︎ B2BBOOTH-121 the front door: START SHARED BOOTH and LEAVE BOOTH.
 *     [if] the engine's booth is off and its stream is open [then] START SHARED BOOTH, with the room audio choice (this laptop by default)
 *     [if] the booth is opening, live or degraded [then] LEAVE BOOTH, never START
 *     [if] the stream is not open, or a door call is in flight [then] the button is inert, named why
 *     [if] the engine refused the last Start or Leave [then] its code and message show, marked engine
 *     [if] the probe answered off (flag) or has not run [then] no door at all
 *   ✔︎ ✅ 🎯 B2BBOOTH-59 stale display dimming on the control laptop.
 *     [if] the mirror reads a loaded deck's display stale on the control laptop [then] the deck row dims, titled why
 *     [if] the audio laptop, an empty deck, or no mirror reading [then] no dim
 */

// Type-only imports: the booth modules stay behind the lazy boundary (B2BBOOTH-31).
import type {
	BoothDeckView,
	BoothRole,
	BoothSettings,
	BoothSide,
	BoothState,
	BoothUnit,
	CommittedOp,
	DeckNo,
	UnitView
} from '$lib/rb/link/booth/booth-protocol';

/** Row order: the four decks, the four channel strips, then the crossfader and the master. */
export const BOOTH_UI_UNITS: readonly BoothUnit[] = [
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

/** What the page learned from `GET /api/v1/b2b/booth` when its Link session started. */
export type BoothProbe =
	| { kind: 'unknown' }
	| { kind: 'off'; reason: string }
	| { kind: 'on' }
	| { kind: 'error'; reason: string };

/** The slice of the booth store's view this model reads. */
export interface BoothViewSource {
	state: BoothState;
	side: BoothSide | null;
	role: BoothRole | null;
	settings: BoothSettings | null;
	units: Record<BoothUnit, UnitView>;
	decks: BoothDeckView[];
	stream: 'idle' | 'connecting' | 'open' | 'closed';
}

/** A refusal shown on a unit: `engine` is the engine's code, `local` the mirror's pre-check,
 * `error` a failed request (not a refusal). */
export interface BoothUnitNote {
	reason: string;
	source: 'local' | 'engine' | 'error';
	at_perf_ms: number;
}

/** How this laptop's own last grab of a unit ended in the committed log. */
export type GrabOutcome = 'locked' | 'refused';

/** Which laptop plays the room when this DJ presses Start (B2BBOOTH-121). */
export type BoothAudioChoice = 'this' | 'partner';

export interface BoothViewInput {
	probe: BoothProbe;
	/** The front door's local state: the room choice and the engine's last Start/Leave refusal. */
	door: { audio: BoothAudioChoice; refused: { code: string; message: string } | null };
	booth: BoothViewSource | null;
	names: { self: string | null; partner: string | null };
	outcomes: Partial<Record<BoothUnit, GrabOutcome>>;
	notes: Readonly<Record<string, BoothUnitNote>>;
	/** Per deck, whether the mirror's display is stale; null when no mirror reading exists. */
	stale: Partial<Record<DeckNo, boolean>> | null;
	speakers: { on: boolean; known: boolean };
	/** Keys with an intent in flight: a unit, or `settings`. */
	busy: ReadonlySet<string>;
}

export interface BoothText {
	text: string;
	title: string;
}

export type BoothActionKind = 'grab' | 'release' | 'yield' | 'refuse';

export interface BoothAction {
	kind: BoothActionKind;
	label: string;
	title: string;
	/** Why it cannot be pressed now, or null. */
	disabled: string | null;
}

export interface BoothUnitRowView {
	unit: BoothUnit;
	label: BoothText;
	holder: BoothText & { mine: boolean; free: boolean };
	pending: BoothText | null;
	lock: BoothText | null;
	outcome: BoothText | null;
	note: BoothText | null;
	transfer: BoothText | null;
	/** Why the row is dimmed (a stale display), or null. */
	dim: string | null;
	actions: BoothAction[];
}

export interface BoothDoorAction {
	label: string;
	title: string;
	/** Why it cannot be pressed now, or null. */
	disabled: string | null;
}

/** B2BBOOTH-121: Start / Leave, the room audio choice, and the engine's last door refusal. */
export interface BoothDoorView {
	start: BoothDoorAction | null;
	audio: {
		value: BoothAudioChoice;
		title: string;
		options: { value: BoothAudioChoice; label: string }[];
		disabled: string | null;
	} | null;
	leave: BoothDoorAction | null;
	note: BoothText | null;
}

export interface BoothScreen {
	/** The front door, or null when the booth is unavailable here (flag off, probe not run). */
	door: BoothDoorView | null;
	/** False before the probe ran: nothing is drawn. */
	shown: boolean;
	/** Why every control is inert right now, or null. */
	inert: string | null;
	state: BoothText & { tone: BoothState | 'unknown' };
	role: BoothText | null;
	audio: BoothText | null;
	audioSwitch: { to: BoothSide; label: string; title: string; disabled: string | null } | null;
	lock: {
		on: boolean;
		label: string;
		title: string;
		disabled: string | null;
		partner: BoothText;
	} | null;
	master: (BoothText & { hint: string | null }) | null;
	units: BoothUnitRowView[];
}

// ---------------------------------------------------------------- helpers

function _otherSide(side: BoothSide): BoothSide {
	return side === 'inviter' ? 'joiner' : 'inviter';
}

function _code(reason: string): string {
	return reason.replaceAll('_', ' ');
}

/** A side as a DJ: "the maintainer (you)" or the partner's name; the side itself when no name is known. */
export function boothSideName(
	side: BoothSide,
	mySide: BoothSide,
	names: BoothViewInput['names']
): string {
	if (side === mySide) return names.self === null ? 'you' : `${names.self} (you)`;
	return names.partner ?? `partner (${side})`;
}

function _deckOf(unit: BoothUnit): DeckNo | null {
	return unit.startsWith('deck:') ? (Number(unit.slice(5)) as DeckNo) : null;
}

function _unitLabel(unit: BoothUnit): BoothText {
	if (unit === 'xfader') return { text: 'XF', title: 'The crossfader (one unit for both DJs)' };
	if (unit === 'master')
		return {
			text: 'MASTER',
			title:
				"The booth master level (one unit for both DJs); this laptop's own Speakers output is separate and local"
		};
	const n = unit.slice(unit.indexOf(':') + 1);
	const half =
		Number(n) <= 2 ? "the inviter's half (decks 1 and 2)" : "the joiner's half (decks 3 and 4)";
	if (unit.startsWith('deck:'))
		return {
			text: `DECK ${n}`,
			title: `Booth deck ${n}: transport, tempo, jog and loops; ${half}`
		};
	return {
		text: `CH ${n}`,
		title: `Channel strip ${n}: trim, EQ, filter and fader for deck ${n}; ${half}`
	};
}

const STATE_TEXT: Record<BoothState, BoothText> = {
	off: { text: 'BOOTH OFF', title: "This laptop's engine reports no shared booth (state off)" },
	opening: {
		text: 'BOOTH OPENING',
		title: "This laptop's engine is opening the booth: waiting for the partner's engine"
	},
	live: {
		text: 'BOOTH LIVE',
		title: 'The shared booth is live on both laptops: four decks, either DJ grabs any unit'
	},
	degraded: {
		text: 'BOOTH DEGRADED',
		title: "The booth is live but the partner's engine is not answering well: what shows may lag"
	}
};

/** Why controls are inert while the probe answered on, or null when they are live. */
function _inertReason(booth: BoothViewSource | null): string | null {
	if (booth === null) return "waiting for the stream from this laptop's engine";
	if (booth.stream !== 'open')
		return `the stream to this laptop's engine is ${booth.stream}: what shows may be old, so controls wait for it`;
	if (booth.state === 'off')
		return 'not in a booth: press START SHARED BOOTH (or opendj b2b_booth start) to open it on both laptops';
	if (booth.state === 'opening')
		return "the booth is opening: the partner's engine has not joined yet";
	if (booth.side === null) return "this laptop's engine has not named its side yet";
	return null;
}

// ---------------------------------------------------------------- the committed log

/** How this laptop's latest grab of each unit ended, from the committed log in seq order:
 * `locked` / `refused` (both committed with `by` = the grabber), cleared by any later grant or
 * release of that unit. */
export function grabOutcomes(
	ops: readonly CommittedOp[],
	mySide: BoothSide | null
): Partial<Record<BoothUnit, GrabOutcome>> {
	const out: Partial<Record<BoothUnit, GrabOutcome>> = {};
	if (mySide === null) return out;
	for (const committed of ops) {
		const op = committed.op;
		if (op.op === 'locked' || op.op === 'refuse') {
			if (committed.by === mySide) out[op.unit] = op.op === 'locked' ? 'locked' : 'refused';
		} else if ((op.op === 'grab' && op.phase === 'granted') || op.op === 'release') {
			delete out[op.unit];
		}
	}
	return out;
}

// ---------------------------------------------------------------- rows

function _transfer(deck: BoothDeckView | undefined): BoothText | null {
	if (deck === undefined || deck.track === null) return null;
	const title = deck.track.title;
	const res = deck.resolution;
	if (res === null)
		return { text: '--', title: `${title}: the engine reports no transfer status for this deck` };
	if (res.state === 'ready' || res.state === 'owned' || res.state === 'local') {
		const how =
			res.state === 'owned'
				? 'this laptop owns the same audio'
				: res.state === 'local'
					? "loaded from this laptop's library"
					: 'received from the partner and verified';
		return {
			text: 'ready',
			title: `${title}: ${how} (${res.state}, loads ${res.stable_id ?? 'no stable_id'})`
		};
	}
	if (res.state === 'receiving') {
		return {
			text: res.reason ?? `receiving ${res.percent ?? '--'}%`,
			title: `${title}: ${res.percent ?? '--'}% of the file received from the partner; the deck loads when it is verified`
		};
	}
	const reason = res.reason ?? res.state;
	return { text: reason, title: `${title}: ${reason} (engine state ${res.state})` };
}

function _row(
	unit: BoothUnit,
	input: BoothViewInput,
	booth: BoothViewSource,
	mySide: BoothSide,
	inert: string | null
): BoothUnitRowView {
	const view = booth.units[unit];
	const name = (side: BoothSide): string => boothSideName(side, mySide, input.names);
	const label = _unitLabel(unit);
	const mine = view.holder === mySide;
	const holder =
		view.holder === null
			? {
					text: 'free',
					title: `Nobody holds ${label.text}: either DJ can grab it`,
					mine: false,
					free: true
				}
			: {
					text: name(view.holder),
					title: `${name(view.holder)} holds ${label.text} (a lease the holder's engine renews every 250 ms)`,
					mine,
					free: false
				};

	let pending: BoothText | null = null;
	if (view.pending === mySide) {
		const who = view.holder === null ? 'the holder' : name(view.holder);
		pending = {
			text: `asking ${who}`,
			title: `Your grab of ${label.text} waits for ${who}: granted on a yield or after 1 s of silence, ended if they refuse`
		};
	} else if (view.pending !== null) {
		pending = {
			text: `${name(view.pending)} asks`,
			title: `${name(view.pending)} asks for ${label.text}: YIELD hands it over, REFUSE keeps it; silence for 1 s grants it`
		};
	}

	let lock: BoothText | null = null;
	if (view.locked && view.locked_by === mySide) {
		lock = {
			text: 'locked: your turn',
			title: `You are on air with "lock my half on my turn" on: a grab of ${label.text} by ${name(_otherSide(mySide))} ends locked at once`
		};
	} else if (view.locked && view.locked_by !== null) {
		lock = {
			text: `locked: ${name(view.locked_by)}'s turn`,
			title: `${name(view.locked_by)} is on air with "lock my half on my turn" on: a grab of ${label.text} by you ends locked at once`
		};
	}

	// A unit this DJ holds now (granted later, or handed back by a lock) has no failed grab to show.
	const outcomeKind = mine ? undefined : input.outcomes[unit];
	const outcome =
		outcomeKind === undefined
			? null
			: outcomeKind === 'locked'
				? {
						text: 'your grab: locked',
						title: `The engine committed your grab of ${label.text} as locked (the turn lock covers it)`
					}
				: {
						text: 'your grab: refused',
						title: `The holder refused your grab of ${label.text} within 1 s (committed by the engine)`
					};

	const noteValue = input.notes[unit];
	const note =
		noteValue === undefined
			? null
			: {
					text: `${noteValue.source === 'engine' ? 'engine' : noteValue.source === 'local' ? 'pre-check' : 'error'}: ${_code(noteValue.reason)}`,
					title:
						noteValue.source === 'engine'
							? `The engine refused the last intent for ${label.text}: ${noteValue.reason}`
							: noteValue.source === 'local'
								? `This page refused before sending (the engine's pushed lease view): ${noteValue.reason}`
								: `The request for ${label.text} failed: ${noteValue.reason}`
				};

	const deckNo = _deckOf(unit);
	const deckView = deckNo === null ? undefined : booth.decks.find((d) => d.deck === deckNo);
	const transfer = deckNo === null ? null : _transfer(deckView);
	const dim =
		deckNo !== null &&
		booth.role === 'control' &&
		deckView !== undefined &&
		deckView.track !== null &&
		input.stale !== null &&
		input.stale[deckNo] === true
			? `The shown playhead of deck ${deckNo} is stale: no recent position from the audio laptop`
			: null;

	const busy = input.busy.has(unit) ? "waiting for the engine's answer" : null;
	const blocked = inert ?? busy;
	const actions: BoothAction[] = [];
	if (mine) {
		actions.push({
			kind: 'release',
			label: 'RELEASE',
			title: `Let go of ${label.text}: it reads free. Engine: POST /api/v1/b2b/booth/intent {op: release}; CLI opendj b2b_booth release ${unit}`,
			disabled: blocked
		});
		if (view.pending !== null && view.pending !== mySide) {
			actions.push({
				kind: 'yield',
				label: 'YIELD',
				title: `Hand ${label.text} to ${name(view.pending)} now. CLI opendj b2b_booth yield ${unit}`,
				disabled: blocked
			});
			actions.push({
				kind: 'refuse',
				label: 'REFUSE',
				title: `Keep ${label.text} (within 1 s of the ask). CLI opendj b2b_booth refuse ${unit}`,
				disabled: blocked
			});
		}
	} else {
		const asked = view.pending === mySide ? "already_asked: waiting for the holder's answer" : null;
		actions.push({
			kind: 'grab',
			label: 'GRAB',
			title: `Take ${label.text}: at once when free, else an ask the holder answers (1 s). Engine: POST /api/v1/b2b/booth/intent {op: grab, phase: ask}; CLI opendj b2b_booth grab ${unit}`,
			disabled: blocked ?? asked
		});
	}
	return { unit, label, holder, pending, lock, outcome, note, transfer, dim, actions };
}

// ---------------------------------------------------------------- the front door

const START_TITLE =
	'Open the shared booth on BOTH laptops (one booth, four decks): the partner joins automatically and both screens show the four decks. ' +
	'Engine: POST /api/v1/b2b/booth/start {audio_laptop}; CLI opendj b2b_booth start [this|partner]';
const LEAVE_TITLE =
	'End the shared booth on both laptops and go back to solo. Engine: DELETE /api/v1/b2b/booth; CLI opendj b2b_booth close';

function _door(input: BoothViewInput, booth: BoothViewSource): BoothDoorView {
	const busy = input.busy.has('door') ? "waiting for the engine's answer" : null;
	const streamWait =
		booth.stream === 'open' ? null : `the stream to this laptop's engine is ${booth.stream}`;
	const refused = input.door.refused;
	const note =
		refused === null
			? null
			: {
					text: `engine: ${_code(refused.code)}`,
					title: `The engine refused the last Start or Leave: ${refused.message}`
				};
	if (booth.state !== 'off') {
		return {
			start: null,
			audio: null,
			leave: { label: 'LEAVE BOOTH', title: LEAVE_TITLE, disabled: busy },
			note
		};
	}
	const disabled = streamWait ?? busy;
	const partner = input.names.partner ?? 'partner';
	return {
		start: { label: 'START SHARED BOOTH', title: START_TITLE, disabled },
		audio: {
			value: input.door.audio,
			title:
				'Which laptop plays the room (its master up, wired to the PA); the other is a full control surface with its master off and its own headphone cue. Changeable once live (AUDIO switch).',
			options: [
				{ value: 'this', label: 'Room audio: this laptop' },
				{ value: 'partner', label: `Room audio: ${partner}'s laptop` }
			],
			disabled
		},
		leave: null,
		note
	};
}

// ---------------------------------------------------------------- the screen

export function boothScreen(input: BoothViewInput): BoothScreen {
	const empty = {
		door: null,
		role: null,
		audio: null,
		audioSwitch: null,
		lock: null,
		master: null,
		units: []
	};
	const probe = input.probe;
	if (probe.kind === 'unknown') {
		return {
			shown: false,
			inert: 'the booth probe has not run (Link is not joined)',
			state: { text: 'BOOTH --', title: 'Not known until Link is joined', tone: 'unknown' },
			...empty
		};
	}
	if (probe.kind === 'off')
		return {
			shown: true,
			inert: probe.reason,
			state: { text: 'BOOTH OFF', title: probe.reason, tone: 'off' },
			...empty
		};
	if (probe.kind === 'error')
		return {
			shown: true,
			inert: probe.reason,
			state: { text: 'BOOTH --', title: probe.reason, tone: 'unknown' },
			...empty
		};

	const booth = input.booth;
	const inert = _inertReason(booth);
	if (booth === null)
		return {
			shown: true,
			inert,
			state: { text: 'BOOTH --', title: inert ?? '', tone: 'unknown' },
			...empty
		};
	const state = { ...STATE_TEXT[booth.state], tone: booth.state };
	const mySide = booth.side;
	const door = _door(input, booth);
	if (mySide === null || booth.state === 'off')
		return { shown: true, inert, state, ...empty, door };

	const name = (side: BoothSide): string => boothSideName(side, mySide, input.names);
	const role =
		booth.role === null
			? { text: 'this laptop: --', title: "The engine has not named this laptop's role yet" }
			: booth.role === 'audio'
				? {
						text: 'this laptop: audio',
						title: 'This laptop is the AUDIO laptop: its master feeds the room'
					}
				: {
						text: 'this laptop: control',
						title:
							'This laptop is a CONTROL laptop: its master is off by default; its headphone cue renders all four decks locally'
					};

	const settings = booth.settings;
	let audio: BoothText | null = null;
	let audioSwitch: BoothScreen['audioSwitch'] = null;
	let lock: BoothScreen['lock'] = null;
	const settingsBlocked =
		inert ?? (input.busy.has('settings') ? "waiting for the engine's answer" : null);
	if (settings !== null) {
		const audioSide = settings.audio_laptop;
		audio =
			audioSide === mySide
				? {
						text: 'AUDIO: this laptop',
						title: `The audio laptop (wired to the PA, master up) is this one (${name(audioSide)})`
					}
				: {
						text: `AUDIO: ${name(audioSide)}`,
						title: `The audio laptop (wired to the PA, master up) is ${name(audioSide)}'s`
					};
		const to = _otherSide(audioSide);
		audioSwitch = {
			to,
			label: to === mySide ? 'AUDIO HERE' : `AUDIO TO ${name(to).toUpperCase()}`,
			title: `Make ${to === mySide ? 'this laptop' : `${name(to)}'s laptop`} the audio laptop: its master comes up, the other's goes off (cue unaffected). Engine: PUT /api/v1/b2b/booth/settings {audio_laptop: ${to}}; CLI opendj b2b_booth audio-laptop ${to}`,
			disabled: settingsBlocked
		};
		const on = settings.lock_half_on_turn[mySide];
		const partnerOn = settings.lock_half_on_turn[_otherSide(mySide)];
		lock = {
			on,
			label: `LOCK MY HALF ON MY TURN: ${on ? 'ON' : 'OFF'}`,
			title: `While you are on air, a grab by ${name(_otherSide(mySide))} of your half (decks ${mySide === 'inviter' ? '1 and 2' : '3 and 4'} and their channels), the crossfader or the master ends locked. Turns it ${on ? 'off' : 'on'}. Engine: PUT /api/v1/b2b/booth/settings {lock_half_on_turn: ${!on}}; CLI opendj b2b_booth lock-half ${on ? 'off' : 'on'}`,
			disabled: settingsBlocked,
			partner: {
				text: `${name(_otherSide(mySide))}: ${partnerOn ? 'on' : 'off'}`,
				title: `${name(_otherSide(mySide))}'s own "lock my half on my turn" setting (only they can change it)`
			}
		};
	}

	const master = !input.speakers.known
		? {
				text: 'SPEAKERS: --',
				title: "This laptop's master out (the Speakers switch) is not known yet",
				hint: booth.role === 'control' ? CUE_HINT : null
			}
		: {
				text: `SPEAKERS: ${input.speakers.on ? 'on' : 'off'}`,
				title:
					"This laptop's own master out to the room (the Speakers switch at the top of this panel): local, never sent to the partner; the MASTER row below is the shared booth master level",
				hint: booth.role === 'control' ? CUE_HINT : null
			};

	return {
		shown: true,
		inert,
		door,
		state,
		role,
		audio,
		audioSwitch,
		lock,
		master,
		units: BOOTH_UI_UNITS.map((unit) => _row(unit, input, booth, mySide, inert))
	};
}

export const CUE_HINT =
	'Your headphone cue is independent of the master: it plays every deck at full fidelity with the master off.';
