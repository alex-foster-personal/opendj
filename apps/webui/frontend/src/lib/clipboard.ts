/**
 * The one way the web UI writes text to the system clipboard (CLIP-16556).
 *
 * Every copy button calls `systemClipboard().writeText(text)` instead of
 * `navigator.clipboard`, which tests/unit/clipboard.test.mjs enforces.
 *
 * Why one helper: inside the Electron shell the page's navigator.clipboard is
 * refused ("Write permission denied"), because the shell grants pages only a
 * short permission list. Each button had its own direct call, so each one
 * failed on its own. The order, first that exists wins:
 *
 *   1. ELECTRON BRIDGE. `window.opendjShell.clipboard.writeText` (shell bridge
 *      version 5+), written by the main process's clipboard module.
 *   2. navigator.clipboard, the browser tab path.
 *   3. document.execCommand('copy') on a hidden textarea, for a shell older
 *      than version 5 or a page that refused step 2. It reports success, so a
 *      refusal still throws.
 *
 * A write that could not happen THROWS, naming why. It never resolves quietly.
 *
 * Requirements:
 *   ✔︎ systemClipboard prefers the Electron bridge when present.
 *     [if] a page inside the shell writes through navigator.clipboard [then ⛔️] broken
 *   ✔︎ systemClipboard falls back to the textarea copy when navigator refuses.
 *     [if] a refused navigator write ends the copy with no second try [then ⛔️] broken
 *   ✔︎ a copy no path can make throws.
 *     [if] systemClipboard().writeText resolves when every path refused [then ⛔️] broken
 *
 * -Claude
 */

export interface ClipboardLike {
	writeText(text: string): Promise<void>;
}

export type ClipboardScope = { readonly [key: string]: unknown };

// ----- the paths ----------------------------------------------------------

function _shellClipboard(scope: ClipboardScope): ClipboardLike | undefined {
	const shell = scope.opendjShell as
		{ kind?: unknown; clipboard?: { writeText?: unknown } } | null | undefined;
	if (shell === null || typeof shell !== 'object' || shell.kind !== 'electron') return undefined;
	const writeText = shell.clipboard?.writeText;
	if (typeof writeText !== 'function') return undefined;
	return { writeText: (text) => (writeText as (text: string) => Promise<void>)(text) };
}

function _navigatorClipboard(scope: ClipboardScope): ClipboardLike | undefined {
	const navigatorLike = scope.navigator as { clipboard?: ClipboardLike } | undefined;
	const clipboard = navigatorLike?.clipboard;
	return clipboard !== undefined && typeof clipboard.writeText === 'function'
		? clipboard
		: undefined;
}

function _textareaCopy(doc: Document, text: string): boolean {
	const area = doc.createElement('textarea');
	area.value = text;
	area.setAttribute('readonly', '');
	area.style.position = 'fixed';
	area.style.opacity = '0';
	area.style.pointerEvents = 'none';
	doc.body.appendChild(area);
	try {
		area.select();
		return doc.execCommand('copy');
	} finally {
		area.remove();
	}
}

// ----- the helper ---------------------------------------------------------

/** The clipboard to write, or undefined when this page has no way at all. */
export function systemClipboard(scope: ClipboardScope = globalThis): ClipboardLike | undefined {
	const shell = _shellClipboard(scope);
	if (shell !== undefined) return shell;
	const browser = _navigatorClipboard(scope);
	const doc = scope.document as Document | undefined;
	const canTextarea =
		doc !== undefined && typeof doc.execCommand === 'function' && doc.body != null;
	if (browser === undefined && !canTextarea) return undefined;
	return {
		async writeText(text: string): Promise<void> {
			let refusal: unknown = null;
			if (browser !== undefined) {
				try {
					await browser.writeText(text);
					return;
				} catch (cause) {
					refusal = cause;
				}
			}
			if (canTextarea && _textareaCopy(doc as Document, text)) return;
			const first = refusal instanceof Error ? `${refusal.message}; ` : '';
			throw new Error(`${first}the textarea copy was refused too`);
		}
	};
}

/** Write `text`, or throw naming why not. What a copy button calls. */
export async function copyText(text: string, scope: ClipboardScope = globalThis): Promise<void> {
	const clipboard = systemClipboard(scope);
	if (clipboard === undefined) {
		throw new Error(
			'this page has no clipboard: no shell bridge, no browser clipboard API, no document'
		);
	}
	await clipboard.writeText(text);
}
