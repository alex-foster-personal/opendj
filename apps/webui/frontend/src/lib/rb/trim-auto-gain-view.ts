/**
 * MIXUX-15653: how a channel's TRIM knob shows auto gain (pure, no runes).
 *
 * MIXUX-17100: the TRIM knob is drawn at the user's own trim, so a loaded track
 * with no trim of its own sits at the centre (0.5 = 0 dB), as on rekordbox and
 * Serato hardware. Auto gain multiplies a linear factor into the same trim
 * stage without moving the knob; while that factor is not unity a ghost tick
 * marks where the channel's gain really sits (`trim * autoGainLinear`), so the
 * eye reads "auto gain moved the level by this much". Turning the knob sets the
 * user's trim directly: no pickup, and a MIDI controller's position matches.
 *
 * Issue #10108: the gain-to-position maths go through the TRIM range law, so under
 * +9 dB the knob is drawn where its own law puts that gain; under +6 dB this is
 * exactly the old `trim * autoGainLinear`.
 */
import { trimGainFromKnob, trimKnobFromGain, type TrimRangeDb } from '$lib/rb/trim-law';

/** Below this the adjustment is not worth a ghost (|offset| under 0.05 dB). */
const UNITY_EPSILON = 10 ** (0.05 / 20) - 1;

function _assertGain(autoGainLinear: number): void {
	if (!Number.isFinite(autoGainLinear) || autoGainLinear <= 0) {
		throw new RangeError(
			`auto gain linear factor must be a positive number, got ${autoGainLinear}`
		);
	}
}

/** The position whose gain is the user's trim gain times auto gain. */
export function trimKnobPosition(
	trim: number,
	autoGainLinear: number,
	rangeDb: TrimRangeDb
): number {
	_assertGain(autoGainLinear);
	return trimKnobFromGain(trimGainFromKnob(trim, rangeDb) * autoGainLinear, rangeDb);
}

/** The ghost tick: where auto gain puts the channel's gain, or null at unity. */
export function trimAutoGainGhost(
	trim: number,
	autoGainLinear: number,
	rangeDb: TrimRangeDb
): number | null {
	_assertGain(autoGainLinear);
	return Math.abs(autoGainLinear - 1) < UNITY_EPSILON
		? null
		: trimKnobPosition(trim, autoGainLinear, rangeDb);
}

/** Trim hover text: the user's trim in dB (`TRIM +3.0 dB`), what auto gain did and the
 * meter calibration numbers, in plain words. */
export function trimHoverDetail(parts: {
	trimDb: string;
	autoGainTitle: string;
	redDbfs: number | null;
	ceilingDbfs: number | null;
}): string {
	const red = parts.redDbfs === null ? 'not captured' : `${parts.redDbfs.toFixed(1)} dBFS`;
	const ceiling =
		parts.ceilingDbfs === null ? 'not captured' : `${parts.ceilingDbfs.toFixed(1)} dBFS`;
	// The readout's "Click to ..." hint belongs to the levels menu, not to the knob.
	const autoGain = parts.autoGainTitle.replace(/\s*Click to [^.]*\.\s*$/, '');
	return `${parts.trimDb}. ${autoGain} Meter red anchor ${red}, master ceiling ${ceiling} (change them in Levels, the arrow beside the speaker, top right).`;
}
