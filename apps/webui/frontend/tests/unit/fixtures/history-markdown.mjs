/**
 * Dependency double for the history log's SSR tests, where DOMPurify requires a DOM.
 * These tests cover history containment, not markdown parsing or sanitization.
 * Browser acceptance runs the production markdown path.
 */
export const plainDashes = (text) => text;
export const renderMarkdown = (text) => text.replace(/[&<>]/g, (char) => ({
	'&': '&amp;', '<': '&lt;', '>': '&gt;'
})[char]);
