/** OJ's on-screen views (OJ-MON16), pure so the command guards can import them without runes. */
export const OJ_VIEWS = ['closed', 'icon', 'popover', 'panel'] as const;
export type OjView = (typeof OJ_VIEWS)[number];
export type OjChatView = 'popover' | 'panel';
export type OjPlaced = 'icon' | 'popover';

export function isOjView(value: unknown): value is OjView {
	return typeof value === 'string' && (OJ_VIEWS as readonly string[]).includes(value);
}
