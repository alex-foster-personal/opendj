import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// UX-FLOAT-15676 (owner, Mon 16 Nov 2026): "explainers for items in modals should appear
// outside of those modals". Pure geometry for ControlExplainer and the hover layer.

const geo = await loadTypeScriptModule('src/lib/ui/clamp-to-viewport.ts');
const viewport = { width: 1280, height: 800 };
const size = { width: 240, height: 120 };

function overlaps(box, s, r) {
	return (
		box.x < r.left + r.width &&
		box.x + s.width > r.left &&
		box.y < r.top + r.height &&
		box.y + s.height > r.top
	);
}

test('if an explainer for a control in a centred modal is drawn over the modal then the rule is broken', () => {
	const modal = { left: 280, top: 100, width: 720, height: 600 };
	const trigger = { left: 900, top: 300, width: 20, height: 20 };
	const box = geo.placeOutsideModal({ trigger, modal, size, viewport });
	assert.equal(box.side, 'right');
	assert.equal(box.y, 300, 'beside the modal at the control height');
	assert.ok(!overlaps(box, size, modal));
	assert.ok(box.x + size.width <= viewport.width - 8, 'inside the window');
});

test('if there is no room beside a modal and the explainer is not put below it then the rule is broken', () => {
	const modal = { left: 40, top: 60, width: 1200, height: 500 };
	const trigger = { left: 600, top: 300, width: 20, height: 20 };
	const box = geo.placeOutsideModal({ trigger, modal, size, viewport });
	assert.equal(box.side, 'below');
	assert.ok(box.y >= 560 + 8);
	assert.ok(!overlaps(box, size, modal));
});

test('if a window-filling modal leaves no room and the explainer is not placed beside its trigger then the fallback is broken', () => {
	const modal = { left: 0, top: 0, width: 1280, height: 800 };
	const trigger = { left: 600, top: 300, width: 20, height: 20 };
	const box = geo.placeOutsideModal({ trigger, modal, size, viewport });
	assert.equal(box.side, 'fallback');
	assert.equal(box.x, 628);
});

test('if the modal lookup ignores the sampler opt-in attribute, aria-modal or an open dialog then a modal is missed', () => {
	assert.match(geo.EXPLAINER_MODAL_SELECTOR, /\[data-explainer-modal\]/);
	assert.match(geo.EXPLAINER_MODAL_SELECTOR, /\[aria-modal="true"\]/);
	assert.match(geo.EXPLAINER_MODAL_SELECTOR, /dialog\[open\]/);
	const rect = { left: 1, top: 2, width: 3, height: 4 };
	const fake = {
		closest: (sel) =>
			sel === geo.EXPLAINER_MODAL_SELECTOR ? { getBoundingClientRect: () => rect } : null
	};
	assert.deepEqual(geo.explainerModalRect(fake), rect);
	assert.equal(geo.explainerModalRect({ closest: () => null }), null);
});
