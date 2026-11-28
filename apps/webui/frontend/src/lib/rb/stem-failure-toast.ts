/**
 * The toast a deck raises when its stems could not be loaded.
 *
 * A track the published stem index does not list simply has no stems yet, which is
 * normal for most of a library: that gets one calm plain sentence, with the code and
 * id kept in the expandable detail only. Every other failure stays a loud error with
 * its own text.
 */

/** Codes that mean "this track has no stems yet", not "something broke". */
const NO_STEMS_YET_CODES = new Set(['STEM_BUNDLE_NOT_INDEXED']);

export type StemFailureToast = {
	kind: 'info' | 'error';
	/** The visible sentence (also the toast message). */
	headline: string;
	/** The raw error text, shown only behind the toast's details toggle. */
	detail: string;
};

/** The `code` an RbApiError or ApiError carries, or null for any other value. */
function _errorCode(error: unknown): string | null {
	if (typeof error !== 'object' || error === null || !('code' in error)) return null;
	const code = (error as { code: unknown }).code;
	return typeof code === 'string' ? code : null;
}

export function stemFailureToast(deck: number, error: unknown): StemFailureToast {
	const raw = error instanceof Error ? error.message : String(error);
	const code = _errorCode(error);
	if (code !== null && NO_STEMS_YET_CODES.has(code))
		return { kind: 'info', headline: `Deck ${deck}: this track has no stems yet`, detail: raw };
	return { kind: 'error', headline: `Deck ${deck} stems unavailable - ${raw}`, detail: raw };
}
