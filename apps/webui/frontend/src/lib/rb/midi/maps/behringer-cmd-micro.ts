/**
 * Behringer CMD Micro device map (issue #10812, SPRINT400-S11; practice replica #10897).
 *
 * SOURCES (clean room: wires transcribed from the manufacturer chart only;
 * Mixxx GPL map used read-only afterward for cross-check, not as a source):
 *   [CHART] Behringer "CMD MICRO MIDI MAP", one page (raster drawing of the
 *        top panel with each control's wire printed on it).
 *        http://www.behringer.com/assets/CMD_MICRO_MAP.pdf (dead)
 *        https://web.archive.org/web/20140513150129id_/http://www.behringer.com:80/assets/CMD_MICRO_MAP.pdf
 *        sha256 f41defddf41ab6a39b6a6f7db95f11c040a5f02139b2007fd1ce9d78fb140fe6
 *   [QSG] Behringer "DJ CONTROLLER CMD MICRO Quick Start Guide", Step 2:
 *        Controls (pp 10-11) names each control (1, 2, SYNC, play, CUE,
 *        LOAD A/B, CUE A/B, LEFT/RIGHT, BROWSE, MAIN LEVEL, CUE LEVEL).
 *        https://web.archive.org/web/20150909202948id_/http://www.behringer.com/assets/CMD-MICRO_QSG_WW.pdf
 *        sha256 c483b1d3f22c6e70d8fcc284a1886e82d681620fe245eb803ac9fa49914d0475
 *
 * hardware_confirmed: false (no unit on hand; wires from [CHART] only).
 *
 * Wire convention: [CHART] "by default, the Micro sends messages out on MIDI
 * channel 1"; both decks share ch 1 and differ by note/CC id. Scientific
 * pitch: MIDI = 12 * (octave + 1) + pitch class, so C#-1 = 1, E0 = 16.
 * Channel faders: the Micro has one short volume fader per deck between the
 * deck buttons and the centre strip ([CHART] CC018 / CC034); those are the
 * channel faders. There are no EQ, gain or FX knobs on this unit.
 *
 * Requirements (mini-PRD):
 *   ✔︎ Play, cue, sync, 2 hot cues, load, PFL (CUE A/B), volume fader, pitch
 *     fader, jog per deck; browse, main level, cue level, crossfader global.
 *     [if] PLAY deck A is not note ch1 23 (B0) [then ⛔️] wire drift from [CHART]
 *     [if] a binding (ch, kind, id) is absent from [CHART] [then ⛔️] fabricated
 *   ✔︎ Pitch fader = 7-bit CC (lsbOffset null); PITCH BEND -/+ buttons hinted
 *     (MidiAction has no momentary pitch-bend action).
 *   ✔︎ Jog TURN and BROWSE: relativeCentered (encoding unverified until hardware);
 *     jog TOUCH and LEFT/RIGHT hinted.
 *   ✔︎ LED feedback: only the red [CHART] controls answer (play, cue, CUE A/B);
 *     play and CUE A/B driven, velocityOn 0x01 solid, velocityOff 0x00.
 *     CUE has no matching LedTrigger, left dark.
 *   ✔︎ No shift layer on this unit.
 */

import type {
	ControlHint,
	DeviceMap,
	DeviceMapEntry,
	LedRule,
	MidiBinding
} from '$lib/rb/midi/midi-types';
import type { DeckId } from '$lib/rb/deck-slots';

export const BEHRINGER_CMD_MICRO_HARDWARE_CONFIRMED = false as const;

const CH = 1;

/** Deck A wire ids ([CHART] left half). */
const _DECK_A = {
	pitchFader: 16, // CC016
	jogCc: 17, // CC017 TURN
	jogTouch: 1, // C#-1 TOUCH
	hotCues: [18, 19], // F#0 "1", G0 "2"
	load: 20, // G#0 LOAD A
	sync: 22, // A#0
	play: 23, // B0
	cue: 24, // C1
	pfl: 25, // C#1 CUE A
	fader: 18, // CC018
	pitchBend: [16, 17] // E0 "-", F0 "+"
} as const;

/** Deck B wire ids ([CHART] right half). */
const _DECK_B = {
	pitchFader: 32, // CC032
	jogCc: 33, // CC033 TURN
	jogTouch: 2, // D-1 TOUCH
	hotCues: [34, 36], // A#1 "1", C2 "2"
	load: 37, // C#2 LOAD B
	sync: 38, // D2
	play: 39, // D#2
	cue: 40, // E2
	pfl: 41, // F2 CUE B
	fader: 34, // CC034
	pitchBend: [32, 33] // G#1 "-", A1 "+"
} as const;

type Side = typeof _DECK_A | typeof _DECK_B;

const _DECK_LETTER: Record<DeckId, string> = { 1: 'A', 2: 'B', 3: 'C', 4: 'D' };

// --------------------------------------------------------------- bindings

function _deckBindings(deck: DeckId, side: Side): MidiBinding[] {
	const slots = ['A', 'B'] as const;
	return [
		{ source: { ch: CH, kind: 'note', id: side.cue }, action: { type: 'deck_cue', deck } },
		{
			source: { ch: CH, kind: 'note', id: side.play },
			action: { type: 'deck_play_toggle', deck }
		},
		{
			source: { ch: CH, kind: 'note', id: side.sync },
			action: { type: 'deck_sync_toggle', deck }
		},
		...side.hotCues.map((id, i): MidiBinding => ({
			source: { ch: CH, kind: 'note', id },
			action: { type: 'deck_hot_cue', deck, slot: slots[i] }
		})),
		{ source: { ch: CH, kind: 'note', id: side.load }, action: { type: 'browse_load', deck } },
		{ source: { ch: CH, kind: 'note', id: side.pfl }, action: { type: 'channel_cue', deck } },
		{
			source: { ch: CH, kind: 'cc', id: side.fader },
			action: { type: 'mixer_channel', deck, target: 'fader' }
		},
		{
			source: { ch: CH, kind: 'cc', id: side.pitchFader },
			action: { type: 'deck_pitch', deck, lsbOffset: null }
		},
		{
			source: { ch: CH, kind: 'cc', id: side.jogCc },
			action: { type: 'deck_jog', deck },
			relative: true,
			relativeCentered: true
		}
	];
}

const _GLOBAL_BINDINGS: MidiBinding[] = [
	// CC048 MAIN LEVEL
	{ source: { ch: CH, kind: 'cc', id: 48 }, action: { type: 'mixer_global', target: 'master' } },
	// CC049 CUE LEVEL
	{ source: { ch: CH, kind: 'cc', id: 49 }, action: { type: 'headphone_level' } },
	// CC050 BROWSE
	{
		source: { ch: CH, kind: 'cc', id: 50 },
		action: { type: 'browse_encoder' },
		relative: true,
		relativeCentered: true,
		relativeUnit: true
	},
	// CC064 crossfader
	{
		source: { ch: CH, kind: 'cc', id: 64 },
		action: { type: 'mixer_global', target: 'crossfader' }
	}
];

// -------------------------------------------------------- documented hints

function _deckHints(deck: DeckId, side: Side): ControlHint[] {
	const d = `deck ${_DECK_LETTER[deck]}`;
	return [
		...side.pitchBend.map((id, i): ControlHint => ({
			source: { ch: CH, kind: 'note', id },
			label: `PITCH BEND ${i === 0 ? '-' : '+'} button (${d}); MidiAction has no momentary bend`
		})),
		{ source: { ch: CH, kind: 'note', id: side.jogTouch }, label: `Jog TOUCH (${d})` }
	];
}

const _GLOBAL_HINTS: ControlHint[] = [
	{ source: { ch: CH, kind: 'note', id: 48 }, label: 'LEFT button beside BROWSE (C3)' },
	{ source: { ch: CH, kind: 'note', id: 49 }, label: 'RIGHT button beside BROWSE (C#3)' }
];

// ------------------------------------------------------------ led feedback

function _deckLeds(deck: DeckId, side: Side): LedRule[] {
	const led = (note: number) => ({ ch: CH, note, velocityOn: 0x01, velocityOff: 0x00 });
	return [
		{ trigger: { kind: 'deck_playing', deck }, out: led(side.play) },
		{ trigger: { kind: 'channel_cue_enabled', deck }, out: led(side.pfl) }
	];
}

// -------------------------------------------------------------- device map

export const BEHRINGER_CMD_MICRO_MAP: DeviceMap = {
	vendor: 'Behringer',
	nameMatch: '\\bCMD\\s*Micro\\b',
	bindings: [..._deckBindings(1, _DECK_A), ..._deckBindings(2, _DECK_B), ..._GLOBAL_BINDINGS],
	leds: [..._deckLeds(1, _DECK_A), ..._deckLeds(2, _DECK_B)],
	hints: [..._deckHints(1, _DECK_A), ..._deckHints(2, _DECK_B), ..._GLOBAL_HINTS]
};

/** Self-registration: maps/entries.ts discovers this export. */
export const DEVICE_MAP_ENTRIES: readonly DeviceMapEntry[] = [
	{ key: 'BEHRINGER_CMD_MICRO_MAP', map: BEHRINGER_CMD_MICRO_MAP, live: true }
];
