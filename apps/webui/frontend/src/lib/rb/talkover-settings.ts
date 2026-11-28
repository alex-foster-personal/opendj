/**
 * TALK OVER settings seam (issue #10113): the mode and level are settings (prefs); the engine
 * registers its applier here so a settings row reaches the live detector without prefs importing
 * the engine or the mic channel.
 */
export type TalkoverSettingsMode = 'normal' | 'advanced';
export type TalkoverSettingsLevelDb = -6 | -12 | -18 | -24;

let _applier: ((mode: TalkoverSettingsMode, levelDb: TalkoverSettingsLevelDb) => void) | null =
	null;

export function registerTalkoverSettingsApplier(
	applier: ((mode: TalkoverSettingsMode, levelDb: TalkoverSettingsLevelDb) => void) | null
): void {
	_applier = applier;
}

/** A TALK OVER setting changed: hand the pair to the live channel, if a graph is built. */
export function announceTalkoverSettings(
	mode: TalkoverSettingsMode,
	levelDb: TalkoverSettingsLevelDb
): void {
	_applier?.(mode, levelDb);
}
