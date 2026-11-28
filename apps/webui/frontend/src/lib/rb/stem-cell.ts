/**
 * Library Stems column facts (issue #14910): a row's stems are either a local
 * bundle on this machine, ready in the cloud stem index only, or neither.
 * The cell badge, the "has stems" filter and the minor-issue square all read
 * this one module so they cannot disagree.
 *
 * Structural types only, so this adds no importer to api-rb.ts (the quality
 * gate's frontend.max_fan_in module).
 */

export type RemoteStemStatus = 'ready' | 'not-run' | 'unknown';

/** The two row facts the Stems column reads. `stems` null = not loaded yet. */
export interface StemCellFacts {
	stems: { status: string } | null;
	remote_stem_status?: RemoteStemStatus | undefined;
}

/** local = a ready local bundle; cloud = ready in the cloud index only; none = neither. */
export type StemCellKind = 'local' | 'cloud' | 'none';

export type StemsFilter = 'any' | 'has-stems' | 'no-stems';

/** Which badge the Stems cell shows: a ready local bundle wins, cloud only when there is none. */
export function stemCellKind(row: StemCellFacts): StemCellKind {
	if (row.stems?.status === 'ready') return 'local';
	// stems null means the local scan has not answered yet: wait for it rather
	// than flash a cloud badge that turns local a moment later.
	if (row.stems !== null && row.remote_stem_status === 'ready') return 'cloud';
	return 'none';
}

/** True when the row has stems anywhere: a ready local bundle or a ready cloud copy. */
export function rowHasStems(row: StemCellFacts): boolean {
	return stemCellKind(row) !== 'none';
}

/** The "has stems" / "no stems" library filter; cloud-only rows count as having stems. */
export function matchesStemsFilter(row: StemCellFacts, filter: StemsFilter): boolean {
	if (filter === 'any') return true;
	return filter === 'has-stems' ? rowHasStems(row) : !rowHasStems(row);
}

export const CLOUD_STEMS_HEADING = 'STEMS in cloud';
export const CLOUD_STEMS_LABEL = 'stems ready in the cloud, no local stem bundle on this machine';
export const CLOUD_STEMS_BULLETS: readonly string[] = [
	'Status: ready in the cloud',
	'Local: no stem bundle on this machine'
];

/** The library row tooltip for a cloud-only stems row, so the "has stems" filter names it as cloud. */
export const CLOUD_STEMS_ROW_TITLE =
	'Stems in the cloud only: no local stem bundle on this machine yet.';
