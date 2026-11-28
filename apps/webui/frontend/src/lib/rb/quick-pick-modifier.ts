/** The platform's quick-pick modifier: Cmd on macOS, Ctrl elsewhere. */
export function quickPickModifier(platform: string): 'Meta' | 'Control' {
	return /mac|iphone|ipad/i.test(platform) ? 'Meta' : 'Control';
}

/**
 * Whether the quick-pick modifier is still down on the chord that opened the bar: the
 * modifier's own keydown came while the bar was closed, so the numbers show from the
 * opening chord rather than only after the modifier is pressed again.
 */
export function quickModifierHeld(
	event: { metaKey: boolean; ctrlKey: boolean },
	modifier: 'Meta' | 'Control'
): boolean {
	return modifier === 'Meta' ? event.metaKey : event.ctrlKey;
}
