/**
 * Mixer control-event v2 rows logged by the page (SETREC-05 on the Web Audio engine).
 *
 * The mixer ids are engine-owned (`ENGINE_MIXER_CONTROL_IDS` in apps/sets/control_ids.py): when
 * the Rust engine applies a mixer command it stamps the row itself. Since Fri 13 Nov 2026 the
 * Electron app plays through Web Audio by default, so mixer commands never reach the engine and
 * nothing logged a fader, EQ or crossfader move. The page now logs exactly the commands it applies
 * itself, i.e. the ones `executeInRustEngine` did not take, so each move is still logged once.
 *
 * Scheduled steps (`at_context_sec`) take effect later than dispatch and are not logged here.
 */
import type { CommandSource } from '$lib/rb/deck-stop-log';
import type { PerformanceCommand } from '$lib/rb/performance-ipc-types';
import { replayControlId } from '$lib/rb/set-replay-control-ids';
import type { ControlEventV2Draft, SampleStamp } from './control-event-types';
import { mapControlEventSource } from './stem-control-events';

export type MixerCaptureCommand = Extract<
	PerformanceCommand,
	{
		type:
			| 'trim'
			| 'eq'
			| 'filter'
			| 'fader'
			| 'assign'
			| 'crossfader'
			| 'master_volume'
			| 'master_mute';
	}
>;

const MIXER_TYPES: ReadonlySet<string> = new Set([
	'trim',
	'eq',
	'filter',
	'fader',
	'assign',
	'crossfader',
	'master_volume',
	'master_mute'
]);

/** True for a mixer command the page applies now (not a scheduled plan step). */
export function isMixerCaptureCommand(command: PerformanceCommand): command is MixerCaptureCommand {
	if (!MIXER_TYPES.has(command.type)) return false;
	return (command as { at_context_sec?: number }).at_context_sec === undefined;
}

/** The control id (shared with replay take-over, so ids match ENGINE_MIXER_CONTROL_IDS) and value. */
export function mixerControlOf(command: MixerCaptureCommand): {
	control: string;
	value: number | boolean | string;
	deck: number | null;
} {
	const control = replayControlId(command);
	if (control === null) throw new RangeError(`no control id for ${JSON.stringify(command)}`);
	const deck = 'deck' in command ? command.deck : null;
	switch (command.type) {
		case 'assign':
			return { control, value: command.assign, deck };
		case 'master_mute':
			return { control, value: command.muted, deck };
		case 'trim':
		case 'eq':
		case 'filter':
		case 'fader':
		case 'crossfader':
		case 'master_volume':
			return { control, value: command.value, deck };
		default: {
			const _exhaustive: never = command;
			throw new Error(`Unhandled mixer command: ${JSON.stringify(_exhaustive)}`);
		}
	}
}

export function eventsFromMixerCommand(
	command: MixerCaptureCommand,
	source: CommandSource,
	stamp: SampleStamp,
	sessionId: string,
	wallClock: string
): ControlEventV2Draft[] {
	const { control, value, deck } = mixerControlOf(command);
	const row: ControlEventV2Draft = {
		v: 2,
		session_id: sessionId,
		sample: stamp.sample,
		sample_rate: stamp.sample_rate,
		wall_clock: wallClock,
		control,
		value,
		kind: 'set',
		source: mapControlEventSource(source)
	};
	if (deck !== null) row.deck = deck;
	return [row];
}
