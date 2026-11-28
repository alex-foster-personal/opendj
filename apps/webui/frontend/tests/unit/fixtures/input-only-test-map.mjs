/**
 * Synthetic input-only device map for WebMIDI dispatch tests.
 *
 * It describes no real controller: the wire numbers are arbitrary test values,
 * chosen only to exercise a fader CC, a single-message 14-bit pitch bend and a
 * note on a device that has no MIDI output port. It replaced the Reloop Mixtour
 * map in these tests when that map left the repo (issue #16971).
 */
export const INPUT_ONLY_TEST_MAP = {
	vendor: 'TestVendor',
	nameMatch: '^Input Only Test Device$',
	bindings: [
		{ source: { ch: 1, kind: 'note', id: 0x03 }, action: { type: 'channel_cue', deck: 1 } },
		{
			source: { ch: 1, kind: 'cc', id: 0x05 },
			action: { type: 'mixer_channel', deck: 1, target: 'fader' }
		},
		{
			source: { ch: 1, kind: 'pitchbend', id: 0 },
			action: { type: 'deck_pitch', deck: 1, lsbOffset: null }
		}
	]
};
