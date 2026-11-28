/**
 * Library structure column (STRUCTUI P1, issue #15210): paint model and sort
 * values from the GET /api/v1/library/structure summary wire (STRUCTUI-16242).
 */
import type { SectionFamily } from '$lib/components/rb/wave/section-palette';
import type { LibraryStructureSummary } from '$lib/rb/api-rb';

export interface StructureColumnPrefs {
	show_sections: boolean;
	sections_library_structure_column: boolean;
	sections_uncertain: 'hide' | 'show_faded';
}

export function structureColumnVisible(prefs: StructureColumnPrefs): boolean {
	return prefs.show_sections && prefs.sections_library_structure_column;
}

export interface StructurePaintBlock {
	label: string;
	title: string;
	family: SectionFamily;
	flexGrow: number;
	faded: boolean;
}

/** Project visible segment blocks for one row's structure cell. */
export function structurePaintBlocks(
	summary: LibraryStructureSummary | null | undefined,
	sectionsUncertain: 'hide' | 'show_faded'
): StructurePaintBlock[] {
	if (summary === null || summary === undefined || summary.sections.length === 0) return [];
	const segs = [...summary.sections].sort((a, b) => a.start_bar - b.start_bar);
	const visible = segs.filter((s) => !(s.uncertain && sectionsUncertain === 'hide'));
	if (visible.length === 0) return [];
	const spans: number[] = [];
	for (let i = 0; i < visible.length; i++) {
		const nextBar = visible[i + 1]?.start_bar;
		spans.push(Math.max(1, (nextBar ?? visible[i].start_bar + 4) - visible[i].start_bar));
	}
	return visible.map((seg, i) => {
		const family = seg.family;
		const uncertain = seg.uncertain === true;
		const faded = uncertain && sectionsUncertain === 'show_faded';
		const suffix = faded ? ' ?' : '';
		return {
			label: seg.label,
			title: `Bar ${seg.start_bar + 1}: ${seg.label}${suffix}`,
			family,
			flexGrow: spans[i] ?? 1,
			faded
		};
	});
}

export function barsToFirstDropCell(summary: LibraryStructureSummary | null | undefined): {
	text: string;
	title: string;
} {
	if (summary === undefined) {
		return { text: '—', title: 'Structure not loaded yet' };
	}
	if (summary === null) {
		return { text: '—', title: 'No own-fast structure for this track' };
	}
	if (summary.bars_to_first_drop === null || summary.bars_to_first_drop === undefined) {
		const reason = summary.sections.length === 0 ? 'No clear structure' : 'No drop section found';
		return { text: '—', title: reason };
	}
	const n = summary.bars_to_first_drop;
	return {
		text: String(n),
		title: `${n} bar${n === 1 ? '' : 's'} from the start of the track to the first drop`
	};
}

/** Comparable sort value; null sorts last in both directions. */
export function barsToFirstDropSortValue(row: {
	structure_summary?: LibraryStructureSummary | null;
}): number | null {
	const summary = row.structure_summary;
	if (summary === undefined || summary === null) return null;
	return summary.bars_to_first_drop ?? null;
}
