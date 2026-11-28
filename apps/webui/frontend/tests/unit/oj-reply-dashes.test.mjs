/**
 * OJ's drawn replies use a plain hyphen where the model wrote U+2014 or U+2013, except inside code
 * spans, code blocks and double-quoted text (a quoted track title keeps its own characters).
 *
 * [if] U+2014 or U+2013 survives in OJ's reply prose, or one is changed inside code or a quoted
 * title [then] broken.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let md;
before(async () => {
	md = await loadTypeScriptModule('src/lib/assistant/markdown.ts');
});

const EM = '—';
const EN = '–';

test('if U+2014 or U+2013 survives in reply prose, then broken', () => {
	const html = md.ojReplyHtml(
		`Deck 1 is ready ${EM} load deck 2 next, around 122${EN}124 bpm.\n\n- one ${EM} two\n- **bold ${EN} text**`
	);
	assert.ok(!html.includes(EM) && !html.includes(EN), html);
	assert.match(html, /ready - load deck 2/);
	assert.match(html, /122-124 bpm/);
	assert.match(html, /<strong>bold - text<\/strong>/);
});

test('if a dash inside code or a quoted title is changed, then broken', () => {
	const html = md.ojReplyHtml(
		`Run \`a${EM}b\` then:\n\n\`\`\`\nx ${EN} y\n\`\`\`\n\nPlaying "Night ${EM} Edit" and “Side ${EN} B” now ${EM} enjoy.`
	);
	assert.match(html, new RegExp(`<code>a${EM}b</code>`));
	assert.ok(html.includes(`x ${EN} y`), 'fenced code kept');
	assert.ok(html.includes(`Night ${EM} Edit`), 'quoted title kept');
	assert.ok(html.includes(`Side ${EN} B`), 'curly-quoted title kept');
	assert.match(html, /now - enjoy/);
});
