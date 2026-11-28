/**
 * A11Y-16129: no element under src/lib or src/routes takes a positive tabindex,
 * so Tab order on /performance is the document order of its regions. The
 * existing `tabindex="0"` and `-1` roving patterns are allowed.
 *
 * - [if] a .svelte, .ts or .js source under src/lib or src/routes sets tabindex
 *   (attribute or tabIndex property) to 1 or higher [then] ⛔️
 */
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const FRONTEND = fileURLToPath(new URL('../..', import.meta.url));
const ROOTS = ['src/lib', 'src/routes'];
const EXTENSIONS = ['.svelte', '.ts', '.js'];
const POSITIVE_TABINDEX = /\btab[iI]ndex\s*[=:]\s*["'{]?\s*\+?([1-9][0-9]*)\b/g;

function* sources(dir) {
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const path = join(dir, entry.name);
		if (entry.isDirectory()) yield* sources(path);
		else if (EXTENSIONS.some((ext) => entry.name.endsWith(ext))) yield path;
	}
}

function positiveTabindexes(text) {
	return [...text.matchAll(POSITIVE_TABINDEX)].map((m) => m[0]);
}

test('the scan flags a positive tabindex and passes 0 and -1', () => {
	assert.deepEqual(positiveTabindexes('<div tabindex="2">'), ['tabindex="2']);
	assert.deepEqual(positiveTabindexes('<div tabindex={1}>'), ['tabindex={1']);
	assert.deepEqual(positiveTabindexes('el.tabIndex = 3;'), ['tabIndex = 3']);
	assert.deepEqual(
		positiveTabindexes('<tr tabindex={i === active ? 0 : -1}> <b tabindex="0"> el.tabIndex = -1'),
		[]
	);
});

test('[if] any source under src/lib or src/routes sets a positive tabindex [then] ⛔️', () => {
	const hits = [];
	let scanned = 0;
	for (const root of ROOTS) {
		for (const path of sources(join(FRONTEND, root))) {
			scanned++;
			for (const hit of positiveTabindexes(readFileSync(path, 'utf8'))) {
				hits.push(`${relative(FRONTEND, path)}: ${hit}`);
			}
		}
	}
	assert.ok(scanned > 100, `if the scan reads only ${scanned} files then it is inert`);
	assert.deepEqual(hits, [], 'positive tabindex breaks the region Tab order on /performance');
});
