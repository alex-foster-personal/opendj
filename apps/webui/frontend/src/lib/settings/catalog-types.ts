/**
 * Shape of a settings catalog entry. Kept apart from catalog.ts so a setting
 * module the catalog imports can type itself without importing the catalog back.
 */

export type SettingGroupId =
	| 'appearance'
	| 'library'
	| 'performance'
	| 'mixer'
	| 'analysis'
	| 'confirmations'
	| 'sync'
	| 'cloudsync'
	| 'keyboard'
	| 'advanced';

export interface SettingGroup {
	id: SettingGroupId;
	label: string;
}

/** Safe catalog actions a row runs through the typed API client; none is ever a live write (#12988). */
export type SettingActionId =
	'ratings_sync_status' | 'ratings_sync_dry_run' | 'assistant_status' | 'variant_picks_export';

export type SettingControl =
	| { kind: 'boolean' }
	| { kind: 'enum'; options: ReadonlyArray<{ value: string; label: string }> }
	| {
			kind: 'multi_bool';
			keys: ReadonlyArray<{ id: string; label: string; title: string }>;
	  }
	// Pure-navigation entry: searchable pointer to a full route page. The
	// overlay renders an `<a href>` control and `activateSetting` calls `goto`.
	| { kind: 'link'; href: string }
	// A safe read or dry run through the typed API client: command search and
	// the overlay run it and show the sentence it resolves with.
	| { kind: 'action'; action: SettingActionId }
	// A live numeric row: range slider + value readout + a "default" reset.
	// Bounds come from the module that VALIDATES the value (never a second
	// literal here), so no slider position can be one the setter refuses.
	| {
			kind: 'number';
			min: number;
			max: number;
			step: number;
			/** What "Reset to default" restores, and the value shown as default. */
			defaultValue: number;
			/** Rendered after the readout, e.g. 'x'. */
			unit: string;
	  }
	// One path per line; saved via overlay Apply (async existence check on server).
	| { kind: 'path_lines'; notice: string }
	// The set recording's format; choices and sizes come from the recorder route.
	| { kind: 'recording_quality' }
	// Overlay URL plus now-playing / OBS fields (issue #15401).
	| { kind: 'streaming' }
	// R2 account, key id, secret (Keychain, never echoed) and bucket for cloud offload.
	| { kind: 'cloud_offload_credentials' };

/** Kinds of live preview a settings row can carry (rendered by SettingsOverlay). */
export type SettingPreview = 'waveform' | 'sections';

/** Interactive try-it controls rendered under a row (not a per-option preview). */
export type SettingTester = 'drag';

export interface SettingDef {
	id: string;
	label: string;
	group: SettingGroupId;
	keywords: readonly string[];
	/** Short summary, indexed by settings search. Not rendered as a hover tooltip: cards show `detail` instead (Mon 5 Oct 2026). */
	title: string;
	/** Longer explanation, always visible under the row (no hover-to-expand). */
	detail: string;
	/** false = grayed inert todo (PARITY-TODO). Hidden unless the
	 * "Show developer pages" pref (show_dev_ui) is on. The shipped catalog has
	 * no such row (SETSTUB-01); the field and its render path stay so a future
	 * placeholder is grayed and refused rather than live. */
	implemented: boolean;
	/** true = a developer-only row, shown only while show_dev_ui is on. */
	devOnly?: boolean;
	/** A live thumbnail rendered under the control; every option value must paint one. */
	preview?: SettingPreview;
	/** Try-it controls under the row, e.g. R6's test knobs and faders. */
	tester?: SettingTester;
	control: SettingControl;
}

/** A catalog row whose control is a link, as `catalogLinkSettings` narrows to. */
export type LinkSettingDef = SettingDef & { control: { kind: 'link'; href: string } };
