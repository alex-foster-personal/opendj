// requirement: WEBUI-15124
/**
 * WEBUI-15124: the library-health tooltip never takes pointer input.
 *
 * Issue #14775: without pointer-events: none the nightly playlist switch bench
 * hung forever because the fixed popover intercepted clicks on the playlist tree.
 *
 * [if] the health tooltip is showing over a playlist row [then] a click at
 *   that row selects the playlist [else stop].
 * [if] the pointer moves off the health dots onto the tooltip [then] the
 *   tooltip closes instead of staying open [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const PANEL = path.join(
	path.dirname(fileURLToPath(import.meta.url)),
	'../../src/lib/components/rb/BrowserPanel.svelte'
);

function stripComments(src) {
	return src
		.replace(/<!--[\s\S]*?-->/g, '')
		.replace(/\/\*[\s\S]*?\*\//g, '')
		.replace(/\/\/.*$/gm, '');
}

function readPanel() {
	return readFileSync(PANEL, 'utf8');
}

function styleBlock(src) {
	const start = src.indexOf('<style>');
	assert.ok(start >= 0, 'BrowserPanel must declare a style block');
	return stripComments(src.slice(start));
}

function cssRule(style, selector) {
	const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
	const match = new RegExp(`(?:^|\\n)\\t${escaped} \\{([\\s\\S]*?)\\n\\t\\}`).exec(style);
	return match ? match[1] : null;
}

/**
 * @param {string} src full BrowserPanel.svelte source
 * @returns {string[]}
 */
function healthPopoverPointerFailures(src) {
	const failures = [];
	const style = styleBlock(src);
	const popover = cssRule(style, '.health-popover');
	if (popover === null) {
		failures.push('`.health-popover` rule is missing from BrowserPanel style block');
		return failures;
	}
	if (!/position:\s*fixed;/.test(popover)) {
		failures.push('.health-popover must stay position: fixed over the playlist rail');
	}
	if (!/(?:^|\n)\s*pointer-events:\s*none;/.test(popover)) {
		failures.push(
			'.health-popover must declare pointer-events: none or issue #14775 playlist switch bench hang returns'
		);
	}
	if (!/\.library-health:hover \.health-popover/.test(style)) {
		failures.push('.library-health:hover must reveal the health popover');
	}

	const baseAt = style.indexOf('\t.health-popover {');
	if (baseAt < 0) return failures;
	const tail = style.slice(baseAt);
	const rules = [...tail.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
	let pastBase = false;
	for (const match of rules) {
		const selector = match[1].replace(/\s+/g, ' ').replace(/\( /g, '(').replace(/ \)/g, ')').trim();
		const body = match[2];
		if (selector === '.health-popover') {
			pastBase = true;
			continue;
		}
		if (!pastBase || !selector.includes('health-popover')) continue;
		if (/pointer-events:\s*auto\b/.test(body)) {
			failures.push(`${selector} must not set pointer-events: auto on the health tooltip`);
		}
	}
	return failures;
}

test('WEBUI-15124: health popover is fixed, hover-opened, and never takes pointer input', () => {
	assert.deepEqual(healthPopoverPointerFailures(readPanel()), []);
});

test('WEBUI-15124 mutation: removing pointer-events: none fails naming issue #14775 bench hang', () => {
	const broken = readPanel().replace(
		/(\t\.health-popover \{[\s\S]*?)\n\t\tpointer-events: none;\n/,
		'$1\n'
	);
	const failures = healthPopoverPointerFailures(broken);
	assert.notDeepEqual(failures, [], 'removing pointer-events: none must go red');
	assert.match(
		failures.join(' '),
		/14775/,
		'failure must name issue #14775 playlist switch bench hang'
	);
});
