import assert from 'node:assert/strict';
import { before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let structure;

function section(label, start_bar, family, uncertain) {
	return { label, start_bar, family, uncertain, confidence: 0.9 };
}

before(async () => {
	structure = await loadTypeScriptModule('src/lib/components/rb/browser/structure-column.ts');
});

describe('structure-column', () => {
	it('hides columns when segment display or library structure column is off', () => {
		assert.equal(
			structure.structureColumnVisible({
				show_sections: false,
				sections_library_structure_column: true,
				sections_uncertain: 'hide'
			}),
			false
		);
		assert.equal(
			structure.structureColumnVisible({
				show_sections: true,
				sections_library_structure_column: false,
				sections_uncertain: 'hide'
			}),
			false
		);
		assert.equal(
			structure.structureColumnVisible({
				show_sections: true,
				sections_library_structure_column: true,
				sections_uncertain: 'hide'
			}),
			true
		);
	});

	it('paints proportional blocks and hides uncertain sections when configured', () => {
		const summary = {
			sections: [section('Intro', 0, 'edge', false), section('Drop', 16, 'drop', true)],
			bars_to_first_drop: 16,
			source: 'own-fast'
		};
		const hidden = structure.structurePaintBlocks(summary, 'hide');
		assert.equal(hidden.length, 1);
		assert.equal(hidden[0].label, 'Intro');
		const faded = structure.structurePaintBlocks(summary, 'show_faded');
		assert.equal(faded.length, 2);
		assert.equal(faded[1].faded, true);
	});

	it('renders bars to drop with dash, title, and sort value', () => {
		const withDrop = structure.barsToFirstDropCell({
			sections: [section('Drop', 16, 'drop', false)],
			bars_to_first_drop: 16,
			source: 'own-fast'
		});
		assert.equal(withDrop.text, '16');
		assert.match(withDrop.title, /16 bars/);
		const empty = structure.barsToFirstDropCell(null);
		assert.equal(empty.text, '—');
		assert.equal(structure.barsToFirstDropSortValue({ structure_summary: undefined }), null);
		assert.equal(structure.barsToFirstDropSortValue({ structure_summary: null }), null);
		assert.equal(
			structure.barsToFirstDropSortValue({
				structure_summary: { sections: [], bars_to_first_drop: 8, source: 'own-fast' }
			}),
			8
		);
	});

	it('paints the wire family and one-based bar titles', () => {
		const blocks = structure.structurePaintBlocks(
			{
				sections: [section('Intro', 0, 'edge', false), section('Peak', 16, 'drop', false)],
				bars_to_first_drop: 16,
				source: 'own-fast'
			},
			'hide'
		);
		assert.equal(blocks[1].family, 'drop', 'if the wire family is ignored then broken');
		assert.equal(blocks[0].title, 'Bar 1: Intro', 'if start_bar 0 is not titled Bar 1 then broken');
		assert.equal(blocks[0].flexGrow, 16);
	});

	it('treats an omitted bars_to_first_drop as no drop', () => {
		const summary = { sections: [section('Intro', 0, 'edge', false)], source: 'own-fast' };
		const cell = structure.barsToFirstDropCell(summary);
		assert.equal(cell.text, '—', 'if an omitted drop does not show the dash then broken');
		assert.equal(cell.title, 'No drop section found');
		assert.equal(
			structure.barsToFirstDropSortValue({ structure_summary: summary }),
			null,
			'if an omitted drop sorts as undefined then broken'
		);
	});
});
