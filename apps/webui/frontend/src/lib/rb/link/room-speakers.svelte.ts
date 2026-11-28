/**
 * B2BROOM-01/02: the Speakers switch, live half. Which laptop plays to the room.
 *
 * In a B2B set each laptop plays its own audio, and only the one wired to the PA should
 * feed the room. Speakers off zeroes ONLY this laptop's room path, so the headphone
 * CUE/MIX keeps hearing master:
 *
 * - multichannel (djio master12-cue34): a gain on master 1/2 alone, built by
 *   `wireAudioOutputTopology` and attached by the engine's graph build (`attachRoomSpeakersNode`);
 *   cue 3/4 carries the monitor, master included. An external mixer (extroute) gets the same
 *   gain on its whole output.
 * - stereo, two_outputs: the main output is the room; the headphone sink is separate and its
 *   monitor taps the master bus before this switch.
 * - stereo, split_cable: the left (room) half only; the right ear keeps cue and master.
 * - stereo, practice, or an external mixer (extroute): the one output carries the headphones
 *   too, so Speakers off silences them as well. `room_path` says `whole_output` and the panel
 *   says so, rather than pretending the headphones still hear.
 *
 * The master fader is upstream of every one of these, so master down still silences the
 * headphone master, as it always did.
 *
 * The engine holds the choice (`GET/PUT /api/v1/b2b/speakers`, stored next to state.db), so the
 * panel button, `opendj b2b_room speakers on|off` and the MCP tool drive one value. This page
 * polls it once a second (while the performance page is mounted; paced by a worker's timer, so a
 * hidden tab obeys as fast as a visible one, B2BROOM-05) and publishes what it applied as the ui-mirror's `room_output`; the
 * paired laptop reads that through the B2B door (`room` in now-playing). Until the engine has
 * answered once the page publishes `null`, never a guessed side, and the room path stays MUTED:
 * unknown fails safe, never open to the room by default.
 *
 * A poll GET that left before a PUT and answers after it carries the old value; applying it
 * would bounce the switch back for up to a poll period. Each PUT bumps a generation, and a poll
 * answer is applied only when no PUT started since its GET left and none is still in flight.
 */
import { API_BASE } from '$lib/api/base';
import { mixerState } from '$lib/player/state.svelte';
import { setHeadphoneRoomSpeakersOn } from '../../player/headphones';
import { startBackgroundTicker, type Ticker } from '../background-ticker';
import { roomPathFor, type RoomPath, type RoomTopology } from './room-output';

export const SPEAKERS_PATH = '/api/v1/b2b/speakers';
/** How often the page re-reads the engine's choice, so a CLI or MCP switch lands within this. */
export const SPEAKERS_POLL_MS = 1000;

export interface SpeakersAnswer {
	speakers_on: boolean;
	source: 'stored' | 'unset';
}

/** B2BROOM-05: where the poll's ticks come from ('worker': not slowed in a hidden tab), null while not polling. */
export function roomSpeakersPollHome(): Ticker['home'] | null {
	return _ticker?.home ?? null;
}

export interface RoomOutputMirror {
	speakers_on: boolean;
	room_path: RoomPath;
	poll_home: 'worker' | 'page' | null;
}

/** What the page shows and applies. `known` is false until the engine answered once. */
export const roomSpeakers: {
	on: boolean;
	known: boolean;
	error: string | null;
	topology: RoomTopology;
} = $state({
	on: false,
	known: false,
	error: null,
	topology: 'stereo'
});

let _node: GainNode | null = null;
let _ticker: Ticker | null = null;
let _holders = 0;
let _inFlight = false;
/** Bumped as each PUT starts: a poll answer from an older generation is stale. */
let _putGeneration = 0;
let _putsInFlight = 0;

/** Gain the room node carries: exact 0 and 1, never a ramp. */
export function roomSpeakersGain(on: boolean): number {
	return on ? 1 : 0;
}

function _apply(on: boolean): void {
	roomSpeakers.on = on;
	if (_node !== null) _node.gain.value = roomSpeakersGain(on);
	setHeadphoneRoomSpeakersOn(on);
}

function _parse(body: unknown): SpeakersAnswer {
	const answer = body as Partial<SpeakersAnswer> | null;
	if (answer === null || typeof answer !== 'object' || typeof answer.speakers_on !== 'boolean') {
		throw new TypeError(`speakers: the engine sent no speakers_on: ${JSON.stringify(body)}`);
	}
	return answer as SpeakersAnswer;
}

async function _request(init?: RequestInit): Promise<SpeakersAnswer> {
	const response = await fetch(`${API_BASE}${SPEAKERS_PATH}`, { cache: 'no-store', ...init });
	if (!response.ok)
		throw new Error(
			`${init?.method ?? 'GET'} ${SPEAKERS_PATH}: HTTP ${response.status} ${await response.text()}`
		);
	return _parse(await response.json());
}

function _accept(answer: SpeakersAnswer): void {
	roomSpeakers.known = true;
	roomSpeakers.error = null;
	_apply(answer.speakers_on);
}

async function _poll(): Promise<void> {
	if (_inFlight) return;
	_inFlight = true;
	const generation = _putGeneration;
	try {
		const answer = await _request();
		if (generation === _putGeneration && _putsInFlight === 0) _accept(answer);
	} catch (error) {
		roomSpeakers.error = error instanceof Error ? error.message : String(error);
	} finally {
		_inFlight = false;
	}
}

/** Turn this laptop's room output on or off (the panel button). Applies what the engine stored. */
export async function setRoomSpeakers(on: boolean): Promise<void> {
	if (typeof on !== 'boolean') throw new TypeError('setRoomSpeakers: on must be boolean');
	const generation = ++_putGeneration;
	_putsInFlight += 1;
	try {
		const answer = await _request({
			method: 'PUT',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ speakers_on: on })
		});
		// Two quick presses: only the latest PUT's answer is applied.
		if (generation === _putGeneration) _accept(answer);
	} finally {
		_putsInFlight -= 1;
	}
}

/** Adopt the room node the output topology built (null where the stereo gains carry the switch)
 * and stamp the current choice on it. Called on every graph build; it starts no timer. */
export function attachRoomSpeakersNode(node: GainNode | null, topology: RoomTopology): void {
	_node = node;
	roomSpeakers.topology = topology;
	_apply(roomSpeakers.on);
}

/** Follow the engine's choice while held. The performance page's mirror install and the LINK panel
 * each hold it; the poll stops when the last holder releases. Returns the release. */
export function startRoomSpeakersSync(): () => void {
	_holders += 1;
	if (_ticker === null) {
		void _poll();
		_ticker = startBackgroundTicker(SPEAKERS_POLL_MS, () => void _poll());
	}
	let released = false;
	return () => {
		if (released) return;
		released = true;
		_holders -= 1;
		if (_holders === 0 && _ticker !== null) {
			_ticker.stop();
			_ticker = null;
		}
	};
}

/** The node the switch drives, for tests asserting the graph. */
export function roomSpeakersNode(): GainNode | null {
	return _node;
}

/** `room_output` for the ui-mirror: what this page applied, or null before the engine answered. */
export function roomOutputMirror(): RoomOutputMirror | null {
	if (!roomSpeakers.known) return null;
	return {
		speakers_on: roomSpeakers.on,
		room_path: roomPathFor(roomSpeakers.topology, mixerState.headphones.output_mode),
		// B2BROOM-05: 'page' means this browser has no worker timer, so a hidden tab obeys slowly.
		poll_home: roomSpeakersPollHome()
	};
}
