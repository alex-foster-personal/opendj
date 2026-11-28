import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

/**
 * The shared report page header (issue #15736) used by /library-wheel and /play-analytics.
 *
 * [if] the header drops the eyebrow, title, subtitle or controls snippet [then] the report head is incomplete - broken.
 * [if] an omitted eyebrow or subtitle still renders an empty element [then] the optional props are not optional - broken.
 * [if] controlMinWidth does not reach the control select, or the 150px default is lost [then] the control width drifts - broken.
 * [if] either page still defines its own .eyebrow or header rules, or skips the component [then] the clone is back - broken.
 */

const SRC = fileURLToPath(new URL('../../src/', import.meta.url));
const PAGES = ['routes/library-wheel/+page.svelte', 'routes/play-analytics/+page.svelte'];
const CONTROLS_HTML =
	'<label><span>Axis</span><select aria-label="Wheel axis"><option>x</option></select></label>';

let ssr;

before(async () => {
	ssr = await loadSvelteSsrModule(
		[
			"export { default as ReportPageHeader } from '$lib/components/ReportPageHeader.svelte';",
			"export { render } from 'svelte/server';",
			"export { createRawSnippet } from 'svelte';"
		].join('\n'),
		{ css: 'injected' }
	);
});

function renderHeader(props) {
	const controls = ssr.createRawSnippet(() => ({ render: () => CONTROLS_HTML }));
	return ssr.render(ssr.ReportPageHeader, { props: { controls, ...props } });
}

function headerSlice(body) {
	const start = body.indexOf('<header');
	const end = body.indexOf('</header>');
	assert.ok(start >= 0 && end > start, `expected a <header> element in ${body}`);
	return body.slice(start, end);
}

function styleBlock(source) {
	const match = source.match(/<style>([\s\S]*?)<\/style>/);
	return match ? match[1] : '';
}

describe('ReportPageHeader', () => {
	it('renders eyebrow, title, subtitle and the controls snippet inside one header', () => {
		const { body } = renderHeader({
			eyebrow: 'LIBRARY',
			title: 'Library wheel',
			subtitle: 'Sub text'
		});
		const header = headerSlice(body);
		assert.match(header, /^<header[^>]*class="admin-page-head report-page-header/);
		assert.match(header, /<p class="eyebrow[^"]*">LIBRARY<\/p>/);
		assert.match(header, /<h2[^>]*>Library wheel<\/h2>/);
		assert.match(header, /<p class="admin-lede subtitle[^"]*">Sub text<\/p>/);
		assert.ok(header.includes('aria-label="Wheel axis"'), 'controls snippet output missing');
	});

	it('omits the eyebrow and subtitle when they are not passed', () => {
		const { body } = renderHeader({ title: 'Play analytics' });
		assert.doesNotMatch(body, /class="eyebrow/);
		assert.doesNotMatch(body, /subtitle/);
		assert.match(body, /<h2[^>]*>Play analytics<\/h2>/);
	});

	it('sets the control select min-width from controlMinWidth, 150px by default', () => {
		const wide = renderHeader({ title: 'Library wheel', controlMinWidth: '170px' });
		assert.match(wide.body, /--report-control-min-width: 170px/);
		const plain = renderHeader({ title: 'Play analytics' });
		assert.match(plain.body, /--report-control-min-width: 150px/);
		assert.match(
			plain.head,
			/label select[^{]*\{[^}]*min-width:\s*var\(--report-control-min-width\)/
		);
	});
});

describe('report pages use the shared header', () => {
	for (const page of PAGES) {
		it(`${page} imports ReportPageHeader and drops the moved rules`, () => {
			const source = readFileSync(SRC + page, 'utf8');
			assert.ok(
				source.includes("import ReportPageHeader from '$lib/components/ReportPageHeader.svelte'")
			);
			assert.ok(source.includes('<ReportPageHeader'));
			const css = styleBlock(source);
			assert.doesNotMatch(css, /\.eyebrow\s*\{/);
			assert.doesNotMatch(css, /(^|\s)header\s*\{/m);
		});
	}

	it('library-wheel keeps its wider 170px control', () => {
		const source = readFileSync(SRC + PAGES[0], 'utf8');
		assert.ok(source.includes('controlMinWidth="170px"'));
	});
});
