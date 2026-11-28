/**
 * B2BROOM-01..03, pure half: what Speakers off silences on this output layout, and how the
 * LINK panel words the room verdict. The verdict itself is computed once, by the engine
 * (`apps/b2b_session/room_output.py`, `GET /api/v1/b2b/room`), so the panel and an agent read
 * the same answer.
 */
import type { HeadphoneOutputMode } from '$lib/player/constants';

/** stereo: the plain output; multichannel: djio master 1/2 + cue 3/4; external: extroute USB pairs. */
export type RoomTopology = 'stereo' | 'multichannel' | 'external';
/** room_only: Speakers off leaves the headphones their master; whole_output: it silences them too. */
export type RoomPath = 'room_only' | 'whole_output';
export type RoomVerdict = 'this_laptop' | 'their_laptop' | 'both' | 'none' | 'unknown';

/** `GET /api/v1/b2b/room`, as the panel reads it. */
export interface RoomAnswer {
	room: RoomVerdict;
	warning: { code: 'double_audio' | 'silent_room'; text: string } | null;
	local: {
		speakers_on: boolean;
		source: 'stored' | 'unset';
		applied: { speakers_on: boolean; room_path: RoomPath } | null;
	};
	peer: { speakers_on: boolean | null | 'absent'; reason: string | null; machine?: string | null };
}

const ROOM_TEXT: Readonly<Record<RoomVerdict, string>> = {
	this_laptop: 'this laptop',
	their_laptop: 'their laptop',
	both: 'both',
	none: 'none',
	unknown: 'unknown'
};

/** Shown beside Speakers off when it silences the headphones too. */
export const WHOLE_OUTPUT_NOTE =
	'This output carries your headphones too (practice mode or an external mixer), so Speakers off ' +
	'silences them as well. Use two outputs, a split cable or a 4-channel interface to keep master ' +
	'in your headphones.';

export function roomPathFor(topology: RoomTopology, outputMode: HeadphoneOutputMode): RoomPath {
	if (topology === 'external') return 'whole_output';
	if (topology === 'multichannel') return 'room_only';
	switch (outputMode) {
		case 'practice':
			return 'whole_output';
		case 'two_outputs':
		case 'split_cable':
			return 'room_only';
		default: {
			const _exhaustive: never = outputMode;
			throw new Error(`Unhandled headphone output mode: ${String(_exhaustive)}`);
		}
	}
}

function _side(on: boolean | null | 'absent', reason: string | null): string {
	if (on === 'absent') return 'no partner';
	if (on === null) return `not known (${reason ?? 'no answer'})`;
	return on ? 'speakers on' : 'speakers off';
}

/** The panel's "Room: ..." line and its hover title (each side's state and where it came from). */
export function roomLine(answer: RoomAnswer): { text: string; title: string } {
	const applied = answer.local.applied;
	const local =
		applied === null
			? 'not known (no performance page has applied it yet)'
			: _side(applied.speakers_on, null);
	const peerName = answer.peer.machine ?? 'their laptop';
	return {
		text: `Room: ${ROOM_TEXT[answer.room]}`,
		title:
			`Which laptop plays to the room. This laptop: ${local} ` +
			`(switch ${answer.local.speakers_on ? 'on' : 'off'}, ${answer.local.source}). ` +
			`${peerName}: ${_side(answer.peer.speakers_on, answer.peer.reason)}. ` +
			'Agent twin: opendj b2b_room.'
	};
}
