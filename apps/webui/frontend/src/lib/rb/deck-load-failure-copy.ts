/**
 * Plain deck-load headlines. A track title may contain " - " (Camelot keys,
 * "7A - 6 - Glasswing"), so this module never splits or cuts on that separator.
 * The raw code, row id and path stay in the toast message and copy detail.
 */

/** Wire codes from ``deck_load_refusal`` (issue #11290). */
export type DeckLoadRefusalWire = 'streaming' | 'cloud_policy_unconfigured';

/** Plain words for a library load refusal, keyed on the backend's detail.code. */
export const LIBRARY_LOAD_FAILURE_WORDS: ReadonlyMap<string, string> = new Map([
	['TRACK_NOT_FOUND', 'this track is no longer in the library'],
	['AUDIO_FILE_MISSING', "this track's audio file is missing on this machine"],
	['CLOUD_ASSET_UNAVAILABLE', "this track's audio is not on this machine and could not be fetched"],
	[
		'CLOUD_POLICY_UNCONFIGURED',
		'cloud audio is not set up on this machine, so this track cannot be fetched'
	],
	[
		'AUDIO_ACCESS_BLOCKED',
		"this track's file did not open in time - its drive or folder is not answering"
	]
]);

function sentenceFor(code: string, words: string): string {
	return `${words.charAt(0).toUpperCase()}${words.slice(1)}.`;
}

/** Up-front library refusal for ``CLOUD_POLICY_UNCONFIGURED`` (issue #11290). */
export function cloudPolicyUpfrontRefusal(): string {
	const words = LIBRARY_LOAD_FAILURE_WORDS.get('CLOUD_POLICY_UNCONFIGURED');
	if (words === undefined) {
		throw new Error('CLOUD_POLICY_UNCONFIGURED missing from LIBRARY_LOAD_FAILURE_WORDS');
	}
	return sentenceFor('CLOUD_POLICY_UNCONFIGURED', words);
}

/**
 * Expected play-refusals the DJ already saw. Token list locksteps
 * ``EXPECTED_LIBRARY_REFUSAL_CODES`` in budget.py. AUDIO_FILE_MISSING is
 * absent on purpose (iCloud stubs still ship to Sentry).
 */
const EXPECTED_LIBRARY_REFUSAL_TOKEN =
	/(?:^|[\s:])(CLOUD_ASSET_UNAVAILABLE|AUDIO_NOT_ON_THIS_MACHINE|CLOUD_POLICY_UNCONFIGURED|CLOUD_HYDRATING|TRACK_NOT_FOUND|USB_STICK_NOT_MOUNTED|USB_FILE_MISSING|USB_TRACK_NOT_FOUND):/;

const EXPECTED_LIBRARY_REFUSAL_SENTENCES: readonly string[] = [
	"This file isn't on this computer.",
	"This track's audio is not on this machine and could not be fetched.",
	"Its audio isn't on this Mac (looked at "
];

/** True when the banner or escalated deck-error payload is an expected refusal. */
export function isExpectedLibraryRefusalMessage(message: string): boolean {
	if (EXPECTED_LIBRARY_REFUSAL_TOKEN.test(message)) return true;
	return EXPECTED_LIBRARY_REFUSAL_SENTENCES.some((sentence) => message.includes(sentence));
}

/** A path the backend already named with `at '...'` or `at "..."`. */
export function lookedAtPath(text: string): string | null {
	const match = / at '([^']+)'/.exec(text) ?? / at "([^"]+)"/.exec(text);
	return match?.[1] ?? null;
}

/**
 * The first known library code in `text`. Matches `CODE: ` at the start or
 * after a colon-space, so a title like "7A - 6 - Glasswing" is not read as a code.
 */
export function libraryFailureCodeInText(text: string): string | undefined {
	let winner: string | undefined;
	let winnerAt = -1;
	for (const code of LIBRARY_LOAD_FAILURE_WORDS.keys()) {
		const pattern = new RegExp(`(?:^|: )${code}: `, 'g');
		for (const match of text.matchAll(pattern)) {
			const at = match.index ?? -1;
			if (at > winnerAt) {
				winnerAt = at;
				winner = code;
			}
		}
	}
	return winner;
}

/** Title sitting before `: CODE: `, with a leading `Deck N load failed - ` removed. */
export function trackTitleBeforeCode(text: string, code: string): string | null {
	const marker = `: ${code}: `;
	// First marker only: loadMessage and Error.message are often the same string;
	// joining them duplicates the line, and lastIndexOf would swallow the code tail into the title.
	const at = text.indexOf(marker);
	if (at === -1) return null;
	const title = text
		.slice(0, at)
		.replace(/^Deck \d load failed - /i, '')
		.trim();
	return title.length > 0 ? title : null;
}

/**
 * One plain sentence for `code`. Cloud audio that names a path says where
 * this Mac looked, which is the sentence a DJ can act on.
 */
export function plainLibraryLoadSentence(code: string, detail: string): string | null {
	const words = LIBRARY_LOAD_FAILURE_WORDS.get(code);
	if (words === undefined) return null;
	if (code === 'CLOUD_ASSET_UNAVAILABLE') {
		const path = lookedAtPath(detail);
		if (path !== null) return `Its audio isn't on this Mac (looked at ${path}).`;
	}
	return sentenceFor(code, words);
}

/**
 * `text` in plain words when it carries a library code, else unchanged. For a message
 * that wraps a load failure in its own sentence: left raw, the toast formatter would
 * read everything before the code as a track title.
 */
export function plainLibraryFailureText(text: string): string {
	const code = libraryFailureCodeInText(text);
	return (code === undefined ? undefined : LIBRARY_LOAD_FAILURE_WORDS.get(code)) ?? text;
}

/** Headline for one coded library failure. `deck` null leaves the deck unnamed. */
export function deckLoadPlainHeadline(
	deck: number | null,
	title: string | null,
	code: string,
	detail: string
): string | null {
	const sentence = plainLibraryLoadSentence(code, detail);
	if (sentence === null) return null;
	const who = deck === null ? '' : `Deck ${deck}: `;
	if (title !== null && title !== '') return `${who}couldn't load "${title}". ${sentence}`;
	return `${who}${sentence}`;
}
