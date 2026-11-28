/**
 * Assistant text to safe HTML: `marked` parses, DOMPurify strips anything
 * executable. Pure apart from the DOM DOMPurify needs, so the view can
 * `{@html}` the result and stay presentational.
 *
 * Links open outside the app: a model-written href must never navigate the
 * window that is playing the decks.
 *
 * OJ-16817: OJ writes a plain hyphen, never U+2014 or U+2013. The prompt rule
 * catches most; this catches the rest in OJ's drawn reply prose. Code spans,
 * code blocks and double-quoted text (a quoted track title) keep their own
 * characters.
 */
import DOMPurify from 'dompurify';
import { Marked, type Tokens } from 'marked';

const LONG_DASHES = /[—–]/g;
/** Double-quoted runs, straight or curly, kept as written. */
const QUOTED = /("[^"\n]*"|“[^”\n]*”)/;

/** Prose with each U+2014 and U+2013 as a hyphen, quoted runs untouched. */
export function plainDashes(text: string): string {
	return text
		.split(QUOTED)
		.map((part, index) => (index % 2 === 1 ? part : part.replace(LONG_DASHES, '-')))
		.join('');
}

const parser = new Marked({
	gfm: true,
	breaks: true,
	async: false,
	walkTokens(token) {
		// Only prose leaves: `codespan` and `code` tokens are never `text`.
		if (token.type === 'text' && !(token as Tokens.Text).tokens) {
			const leaf = token as Tokens.Text;
			leaf.text = plainDashes(leaf.text);
		}
	}
});
let hooked = false;

/** OJ's reply as HTML before sanitising (node-testable, no DOM). */
export function ojReplyHtml(text: string): string {
	return parser.parse(text, { async: false });
}

export function renderMarkdown(text: string): string {
	return purifier().sanitize(ojReplyHtml(text));
}

function purifier(): typeof DOMPurify {
	if (!DOMPurify.isSupported)
		throw new Error('renderMarkdown needs a DOM; DOMPurify is unsupported here');
	if (!hooked) {
		DOMPurify.addHook('afterSanitizeAttributes', (node) => {
			if (node.tagName !== 'A') return;
			node.setAttribute('target', '_blank');
			node.setAttribute('rel', 'noopener noreferrer');
		});
		hooked = true;
	}
	return DOMPurify;
}
