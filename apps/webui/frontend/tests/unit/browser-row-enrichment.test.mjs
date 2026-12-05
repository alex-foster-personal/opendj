/**
 * Issue #15394 (part 2 of #11178): library rows show proposed title-fix
 * metadata in orange and approved metadata as primary text with a green tick.
 *
 * The listing (part 1, #15393) carries `enrichment = {state, fields}` on a row
 * with a live proposal. The row mapper flattens it; the table styles the title
 * and artist cells from it; row approve / reject find the pending proposal by
 * stable id and patch the row from the confirmed decision.
 *
 * TrackTable has no mount infra in node, so its bindings are asserted on the
 * source (as track-table-cell-clip.test.mjs does); the rendered behaviour is
 * the EnrichmentProposedAndApproved contract story.
 *
 * Requirement: META-17176.
 *
 * Regression lines:
 * - if a proposed or approved enrichment does not decode then the row loses its styling
 * - if a row without enrichment decodes to anything but undefined then every row reads as proposed
 * - if a malformed enrichment decodes to a guessed state then a broken backend goes unnoticed
 * - if the row lookup matches a non-pending proposal or another stable id then approve acts on the wrong track
 * - if approve does not flip proposed to approved, or reject does not clear it, then the row keeps stale styling
 * - if the title or artist cell drops its enrichment classes or the tick then the states cannot be seen
 * - if the orange falls below 4.5:1 on any skin's row background then proposed text is unreadable
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const read = (p) => readFileSync(fileURLToPath(new URL(`../../${p}`, import.meta.url)), 'utf8');

let wire;
let titleFix;
before(async () => {
	wire = await loadTypeScriptModule('src/lib/components/rb/browser/browser-row-wire.ts');
	titleFix = await loadTypeScriptModule('src/routes/admin/title-fix-api.ts');
});

const FIELDS = { proposed_title: 'A (Original Mix)', proposed_artist: 'B', tags: ['original-mix'] };

/** A minimal listing item that rowFromListWire accepts. */
function listItem(over = {}) {
	return {
		stable_id: 'sid-1',
		title: 'A',
		artist: 'B',
		file_exists: true,
		file_availability: 'present',
		energy: null,
		energy_source: null,
		energy_reason: '',
		preview_b64: null,
		preview_max: null,
		vocals: { status: 'not_analyzed' },
		stems: { status: 'none' },
		has_rb_mapping: false,
		artwork_available: false,
		artwork_status: 'no_image_path',
		...over
	};
}

describe('enrichment decode', () => {
	it('decodes proposed and approved onto the row', () => {
		for (const state of ['proposed', 'approved']) {
			const row = wire.rowFromListWire(listItem({ enrichment: { state, fields: FIELDS } }), 0);
			assert.deepEqual(row.enrichment, { state, ...FIELDS });
		}
	});

	it('leaves enrichment undefined when the listing carries none or null', () => {
		assert.equal(wire.rowFromListWire(listItem(), 0).enrichment, undefined);
		assert.equal(wire.rowFromListWire(listItem({ enrichment: null }), 0).enrichment, undefined);
	});

	it('throws on a malformed enrichment instead of guessing a state', () => {
		assert.throws(() => wire.decodeEnrichment({ state: 'pending', fields: FIELDS }), /malformed/);
		assert.throws(() => wire.decodeEnrichment({ state: 'proposed' }), /malformed/);
		assert.throws(
			() => wire.decodeEnrichment({ state: 'proposed', fields: { ...FIELDS, tags: [1] } }),
			/malformed/
		);
	});
});

describe('row proposal decision', () => {
	it('finds only the pending proposal for the row', () => {
		const items = [
			{ proposal_id: 'p0', stable_id: 'sid-1', state: 'rejected' },
			{ proposal_id: 'p1', stable_id: 'sid-2', state: 'pending' },
			{ proposal_id: 'p2', stable_id: 'sid-1', state: 'pending' }
		];
		assert.equal(titleFix.findPendingProposalId(items, 'sid-1'), 'p2');
		assert.equal(titleFix.findPendingProposalId(items, 'sid-9'), null);
	});

	it('apply flips proposed to approved; reject clears the styling', () => {
		const row = wire.rowFromListWire(
			listItem({ enrichment: { state: 'proposed', fields: FIELDS } }),
			0
		);
		const approved = wire.rowAfterProposalDecision(row, 'apply');
		assert.equal(approved.enrichment.state, 'approved');
		assert.equal(approved.enrichment.proposed_title, FIELDS.proposed_title);
		assert.equal(row.enrichment.state, 'proposed', 'the input row is not mutated');
		assert.equal(wire.rowAfterProposalDecision(row, 'reject').enrichment, undefined);
		assert.throws(() => wire.rowAfterProposalDecision({ ...row, enrichment: undefined }, 'apply'));
	});
});

describe('TrackTable enrichment bindings', () => {
	const table = read('src/lib/components/rb/browser/TrackTable.svelte');
	const cellOpen = (cls) => {
		const at = table.indexOf(`class="${cls}"`);
		assert.ok(at > 0, `${cls} cell present`);
		return table.slice(at, table.indexOf('>', table.indexOf('data-enrichment', at)));
	};

	for (const cls of ['c-title', 'c-artist']) {
		it(`${cls} carries the proposed and approved classes`, () => {
			const open = cellOpen(cls);
			assert.match(open, /class:enrich-proposed=\{row\.enrichment\?\.state === 'proposed'\}/);
			assert.match(open, /class:enrich-approved=\{row\.enrichment\?\.state === 'approved'\}/);
		});
	}

	it('approved rows render a tick; proposed rows render approve and reject', () => {
		assert.match(table, /data-testid="enrichment-tick"/);
		assert.match(table, /decideEnrichment\(row, 'apply'\)/);
		assert.match(table, /decideEnrichment\(row, 'reject'\)/);
	});

	it('proposed text uses the theme orange, approved the primary text, the tick green', () => {
		assert.match(table, /td\.enrich-proposed[^{]*\{\s*color: var\(--rb-orange\)/);
		assert.match(table, /td\.enrich-approved[^{]*\{\s*color: var\(--rb-text\)/);
		assert.match(table, /\.enrich-tick \{[^}]*color: var\(--rb-green\)/);
	});
});

// ----- contrast: --rb-orange on --rb-bg in every skin -------------------------

function luminance(hex) {
	const n = hex.replace('#', '');
	const [r, g, b] = [0, 2, 4].map((i) => parseInt(n.slice(i, i + 2), 16) / 255);
	const lin = (c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
	return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

function contrast(a, b) {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
	return (hi + 0.05) / (lo + 0.05);
}

describe('proposed orange contrast', () => {
	it('reaches 4.5:1 on the row background in every skin', () => {
		const theme = read('src/lib/rb/theme.css');
		const blocks = theme.split(/\n(?=[^\s].*\{\s*$)/m);
		let checked = 0;
		for (const block of blocks) {
			const bg = block.match(/--rb-bg:\s*(#[0-9a-fA-F]{6})/);
			const orange = block.match(/--rb-orange:\s*(#[0-9a-fA-F]{6})/);
			if (bg === null || orange === null) continue;
			const ratio = contrast(orange[1], bg[1]);
			assert.ok(ratio >= 4.5, `${orange[1]} on ${bg[1]} is ${ratio.toFixed(2)}:1`);
			checked += 1;
		}
		assert.ok(checked >= 4, `expected every skin checked, got ${checked}`);
	});
});
