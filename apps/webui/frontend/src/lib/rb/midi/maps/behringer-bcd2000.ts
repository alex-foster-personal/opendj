/**
 * Behringer BCD2000 live device map (issue #10808, SPRINT400-S10).
 *
 * SOURCES (clean room: wires transcribed from the manufacturer chart only;
 * Mixxx GPL map and tools/deck-diagrams/devices/behringer-bcd2000/midi.json
 * are not sources):
 *   [CHART] Behringer "B-CONTROL DEEJAY BCD2000" user manual (EN), chapter 6
 *        "MIDI CONTROL", pages 13-14: Table 6.1 rotary CCs, 6.2 encoder CCs,
 *        6.3 fader CCs, 6.4 button notes, 6.5 LED CCs, 6.7 program change.
 *        http://www.behringer.com/assets/BCD2000_P0234_M_EN.pdf (dead)
 *        https://web.archive.org/web/20140727114021id_/http://www.behringer.com/assets/BCD2000_P0234_M_EN.pdf
 *        sha256 76f4c902fb23c294176ac9c38e650dc4cbc2cafcdface7bc031621415588e66f
 *
 * hardware_confirmed: false (no unit on hand; wires from [CHART] only).
 *
 * Wire convention: the chart gives CC and note numbers but no channel for
 * them; its only channel (Table 6.7, program change) is CH. 1, so every wire
 * here uses channel 1 as an assumption. Buttons are Note On press / Note Off
 * release (section 6.2). Scratch wheels send +1/-1 steps (Table 6.2 footnote),
 * read as two's-complement relative; encoding unverified until hardware.
 *
 * Requirements (mini-PRD, MIDI-16857):
 *   ✔︎ Play, cue, sync slave, loop in/out, bend -/+, jog, pitch fader, volume
 *     faders, 3-band EQ, gain, crossfader and PFL MIX bind [CHART] wires.
 *     [if] a binding's (ch, kind, id) is absent from [CHART] [then ⛔️] fabricated
 *     [if] nameMatch misses "BCD2000" or hits BCD3000 / CMD units [then ⛔️]
 *   ✔︎ FX CONTROL values A-D and buttons A-D are hints: the chart assigns them
 *     to no deck and MidiAction has no beat-FX action (contract change outside
 *     #10808); color_fx needs a deck and an effect the chart does not give.
 *   ✔︎ Search <</>>, EQ cut buttons, back to top, scratch, talkover, on air,
 *     analog input A/B and phones split are hints (no matching action).
 *   → LED feedback: Table 6.5 lights LEDs with CC messages, LedRule sends Note
 *     On only, so leds: [].
 *   ✔︎ The device has no shift layer, no load button and no browse encoder.
 */

import type {
	ControlHint,
	DeviceMap,
	DeviceMapEntry,
	MidiBinding,
	MidiSource
} from '$lib/rb/midi/midi-types';
import type { DeckId } from '$lib/rb/deck-slots';

export const BEHRINGER_BCD2000_HARDWARE_CONFIRMED = false as const;

/** [CHART] gives (kind, id) only; channel 1 is an assumption (see header). */
const CH = 1;

const note = (id: number): MidiSource => ({ ch: CH, kind: 'note', id });
const cc = (id: number): MidiSource => ({ ch: CH, kind: 'cc', id });

interface DeckWires {
	deck: DeckId;
	label: string;
	searchBack: number;
	searchFwd: number;
	bendMinus: number;
	bendPlus: number;
	lowCut: number;
	midCut: number;
	highCut: number;
	backToTop: number;
	loopIn: number;
	loopOut: number;
	sync: number;
	scratch: number;
	cue: number;
	play: number;
	low: number;
	mid: number;
	high: number;
	gain: number;
	jog: number;
	pitch: number;
	volume: number;
}

const DECKS: readonly DeckWires[] = [
	{
		deck: 1,
		label: 'A',
		searchBack: 0, // [CHART] Table 6.4 DECK A SEARCH <<
		searchFwd: 1, // SEARCH >>
		bendMinus: 2, // BEND -
		bendPlus: 3, // BEND +
		lowCut: 12, // LOW CUT
		midCut: 13, // MID CUT
		highCut: 14, // HIGH CUT
		backToTop: 4, // BACK TO TOP
		loopIn: 15, // LOOP IN/END
		loopOut: 5, // LOOP OUT
		sync: 16, // SYNC SLAVE
		scratch: 17, // SCRATCH
		cue: 18, // CUE
		play: 19, // PLAY/PAUSE
		low: 3, // [CHART] Table 6.1 DECK A LOW (EQ)
		mid: 4, // MID (EQ)
		high: 5, // HIGH (EQ)
		gain: 6, // GAIN
		jog: 19, // [CHART] Table 6.2 DECK A PITCH BEND/CUE SEARCH WHEEL
		pitch: 11, // [CHART] Table 6.3 DECK A PITCH Fader
		volume: 0 // VOLUME Fader
	},
	{
		deck: 2,
		label: 'B',
		searchBack: 6, // [CHART] Table 6.4 DECK B SEARCH <<
		searchFwd: 7, // SEARCH >>
		bendMinus: 8, // BEND -
		bendPlus: 9, // BEND +
		lowCut: 20, // LOW CUT
		midCut: 21, // MID CUT
		highCut: 22, // HIGH CUT
		backToTop: 10, // BACK TO TOP
		loopIn: 23, // LOOP IN/END
		loopOut: 11, // LOOP OUT
		sync: 24, // SYNC SLAVE
		scratch: 25, // SCRATCH
		cue: 26, // CUE
		play: 27, // PLAY/PAUSE
		low: 7, // [CHART] Table 6.1 DECK B LOW (EQ)
		mid: 8, // MID (EQ)
		high: 9, // HIGH (EQ)
		gain: 10, // GAIN
		jog: 18, // [CHART] Table 6.2 DECK B PITCH BEND/CUE SEARCH WHEEL
		pitch: 12, // [CHART] Table 6.3 DECK B PITCH Fader
		volume: 2 // VOLUME Fader
	}
];

function _deckBindings(w: DeckWires): MidiBinding[] {
	const { deck } = w;
	return [
		{ source: note(w.play), action: { type: 'deck_play_toggle', deck } },
		{ source: note(w.cue), action: { type: 'deck_cue', deck } },
		{ source: note(w.sync), action: { type: 'deck_sync_toggle', deck } },
		{ source: note(w.loopIn), action: { type: 'deck_loop_in', deck } },
		{ source: note(w.loopOut), action: { type: 'deck_loop_out', deck } },
		{
			source: note(w.bendMinus),
			action: { type: 'deck_tempo_nudge', deck, direction: -1 }
		},
		{
			source: note(w.bendPlus),
			action: { type: 'deck_tempo_nudge', deck, direction: 1 }
		},
		{ source: cc(w.jog), action: { type: 'deck_jog', deck }, relative: true },
		{ source: cc(w.pitch), action: { type: 'deck_pitch', deck, lsbOffset: null } },
		{ source: cc(w.volume), action: { type: 'mixer_channel', deck, target: 'fader' } },
		{ source: cc(w.gain), action: { type: 'mixer_channel', deck, target: 'trim' } },
		{ source: cc(w.high), action: { type: 'mixer_channel', deck, target: 'eq', band: 'high' } },
		{ source: cc(w.mid), action: { type: 'mixer_channel', deck, target: 'eq', band: 'mid' } },
		{ source: cc(w.low), action: { type: 'mixer_channel', deck, target: 'eq', band: 'low' } }
	];
}

function _deckHints(w: DeckWires): ControlHint[] {
	const d = `deck ${w.label}`;
	return [
		{ source: note(w.searchBack), label: `SEARCH << (${d})` },
		{ source: note(w.searchFwd), label: `SEARCH >> (${d})` },
		{ source: note(w.lowCut), label: `LOW CUT (${d})` },
		{ source: note(w.midCut), label: `MID CUT (${d})` },
		{ source: note(w.highCut), label: `HIGH CUT (${d})` },
		{ source: note(w.backToTop), label: `BACK TO TOP (${d})` },
		{ source: note(w.scratch), label: `SCRATCH (${d})` }
	];
}

const _GLOBAL_BINDINGS: MidiBinding[] = [
	{ source: cc(1), action: { type: 'mixer_global', target: 'crossfader' } }, // [CHART] 6.3 CROSS Fader
	{ source: cc(17), action: { type: 'headphone_mix' } } // [CHART] 6.1 OUTPUT PFL MIX
];

const _GLOBAL_HINTS: ControlHint[] = [
	{ source: cc(13), label: 'FX CONTROL Value A' }, // [CHART] Table 6.1
	{ source: cc(14), label: 'FX CONTROL Value B' },
	{ source: cc(15), label: 'FX CONTROL Value C' },
	{ source: cc(16), label: 'FX CONTROL Value D' },
	{ source: note(31), label: 'FX CONTROL Button A' }, // [CHART] Table 6.4
	{ source: note(32), label: 'FX CONTROL Button B' },
	{ source: note(33), label: 'FX CONTROL Button C' },
	{ source: note(34), label: 'FX CONTROL Button D' },
	{ source: note(29), label: 'TALKOVER' },
	{ source: note(30), label: 'ON AIR' },
	{ source: note(35), label: 'ANALOG INPUT A' },
	{ source: note(36), label: 'ANALOG INPUT B' },
	{ source: note(28), label: 'PHONES SPLIT' }
];

export const BEHRINGER_BCD2000_MAP: DeviceMap = {
	vendor: 'Behringer',
	nameMatch: 'BCD\\s*2000\\b',
	bindings: [...DECKS.flatMap(_deckBindings), ..._GLOBAL_BINDINGS],
	leds: [],
	hints: [...DECKS.flatMap(_deckHints), ..._GLOBAL_HINTS]
};

/** Self-registration: maps/entries.ts discovers this export, so no shared list names this map. */
export const DEVICE_MAP_ENTRIES: readonly DeviceMapEntry[] = [
	{ key: 'BEHRINGER_BCD2000_MAP', map: BEHRINGER_BCD2000_MAP, live: true }
];
