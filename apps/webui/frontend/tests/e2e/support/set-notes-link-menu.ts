/**
 * Pure step behind set-notes.spec.ts's right-click Link to: wait (#11666).
 *
 * Kept free of Playwright so tests/unit/set-notes-link-menu-wait.test.mjs can
 * pin the failure text without a browser when the suggestion row never appears.
 */

export const LINK_SUGGESTION_PREFIX = /^Link to: /;

/** Poll return value: `'ok'` when a Link to: row is visible, else a failure line. */
export function linkSuggestionPollValue(
	suggestionCount: number,
	suggestionText: string | null,
	fallbackText: string | null
): 'ok' | string {
	if (suggestionCount > 0) {
		const text = (suggestionText ?? '').trim();
		if (LINK_SUGGESTION_PREFIX.test(text)) return 'ok';
	}
	const fallback = (fallbackText ?? '').trim();
	const visible = fallback.length > 0 ? fallback : '(menu fallback empty)';
	return `no set-notes-link-suggestion within 10 s; menu shows: ${visible}`;
}
