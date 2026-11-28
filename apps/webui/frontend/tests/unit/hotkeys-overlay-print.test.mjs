// [if] the hotkeys overlay is printed [then] it remains a one-page, two-column
// chord/action sheet without the screen-only chrome, [else stop]
// [if] the Print button is activated [then] it calls the browser print flow,
// [else stop]

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { compile, parse } from 'svelte/compiler';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const COMPONENT = fileURLToPath(
	new URL('../../src/lib/components/rb/hotkeys/HotkeysOverlayView.svelte', import.meta.url)
);
const SOURCE = readFileSync(COMPONENT, 'utf8');
const ENTRY = [
	"export { default as HotkeysOverlayView } from '$lib/components/rb/hotkeys/HotkeysOverlayView.svelte';",
	"export { HOTKEYS_OVERLAY_TRIGGER } from '$lib/components/rb/hotkeys/hotkeys-registry';",
	"export { render } from 'svelte/server';"
].join('\n');

let mod;

before(async () => {
	mod = await loadSvelteSsrModule(ENTRY, { css: 'injected' });
});

function balancedBlock(source, opener) {
	const start = source.indexOf(opener);
	assert.notEqual(start, -1, `missing ${opener}`);
	const open = source.indexOf('{', start);
	let depth = 0;
	for (let index = open; index < source.length; index += 1) {
		if (source[index] === '{') depth += 1;
		if (source[index] === '}') depth -= 1;
		if (depth === 0) return source.slice(open + 1, index);
	}
	assert.fail(`unbalanced ${opener}`);
}

function cssRuleBody(source, opener) {
	const start = source.indexOf(opener);
	assert.notEqual(start, -1, `missing print rule ${opener}`);
	return balancedBlock(source.slice(start), opener);
}

function renderView(view = 'grid', open = true) {
	return mod.render(mod.HotkeysOverlayView, {
		props: {
			open,
			view,
			query: '',
			entries: [
				{ id: 'play', chord: 'Space', description: 'Play or pause', group: 'Transport' },
				{ id: 'cue', chord: 'C', description: 'Set cue point', group: 'Cues' }
			],
			trigger: mod.HOTKEYS_OVERLAY_TRIGGER,
			onHide() {},
			onSetView() {},
			onSetQuery() {}
		}
	}).body;
}

// Source and SSR checks prove the print structure, row order and event expression. They
// cannot prove browser pagination, generated PDF row completeness, or native WKWebView
// print-dialog behavior; those require a real browser/runtime delivery check.
test('if the component is read [then] exactly one balanced print block hides screen chrome and makes both views two columns, [else stop]', () => {
	const blocks = [...SOURCE.matchAll(/@media\s+print\s*\{/g)];
	assert.equal(blocks.length, 1, 'the component must have one print media block');
	const printCss = balancedBlock(SOURCE, blocks[0][0]);
	for (const selector of [
		'.hk-backdrop',
		'.hk-search',
		'.hk-tabs',
		'.hk-print',
		'.hk-close',
		'.hk-panel',
		'.hk-body',
		'.hk-grid',
		'.hk-list',
		'.hk-section',
		'.hk-row',
		'.hk-card'
	]) {
		assert.ok(printCss.includes(selector), `${selector} is not covered by print CSS`);
	}

	const backdrop = cssRuleBody(printCss, '.hk-backdrop {');
	assert.match(backdrop, /position:\s*static/);
	assert.match(backdrop, /display:\s*block/);
	assert.match(backdrop, /padding:\s*0/);
	assert.match(backdrop, /background:\s*transparent/);

	const hiddenChromeStart = printCss.indexOf('.hk-head,');
	const hiddenChromeOpen = printCss.indexOf('{', hiddenChromeStart);
	const hiddenChromeSelectors = printCss.slice(hiddenChromeStart, hiddenChromeOpen);
	for (const selector of [
		'.hk-head',
		'.hk-search',
		'.hk-tabs',
		'.hk-print',
		'.hk-close',
		'.hk-sr-only',
		'.hk-group'
	]) {
		assert.ok(
			hiddenChromeSelectors.includes(selector),
			`${selector} is not hidden with the print chrome`
		);
	}
	const hiddenChrome = cssRuleBody(printCss, '.hk-head,');
	assert.match(hiddenChrome, /display:\s*none\s*!important/);

	const containers = cssRuleBody(printCss, '.hk-panel,');
	assert.match(containers, /height:\s*auto/);
	assert.match(containers, /max-height:\s*none/);
	assert.match(containers, /overflow:\s*visible/);

	const columns = cssRuleBody(printCss, '.hk-grid,');
	assert.match(columns, /column-count:\s*2/);
	assert.match(columns, /column-gap:\s*6mm/);
	assert.match(cssRuleBody(printCss, '.hk-list {'), /column-count:\s*2/);

	const section = cssRuleBody(printCss, '.hk-section {');
	assert.match(section, /break-inside:\s*avoid/);
	assert.match(section, /page-break-inside:\s*avoid/);

	const rows = cssRuleBody(printCss, '.hk-card,');
	assert.match(rows, /grid-template-columns:\s*minmax\(0, 8rem\)\s+minmax\(0, 1fr\)/);
	assert.match(rows, /break-inside:\s*avoid/);
	assert.match(rows, /page-break-inside:\s*avoid/);

	const chord = cssRuleBody(printCss, '.hk-chord {');
	assert.match(chord, /white-space:\s*normal/);
	assert.match(chord, /overflow-wrap:\s*anywhere/);
	assert.match(chord, /word-break:\s*break-word/);
	assert.match(chord, /max-width:\s*100%/);

	const compiled = compile(SOURCE, { filename: COMPONENT, generate: 'client' });
	assert.equal((compiled.css?.code.match(/@media\s+print/g) ?? []).length, 1);
});

test('if the overlay is open [then] an accessible Print button is rendered in both views, and closed state renders no overlay, [else stop]', () => {
	for (const view of ['grid', 'list']) {
		const body = renderView(view);
		assert.match(body, /<button[^>]*class="hk-print[^\"]*"[^>]*>Print<\/button>/);
		assert.ok(
			body.indexOf('data-hotkeys-overlay-search') < body.indexOf('class="hk-print'),
			'search must remain first in the header tab order'
		);
		assert.ok(
			body.indexOf('hk-chord') < body.indexOf('hk-desc'),
			'printed rows must put the chord before the action'
		);
	}
	assert.doesNotMatch(renderView('grid', false), /class="hk-print"/);
});

test('if the Print button handler is extracted from the component [then] invoking it calls the stubbed window.print once, [else stop]', () => {
	const ast = parse(SOURCE);
	let printButton;
	function visit(node) {
		if (!node || typeof node !== 'object') return;
		if (node.type === 'Element' && node.name === 'button') {
			const classAttribute = node.attributes?.find(
				(attribute) => attribute.type === 'Attribute' && attribute.name === 'class'
			);
			const className = classAttribute?.value?.find((value) => value.type === 'Text')?.data;
			if (className === 'hk-print') printButton = node;
		}
		for (const value of Object.values(node)) {
			if (Array.isArray(value)) value.forEach(visit);
			else if (value && typeof value === 'object' && value.type) visit(value);
		}
	}
	visit(ast.html);
	assert.ok(printButton, 'missing Print button in parsed Svelte AST');
	const onclick = printButton.attributes.find(
		(attribute) => attribute.type === 'Attribute' && attribute.name === 'onclick'
	);
	const expression = onclick?.value?.find((value) => value.type === 'MustacheTag')?.expression;
	assert.equal(expression?.type, 'ArrowFunctionExpression');
	assert.equal(expression.body.type, 'CallExpression');
	assert.equal(expression.body.callee.object.name, 'window');
	assert.equal(expression.body.callee.property.name, 'print');
	const handler = SOURCE.slice(expression.start, expression.end);
	assert.equal(handler, '() => window.print()');

	let calls = 0;
	const printWindow = { print: () => (calls += 1) };
	const print = Function('window', `return (${handler});`)(printWindow);
	print();
	assert.equal(calls, 1);
});
