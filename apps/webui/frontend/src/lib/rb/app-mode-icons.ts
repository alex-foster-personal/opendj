/**
 * Icon ids for the PERFMODE-13 app-mode chooser tiles. MODES-SAT5: `practice`
 * replaces `prep` (Practice is Gig's surface, so it gets Gig's plan as a rehearsal).
 */

export const APP_MODE_ICON_IDS = ['practice', 'gig', 'library', 'trackify'] as const;

export type AppModeIconId = (typeof APP_MODE_ICON_IDS)[number];

export function modeIconClass(iconId: AppModeIconId): string {
	return iconId;
}
