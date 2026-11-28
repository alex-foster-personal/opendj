/**
 * Denon DJ MC6000MK2 device map (issue #10825).
 *
 * SOURCE OF TRUTH: Denon DJ MC6000MK2 Owner's Manual, "MIDI command input/output",
 * "MIDI command list" (Send command rows 1-142, manual pp. 17-18; Reception commands p. 19).
 *   https://cdn.inmusicbrands.com/denondj/MC6000Mk2/MC6000MK2_ENGLISH.pdf
 * Manual MIDI channel n = 0..3 maps to repo `ch` = n + 1.
 *
 * Clean room: Mixxx (GPL) was read only to cross-check channels, never as a wire source.
 * tools/deck-diagrams/devices/denon-mc6000mk2/midi.json is not a source.
 *
 * HARDWARE: not connected to this code (unconfirmed). Provenance lives in this header,
 * as in denon-dn-sc2000.ts.
 *
 * Channel layout: the chart prints n = 0..3 but no deck-to-channel table. Deck-section
 * rows go out on the selected deck's channel: left side deck 1 = ch 1, deck 3 = ch 2;
 * right side deck 2 = ch 3, deck 4 = ch 4 (DECK CHG 1/3/2/4 notes 0x03/0x09/0x08/0x0A).
 * That assignment is the cross-check reading, unconfirmed on hardware. Mixer, FX, browse
 * and mic rows carry the strip in the wire number and go out on ch 1.
 *
 * Unverified on hardware: TRACK SELECT KNOB prints "Increment 0x00 / Decrement 0x7F";
 * under the repo's two's-complement decode 0x00 is a dropped tick (DN-SC2000 precedent).
 * EQ and pitch slider orientation are not stated in the chart, so `invert` is unset.
 *
 * ACCEPTANCE DEVIATIONS (issue #10825):
 *   FX1/FX2 units (EFX knobs and switches, BEATS, TAP, CH ASSIGN) and FILTER/VIDEO: no
 *   beat FX action in MidiAction, and color_fx is a per-deck pad switch while these units
 *   serve a side or a deck selection, so chart numbers stay as hints.
 *   KEY LOCK, VINYL, CENSOR, SAMPLE mode, sampler pads, SHIFT, jog touch: hints.
 *   LEDs omitted: reception is CC-addressed (ON 0x4A / OFF 0x4B); LedRule emits Note On.
 *
 * Requirements (mini-PRD, MIDI-<PR>):
 *   ✔︎ Transport play/cue/sync, hot cues 1-4, loops, bend, jog, pitch per deck layer.
 *     [if] note 0x43 on ch 2 arrives [then] deck 3 play toggles ⛔️ if missing
 *   ✔︎ Mixer CH1-4 level/EQ/fader/CUE, crossfader, master, phones, browse and load on ch 1.
 *     [if] cc 0x05 on ch 1 arrives [then] channel 1 fader moves ⛔️ if missing
 *   ✔︎ Jog cc 0x51 (VINYL on) and 0x52 (VINYL off), relative centred on 0x40.
 *     [if] jog decodes as two's complement [then ⛔️] reverse ticks read as large forward
 */

import type {
	ControlHint,
	DeviceMap,
	DeviceMapEntry,
	MidiBinding,
	MidiSource
} from '$lib/rb/midi/midi-types';
import type { DeckId } from '$lib/rb/deck-slots';
import type { HotCueSlot } from '$lib/rb/hot-cue-types';

/** Mixer, FX, browse and mic rows (manual n = 0). */
const GLOBAL_CH = 1;

const DECKS: readonly DeckId[] = [1, 2, 3, 4];

/** Deck layer -> MIDI channel (left 1/3 on ch 1/2, right 2/4 on ch 3/4). */
export const DENON_MC6000MK2_DECK_CHANNEL: Readonly<Record<DeckId, number>> = {
	1: 1,
	3: 2,
	2: 3,
	4: 4
};

/** Send command notes on every deck layer (manual p. 17). */
const DECK_NOTE = {
	play: 0x43, // #56 PLAY
	cue: 0x42, // #55 CUE
	sync: 0x6b, // #91 SYNC
	loopIn: 0x37, // #51 LOOP IN
	loopOut: 0x39, // #52 LOOP OUT
	autoLoop: 0x1d, // #30 AUTO LOOP
	loopCutMinus: 0x69, // #89 LOOP CUT -
	loopCutPlus: 0x6a, // #90 LOOP CUT +
	bendPlus: 0x0c, // #11 BEND +
	bendMinus: 0x0d // #12 BEND -
} as const;

/** #16-18, #25 HOT CUE1-4 (HOT CUE4 is 0x20; 0x1A is SAMP. SELECT). */
const HOT_CUE_NOTES = [0x17, 0x18, 0x19, 0x20] as const;
const HOT_CUE_SLOTS: readonly HotCueSlot[] = ['A', 'B', 'C', 'D'];

/** #3, #8-10 DECK CHG. 1-4. */
const DECK_CHANGE_NOTE: Readonly<Record<DeckId, number>> = { 1: 0x03, 2: 0x08, 3: 0x09, 4: 0x0a };

/** #79-80 LOAD A (left) / LOAD B (right); #77-78 SHIFT (DECK LEFT/RIGHT). */
const LOAD_NOTE: Readonly<Record<DeckId, number>> = { 1: 0x62, 3: 0x62, 2: 0x63, 4: 0x63 };
const SHIFT_NOTE: Readonly<Record<DeckId, number>> = { 1: 0x60, 3: 0x60, 2: 0x61, 4: 0x61 };

const JOG_VINYL_CC = 0x51; // #92 JOG WHEEL FWD/REV (VINYL MODE = ON)
const JOG_BEND_CC = 0x52; // #93 JOG WHEEL FWD/REV (VINYL MODE = OFF)

const DECK_HINT_NOTES: readonly { id: number; label: string }[] = [
	{ id: 0x04, label: 'VINYL MODE' }, // #4
	{ id: 0x06, label: 'KEY LOCK' }, // #6
	{ id: 0x1a, label: 'SAMP. SELECT' }, // #19
	{ id: 0x21, label: 'SAMP.1' }, // #26
	{ id: 0x22, label: 'SAMP.2' }, // #27
	{ id: 0x23, label: 'SAMP.3' }, // #28
	{ id: 0x24, label: 'SAMP.4' }, // #29
	{ id: 0x50, label: 'CENSOR' }, // #63
	{ id: 0x51, label: 'Jogwheel touch (VINYL MODE = ON)' }, // #64
	{ id: 0x56, label: 'Jogwheel touch (VINYL MODE = OFF)' } // #68
];

/** Mixer strip CHn -> deck n: [CUE MIXER note, INPUT LEVEL, EQ HIGH, EQ MID, EQ LOW, FADER] (pp. 17-18). */
const MIXER_STRIP: Readonly<
	Record<DeckId, readonly [number, number, number, number, number, number]>
> = {
	1: [0x01, 0x01, 0x02, 0x03, 0x04, 0x05],
	2: [0x02, 0x07, 0x08, 0x09, 0x0a, 0x0b],
	3: [0x05, 0x0c, 0x0d, 0x0e, 0x0f, 0x10],
	4: [0x07, 0x11, 0x12, 0x13, 0x14, 0x15]
};

const GLOBAL_HINT_NOTES: readonly { id: number; label: string }[] = [
	{ id: 0x12, label: 'EFX2 SW (FX1)' },
	{ id: 0x13, label: 'EFX3 SW (FX1)' },
	{ id: 0x15, label: 'EFX1 SW (FX1)' },
	{ id: 0x52, label: 'EFX2 SW (FX2)' },
	{ id: 0x53, label: 'EFX3 SW (FX2)' },
	{ id: 0x55, label: 'EFX1 SW (FX2)' },
	{ id: 0x40, label: 'BEATS (FX1)' },
	{ id: 0x41, label: 'BEATS (FX2)' },
	{ id: 0x46, label: 'TAP (FX1)' },
	{ id: 0x47, label: 'TAP (FX2)' },
	{ id: 0x58, label: 'DECK ASSIGN 1 (FX1)' },
	{ id: 0x59, label: 'DECK ASSIGN 2 (FX1)' },
	{ id: 0x5a, label: 'DECK ASSIGN 3 (FX1)' },
	{ id: 0x5b, label: 'DECK ASSIGN 4 (FX1)' },
	{ id: 0x5c, label: 'DECK ASSIGN 1 (FX2)' },
	{ id: 0x5d, label: 'DECK ASSIGN 2 (FX2)' },
	{ id: 0x5e, label: 'DECK ASSIGN 3 (FX2)' },
	{ id: 0x5f, label: 'DECK ASSIGN 4 (FX2)' },
	{ id: 0x16, label: 'FILTER ON (L)' },
	{ id: 0x1e, label: 'FILTER ON (R)' },
	{ id: 0x1c, label: 'VIDEO ON (L)' },
	{ id: 0x1f, label: 'VIDEO ON (R)' },
	{ id: 0x1b, label: 'X-F LINK' },
	{ id: 0x28, label: 'TRACK SELECT KNOB SW' },
	{ id: 0x29, label: 'FWD' },
	{ id: 0x30, label: 'BCK' },
	{ id: 0x64, label: 'PANEL' },
	{ id: 0x65, label: 'LIST' },
	{ id: 0x4c, label: 'VIEW' },
	{ id: 0x4d, label: 'AREA' },
	{ id: 0x26, label: 'MIC ON 1' },
	{ id: 0x27, label: 'MIC ON 2' },
	{ id: 0x2a, label: 'DUCKING' },
	{ id: 0x44, label: 'ECHO ON 1' },
	{ id: 0x45, label: 'ECHO ON 2' },
	{ id: 0x2e, label: 'INPUT SOURCE SELECT LN1 (CH1)' },
	{ id: 0x2f, label: 'INPUT SOURCE SELECT PC (CH1)' },
	{ id: 0x4e, label: 'INPUT SOURCE SELECT LN2 (CH2)' },
	{ id: 0x4f, label: 'INPUT SOURCE SELECT PC (CH2)' },
	{ id: 0x6c, label: 'INPUT SOURCE SELECT LN1/2/3 (CH3)' },
	{ id: 0x6d, label: 'INPUT SOURCE SELECT PC (CH3)' },
	{ id: 0x6e, label: 'INPUT SOURCE SELECT LN1/2/4 (CH4)' },
	{ id: 0x6f, label: 'INPUT SOURCE SELECT PC (CH4)' },
	{ id: 0x31, label: 'X FADER ASSIGN (CH1) L' },
	{ id: 0x32, label: 'X FADER ASSIGN (CH1) THRU' },
	{ id: 0x33, label: 'X FADER ASSIGN (CH1) R' },
	{ id: 0x34, label: 'X FADER ASSIGN (CH2) L' },
	{ id: 0x35, label: 'X FADER ASSIGN (CH2) THRU' },
	{ id: 0x36, label: 'X FADER ASSIGN (CH2) R' },
	{ id: 0x3a, label: 'X FADER ASSIGN (CH3) L' },
	{ id: 0x3b, label: 'X FADER ASSIGN (CH3) THRU' },
	{ id: 0x3c, label: 'X FADER ASSIGN (CH3) R' },
	{ id: 0x3d, label: 'X FADER ASSIGN (CH4) L' },
	{ id: 0x3e, label: 'X FADER ASSIGN (CH4) THRU' },
	{ id: 0x3f, label: 'X FADER ASSIGN (CH4) R' }
];

const GLOBAL_HINT_CCS: readonly { id: number; label: string }[] = [
	{ id: 0x55, label: 'EFX1 KNOB (FX1)' },
	{ id: 0x56, label: 'EFX2 KNOB (FX1)' },
	{ id: 0x57, label: 'EFX3 KNOB (FX1)' },
	{ id: 0x58, label: 'BEATS KNOB (FX1)' },
	{ id: 0x59, label: 'EFX1 KNOB (FX2)' },
	{ id: 0x5a, label: 'EFX2 KNOB (FX2)' },
	{ id: 0x5b, label: 'EFX3 KNOB (FX2)' },
	{ id: 0x5c, label: 'BEATS KNOB (FX2)' },
	{ id: 0x5d, label: 'VIDEO(L) KNOB' },
	{ id: 0x5e, label: 'VIDEO(R) KNOB' },
	{ id: 0x65, label: 'FILTER(L) KNOB' },
	{ id: 0x66, label: 'FILTER(R) KNOB' },
	{ id: 0x21, label: 'MIC1 EQ HIGH VR' },
	{ id: 0x22, label: 'MIC1 EQ LOW VR' },
	{ id: 0x23, label: 'MIC1 EQ MID VR' },
	{ id: 0x31, label: 'MIC2 EQ HIGH VR' },
	{ id: 0x32, label: 'MIC2 EQ LOW VR' },
	{ id: 0x33, label: 'MIC2 EQ MID VR' },
	{ id: 0x1c, label: 'ECHO VR' },
	{ id: 0x17, label: 'CROSS FADER (VIDEO)' },
	{ id: 0x1b, label: 'BOOTH LEVEL VR' },
	{ id: 0x45, label: 'X FADER CONTOUR' }
];

function _deckSource(deck: DeckId, kind: 'note' | 'cc', id: number): MidiSource {
	return { ch: DENON_MC6000MK2_DECK_CHANNEL[deck], kind, id };
}

function _globalNote(id: number): MidiSource {
	return { ch: GLOBAL_CH, kind: 'note', id };
}

function _globalCc(id: number): MidiSource {
	return { ch: GLOBAL_CH, kind: 'cc', id };
}

function _deckBindings(deck: DeckId): MidiBinding[] {
	const note = (id: number): MidiSource => _deckSource(deck, 'note', id);
	const cc = (id: number): MidiSource => _deckSource(deck, 'cc', id);
	const pair = deck === 1 || deck === 3 ? '1-3' : '2-4';
	return [
		{ source: note(DECK_NOTE.play), action: { type: 'deck_play_toggle', deck } },
		{ source: note(DECK_NOTE.cue), action: { type: 'deck_cue', deck } },
		{ source: note(DECK_NOTE.sync), action: { type: 'deck_sync_toggle', deck } },
		...HOT_CUE_NOTES.map((id, index): MidiBinding => ({
			source: note(id),
			action: { type: 'deck_hot_cue', deck, slot: HOT_CUE_SLOTS[index] }
		})),
		{ source: note(DECK_NOTE.loopIn), action: { type: 'deck_loop_in', deck } },
		{ source: note(DECK_NOTE.loopOut), action: { type: 'deck_loop_out', deck } },
		{ source: note(DECK_NOTE.autoLoop), action: { type: 'deck_auto_loop_toggle', deck } },
		{
			source: note(DECK_NOTE.loopCutMinus),
			action: { type: 'deck_loop_scale', deck, factor: 0.5 }
		},
		{ source: note(DECK_NOTE.loopCutPlus), action: { type: 'deck_loop_scale', deck, factor: 2 } },
		{
			source: note(DECK_NOTE.bendMinus),
			action: { type: 'deck_tempo_nudge', deck, direction: -1 }
		},
		{ source: note(DECK_NOTE.bendPlus), action: { type: 'deck_tempo_nudge', deck, direction: 1 } },
		{
			source: note(DECK_CHANGE_NOTE[deck]),
			action: { type: 'mixer_deck_pair_select', pair, deck }
		},
		{ source: note(LOAD_NOTE[deck]), action: { type: 'browse_load', deck } },
		{
			source: cc(JOG_VINYL_CC),
			action: { type: 'deck_jog', deck },
			relative: true,
			relativeCentered: true
		},
		{
			source: cc(JOG_BEND_CC),
			action: { type: 'deck_jog', deck },
			relative: true,
			relativeCentered: true
		},
		{
			source: { ch: DENON_MC6000MK2_DECK_CHANNEL[deck], kind: 'pitchbend', id: 0 },
			action: { type: 'deck_pitch', deck, lsbOffset: null }
		}
	];
}

function _mixerBindings(deck: DeckId): MidiBinding[] {
	const [cueNote, level, high, mid, low, fader] = MIXER_STRIP[deck];
	return [
		{ source: _globalNote(cueNote), action: { type: 'channel_cue', deck } },
		{ source: _globalCc(level), action: { type: 'mixer_channel', deck, target: 'trim' } },
		{
			source: _globalCc(high),
			action: { type: 'mixer_channel', deck, target: 'eq', band: 'high' }
		},
		{ source: _globalCc(mid), action: { type: 'mixer_channel', deck, target: 'eq', band: 'mid' } },
		{ source: _globalCc(low), action: { type: 'mixer_channel', deck, target: 'eq', band: 'low' } },
		{ source: _globalCc(fader), action: { type: 'mixer_channel', deck, target: 'fader' } }
	];
}

const _GLOBAL_BINDINGS: MidiBinding[] = [
	{ source: _globalCc(0x16), action: { type: 'mixer_global', target: 'crossfader' } }, // #135
	{ source: _globalCc(0x19), action: { type: 'mixer_global', target: 'master' } }, // #137
	{ source: _globalCc(0x43), action: { type: 'headphone_mix' } }, // #139 PAN VR
	{ source: _globalCc(0x44), action: { type: 'headphone_level' } }, // #140 PHONES VR
	{ source: _globalCc(0x54), action: { type: 'browse_encoder' }, relative: true } // #94
];

function _deckHints(deck: DeckId): ControlHint[] {
	return [
		...DECK_HINT_NOTES.map((row): ControlHint => ({
			source: _deckSource(deck, 'note', row.id),
			label: `${row.label} (deck ${deck})`
		})),
		{ source: _deckSource(deck, 'note', SHIFT_NOTE[deck]), label: `SHIFT (deck ${deck})` }
	];
}

const _GLOBAL_HINTS: ControlHint[] = [
	...GLOBAL_HINT_NOTES.map((row): ControlHint => ({
		source: _globalNote(row.id),
		label: row.label
	})),
	...GLOBAL_HINT_CCS.map((row): ControlHint => ({ source: _globalCc(row.id), label: row.label }))
];

/** nameMatch: the chart prints no USB descriptor; catalog model is "Denon-MC6000MK2". */
export const DENON_MC6000MK2_MAP: DeviceMap = {
	vendor: 'Denon DJ',
	nameMatch: 'MC[- ]?6000 ?MK ?2',
	bindings: [
		...DECKS.flatMap((d) => _deckBindings(d)),
		...DECKS.flatMap((d) => _mixerBindings(d)),
		..._GLOBAL_BINDINGS
	],
	hints: [...DECKS.flatMap((d) => _deckHints(d)), ..._GLOBAL_HINTS]
};

/** Self-registration: maps/entries.ts discovers this export, so no shared list names this map. */
export const DEVICE_MAP_ENTRIES: readonly DeviceMapEntry[] = [
	{ key: 'DENON_MC6000MK2_MAP', map: DENON_MC6000MK2_MAP, live: true }
];
