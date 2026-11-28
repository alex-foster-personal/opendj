/**
 * A component source with its line wraps folded away (PR #16134). The B2B Link drift pins match
 * statements and copy as written; the formatter wraps long lines at main's print width, which is
 * not a behaviour change. Whitespace at a tag edge goes too (Svelte collapses it). Pure: it reads nothing.
 */
export function foldWraps(source) {
	return String(source)
		.replace(/\s*\n\s*/g, ' ')
		.replace(/\(\s+/g, '(')
		.replace(/\s+\)/g, ')')
		.replace(/(?<!=)>\s+/g, '>')
		.replace(/\s+</g, '<');
}
