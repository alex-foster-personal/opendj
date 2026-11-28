/**
 * Issue #10204 (spike #9438 section 7 item 3): one generic agent twin for
 * any implemented Settings catalog entry. The `ui_pref` performance command
 * and `opendj ui-pref <id> <value>` look the id up in SETTINGS_CATALOG, refuse
 * an unknown, unimplemented or non boolean / enum / number entry, type-check
 * the value against the control, then call `applySettingChange`: the same
 * path the Settings overlay uses, so there is no second write path.
 */

import type { SettingDef } from './catalog-types';

export type UiPrefValue = boolean | string | number;

/**
 * The value to apply for `id`, or a thrown Error whose message names the id
 * and why it was refused. An enum value given as a number (the CLI reads
 * `-6` as a number) is taken when its text is one of the options.
 */
export function checkUiPref(
	catalog: readonly SettingDef[],
	id: string,
	value: UiPrefValue
): UiPrefValue {
	const def = catalog.find((entry) => entry.id === id);
	if (def === undefined) throw new Error(`ui_pref: ${id} is not a Settings catalog id`);
	if (!def.implemented) throw new Error(`ui_pref: ${id} is not implemented`);
	const control = def.control;
	if (control.kind === 'boolean') {
		if (typeof value !== 'boolean') {
			throw new Error(`ui_pref: ${id} takes true or false, got ${String(value)}`);
		}
		return value;
	}
	if (control.kind === 'enum') {
		const allowed = control.options.map((option) => option.value);
		const text = typeof value === 'number' ? String(value) : value;
		if (typeof text !== 'string' || !allowed.includes(text)) {
			throw new Error(`ui_pref: ${id} must be one of ${allowed.join('|')}, got ${String(value)}`);
		}
		return text;
	}
	if (control.kind === 'number') {
		if (typeof value !== 'number' || !Number.isFinite(value)) {
			throw new Error(
				`ui_pref: ${id} takes a number in ${control.min}..${control.max}, got ${String(value)}`
			);
		}
		if (value < control.min || value > control.max) {
			throw new Error(`ui_pref: ${id} must be within ${control.min}..${control.max}, got ${value}`);
		}
		return value;
	}
	throw new Error(
		`ui_pref: ${id} is a ${control.kind} entry; only boolean, enum and number entries are set this way`
	);
}

/**
 * Check, then apply once through the Settings overlay's own path; nothing is
 * written on a refusal. A number goes over as its text, as the overlay's
 * slider writes it (`applySettingChange(id, String(value))`).
 */
export function runUiPrefCommand(
	command: { id: string; value: UiPrefValue },
	deps: {
		catalog: readonly SettingDef[];
		apply: (id: string, value: boolean | string) => void;
	}
): void {
	const value = checkUiPref(deps.catalog, command.id, command.value);
	deps.apply(command.id, typeof value === 'number' ? String(value) : value);
}
