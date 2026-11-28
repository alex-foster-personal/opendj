/**
 * Pure state for the installed-map bindings editor (#10080), modelled on the
 * rekordbox MIDI window table. NO runes and no HTTP here, so the table logic is
 * unit-testable without the component; the component only renders these rows
 * and saves the documents these functions return.
 *
 * Every edit returns a NEW document with the same `id` and leaves its input
 * alone, so a cancelled edit never leaks into the map the runtime holds.
 */

import type { BindingProvenance, InstalledMapDoc } from '$lib/rb/midi/installed-maps';
import type { DeviceMap, MidiSource } from '$lib/rb/midi/midi-types';

import { describeSource, friendlyLabel } from './midi-format';

type DocBinding = InstalledMapDoc['bindings'][number];

/** The optional binding switches shown as flags, in table order. */
const FLAG_KEYS = ['invert', 'relative', 'relativeCentered', 'relativeUnit', 'ccButton'] as const;

export interface ProvenanceChip {
	tier: BindingProvenance['tier'];
	verified: boolean;
	/** The tier, plus `unverified` when its numbers were never checked on hardware. */
	text: string;
}

export interface EditorRow {
	/** Index of the binding in the document, for delete and re-learn. */
	index: number;
	source: string;
	label: string;
	shift: boolean;
	flags: string[];
	chip: ProvenanceChip;
}

function _chip(provenance: BindingProvenance): ProvenanceChip {
	const text = provenance.verified ? provenance.tier : `${provenance.tier} unverified`;
	return { tier: provenance.tier, verified: provenance.verified, text };
}

/** One row per binding, sorted by channel then control id. */
export function editorRows(doc: InstalledMapDoc): EditorRow[] {
	return doc.bindings
		.map((binding, index) => ({ binding, index }))
		.sort(
			(a, b) =>
				a.binding.source.ch - b.binding.source.ch ||
				a.binding.source.id - b.binding.source.id ||
				a.index - b.index
		)
		.map(({ binding, index }) => ({
			index,
			source: describeSource(binding.source),
			label: friendlyLabel(binding.action),
			shift: binding.shift === true,
			flags: FLAG_KEYS.filter((key) => binding[key] === true),
			chip: _chip(binding.provenance)
		}));
}

/** Rows whose label or source text contains `query`, case-insensitively. */
export function filterRows(rows: readonly EditorRow[], query: string): EditorRow[] {
	const needle = query.trim().toLowerCase();
	if (needle === '') return [...rows];
	return rows.filter(
		(row) => row.label.toLowerCase().includes(needle) || row.source.toLowerCase().includes(needle)
	);
}

function _requireIndex(doc: InstalledMapDoc, index: number): void {
	if (!Number.isInteger(index) || index < 0 || index >= doc.bindings.length) {
		throw new RangeError(`map ${doc.id} has no binding ${index} (it has ${doc.bindings.length})`);
	}
}

/** A copy of `doc` without binding `index`. */
export function deleteBinding(doc: InstalledMapDoc, index: number): InstalledMapDoc {
	_requireIndex(doc, index);
	return { ...doc, bindings: doc.bindings.filter((_, i) => i !== index) };
}

/** A copy of `doc` whose binding `index` listens on `source`, re-learned from the device. */
export function replaceSource(
	doc: InstalledMapDoc,
	index: number,
	source: MidiSource
): InstalledMapDoc {
	_requireIndex(doc, index);
	const relearned: BindingProvenance = {
		tier: 'learned',
		cite: 'learned in the map editor',
		verified: true
	};
	return {
		...doc,
		bindings: doc.bindings.map((binding, i): DocBinding =>
			i === index ? { ...binding, source: { ...source }, provenance: relearned } : binding
		)
	};
}

/** An installed document copied from a built-in map, every entry marked as hand-copied. */
export function copyBuiltin(
	map: DeviceMap,
	target: { id: string; model: string }
): InstalledMapDoc {
	const provenance = (): BindingProvenance => ({
		tier: 'hand',
		cite: `copied from built-in ${map.vendor} map`,
		verified: true
	});
	return {
		schemaVersion: 1,
		id: target.id,
		vendor: map.vendor,
		model: target.model,
		nameMatch: map.nameMatch,
		bindings: map.bindings.map((binding) => ({ ...binding, provenance: provenance() })),
		leds: (map.leds ?? []).map((rule) => ({ ...rule, provenance: provenance() })),
		meters: (map.meters ?? []).map((meter) => ({ ...meter, provenance: provenance() })),
		init: (map.init ?? []).map((message) => ({ message: [...message], provenance: provenance() }))
	};
}
