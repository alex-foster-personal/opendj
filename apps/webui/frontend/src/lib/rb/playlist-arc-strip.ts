// Draw model for the playlist arc strip (issue #15734, parent #10413): the energy, BPM
// and dashed target polylines plus the tempo-drift readout, built from the pure arc
// helpers. PlaylistArcStrip.svelte only draws what this returns.

import {
	arcPolyline,
	playlistArcSeries,
	tempoDrift,
	type ArcRow,
	type TempoDrift
} from '$lib/rb/playlist-arc';

/** Energy and target share this fixed domain so the dashed target compares to the energy line. */
const ENERGY_DOMAIN = { min: 0, max: 10 };
const DRIFT_WINDOW = 5;

export interface ArcStripModel {
	positions: number;
	energyRuns: string[];
	bpmRuns: string[];
	/** Null when no row carries a target energy. */
	targetRuns: string[] | null;
	driftLabel: string | null;
}

export function formatDriftLabel(drift: TempoDrift | null, window = DRIFT_WINDOW): string | null {
	if (drift === null) return null;
	return `Largest drift over ${window} tracks: ${Math.round(Math.abs(drift.percent))}%`;
}

export function arcStripModel(
	rows: readonly ArcRow[],
	width: number,
	height: number
): ArcStripModel {
	const series = playlistArcSeries(rows);
	return {
		positions: rows.length,
		energyRuns: arcPolyline(series.energy, width, height, ENERGY_DOMAIN),
		bpmRuns: arcPolyline(series.bpm, width, height),
		targetRuns: series.target ? arcPolyline(series.target, width, height, ENERGY_DOMAIN) : null,
		driftLabel: formatDriftLabel(tempoDrift(rows, DRIFT_WINDOW))
	};
}
