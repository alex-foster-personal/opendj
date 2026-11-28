// requirement: LINK-41
// [if] a Link surface declares a hex color, a drop shadow, a glow token or a font under 10 px [then] it is off the design system
// [if] LINK or JOIN is not an .rb-lit-button [then] its on state and disabled state drift from the shared rules
// [if] a Link label shows an env var name or a port [then] internals leak out of the titles
// [if] the Link tokens point at a Link-local hue [then] the skins cannot recolor Link
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { foldWraps } from './fold-wraps.mjs';
import { describe, test } from 'node:test';

const read = (path) => {
	const source = readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8');
	return path.endsWith('.svelte') ? foldWraps(source) : source;
};
const SURFACES = {
	panel: read('src/lib/components/rb/link/LinkB2bPanel.svelte'),
	topbarStatus: read('src/lib/components/rb/link/LinkTopBarStatus.svelte'),
	liveControl: read('src/lib/components/rb/link/LinkTopBarButton.svelte'),
	meter: read('src/lib/components/rb/link/LinkPhaseMeter.svelte'),
	turn: read('src/lib/components/rb/link/LinkTurnButton.svelte'),
	onAirTag: read('src/lib/components/rb/link/DeckOnAirTag.svelte'),
	nearby: read('src/lib/components/rb/link/B2bNearby.svelte'),
	requestPrompt: read('src/lib/components/rb/link/B2bRequestPrompt.svelte')
};
const THEME = read('src/lib/rb/theme.css');
// The FX button (.tb-icon) shares TopBarLiveButton but is not a Link surface.
const style = (src) => src.slice(src.indexOf('<style>')).replace(/\t\.tb-icon[^{]*\{[^}]*\}/g, '');
/** Visible copy only: titles, comments and {expressions} removed (repeated for nesting). */
function visibleCopy(src) {
	let out = markup(src)
		.replace(/title=(\{[^}]*\}|"[^"]*")/g, '')
		.replace(/<!--[\s\S]*?-->/g, '');
	for (let i = 0; i < 4; i += 1) out = out.replace(/\{[^{}]*\}/g, '');
	return out;
}
const markup = (src) => src.slice(src.indexOf('</script>'), src.indexOf('<style>'));

describe('LINK-41 Link surfaces stay on the design system', () => {
	for (const [name, src] of Object.entries(SURFACES)) {
		test(`${name}: no hex color, no shadow, no glow token, nothing under 10 px`, () => {
			const css = style(src);
			assert.ok(css.length > 20, `${name} has a style block`);
			assert.doesNotMatch(css, /#[0-9a-f]{3,8}\b/i, `${name} declares a hex color`);
			assert.doesNotMatch(css, /box-shadow:(?!\s*none)/, `${name} declares a box-shadow`);
			assert.doesNotMatch(
				css,
				/onair-glow|--rb-warn\b|--rb-text-muted|--rb-link-teal/,
				`${name} uses a removed or undeclared token`
			);
			for (const m of css.matchAll(/font-size:\s*([0-9.]+)px/g))
				assert.ok(Number(m[1]) >= 10, `${name} font-size ${m[1]}px`);
			test('Link tokens resolve to the fixed palette and ON AIR ink is declared', () => {
				const linkAt = THEME.indexOf('B2B Link (LINK-20..23)');
				const start = THEME.indexOf('.perf-root {', linkAt);
				const root = THEME.slice(start, THEME.indexOf('\n}', start));
				assert.match(root, /--rb-link-ok: var\(--rb-green\);/);
				assert.match(root, /--rb-link-beat: var\(--rb-accent\);/);
				assert.match(root, /--rb-link-onair: var\(--rb-red\);/);
				assert.match(root, /--rb-link-warn: var\(--rb-orange\);/);
				assert.match(root, /--rb-link-onair-ink: var\(--rb-on-red\);/);
				assert.match(root, /--rb-on-red: #ffffff;/);
				assert.doesNotMatch(THEME, /--rb-link-teal|--rb-link-onair-glow|#3fd6b4|#ff3b4e/);
			});
		});
	}
	test('B2B LINK is a .rb-lit-button with a .lit state; Leave Link is the Link-purple button on the Link tab', () => {
		assert.match(
			SURFACES.liveControl,
			/class="rb-lit-button link-btn live"[\s\S]*class:lit=\{linkLit\}/
		);
		// the maintainer, Sun 11 Oct 2026 (B2BNEAR-01): one leave per thing. Leave Link (purple) on the Link tab, shown while Link is on.
		assert.match(
			SURFACES.panel,
			/\{#if controls\.leaveLink\}\s*<button\s+type="button"\s+class="rb-lit-button leave"[\s\S]*?>Leave Link</
		);
		assert.doesNotMatch(markup(SURFACES.panel), />LEAVE</, 'one ambiguous LEAVE is back');
		assert.match(
			SURFACES.panel,
			/\.rb-lit-button\.leave\) \{[^}]*background: var\(--rb-link\);[^}]*color: var\(--rb-link-ink\);/
		);
	});
	test('panel labels and placeholders carry no env var or port (titles may)', () => {
		const labels = markup(SURFACES.panel).replace(/title=(\{[^}]*\}|"[^"]*")/g, '');
		assert.doesNotMatch(labels, /MDT_[A-Z_]+|127\.0\.0\.1|:\d{4,5}\b/);
		// Positive control: the internals are still reachable, in a title.
		assert.match(SURFACES.panel, /title="[^"]*MDT_B2B_PEER_TOKEN[^"]*"/);
	});
	test('panel voice: no second person, no exclamation in visible copy', () => {
		// The name box (M-70) speaks to the DJ in the mock's own words (mock v5 V3-2, approved by the maintainer): exempt, and pinned verbatim.
		assert.match(
			SURFACES.panel,
			/A human you link to will see this name, so your first name or something anonymous if preferred\./
		);
		const visible = visibleCopy(
			SURFACES.panel.replace(/<form class="namebox"[\s\S]*?<\/form>/, '')
		);
		assert.match(visible, />SESSION TEMPO</, 'positive control: visible copy was extracted');
		assert.doesNotMatch(visible, /\b[Yy]ou\b|!/);
	});
});
