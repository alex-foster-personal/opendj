/**
 * #1475 / METERCAL: the R (meter red anchor) and M (master ceiling) button
 * text, shared by the Levels modal and anything else that shows them. Every
 * numeric readout carries a title explaining the number (house rule).
 */
import { LEVEL_CALIBRATION_REFUSAL } from '$lib/rb/level-calibration-command';

export type LevelCalibrationKind = 'red' | 'ceiling';

export const LEVEL_CALIBRATION_LABEL: Record<LevelCalibrationKind, string> = {
	red: 'Meter red anchor',
	ceiling: 'Master output ceiling'
};

export function levelCalibrationTitle(
	kind: LevelCalibrationKind,
	dbfs: number | null,
	enabled: boolean
): string {
	const label = LEVEL_CALIBRATION_LABEL[kind];
	if (dbfs === null) {
		return (
			`${label}: not captured. Click while a loud passage plays on this channel. ` +
			LEVEL_CALIBRATION_REFUSAL
		);
	}
	const action = enabled
		? 'Click to disable (keeps the captured level).'
		: 'Click to re-capture and enable.';
	return `${label}: ${dbfs.toFixed(1)} dBFS, captured at this channel's tap, currently ${enabled ? 'ON' : 'OFF'}. ${action}`;
}
