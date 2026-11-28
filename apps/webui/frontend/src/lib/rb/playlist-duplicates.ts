/*
 * LIBM-16878: a playlist can hold one recording several times (a re-rip, a
 * second import, a "6 - " energy-prefixed copy). Two rows are one recording
 * when their PLAY-16 song identity matches or they share a dedup cluster id;
 * groups merge transitively. A remix keeps its suffix, so it stays distinct,
 * and an untitled row only groups through a shared cluster.
 */
import { autoPlaySongIdentity } from './auto-play-chain';

export interface PlaylistDuplicateRow {
	stable_id: string;
	title: string | null | undefined;
	artist: string | null | undefined;
	duplicate_cluster?: string | null;
}

export interface PlaylistDuplicates {
	/** Rows beyond the first of each group. */
	count: number;
	/** Groups of 2+ rows, stable ids in playlist order; groups ordered by their first row. */
	groups: string[][];
}

export function playlistDuplicates(rows: readonly PlaylistDuplicateRow[]): PlaylistDuplicates {
	const parent = rows.map((_, i) => i);
	const find = (i: number): number => {
		while (parent[i] !== i) {
			parent[i] = parent[parent[i]];
			i = parent[i];
		}
		return i;
	};
	const union = (a: number, b: number): void => {
		const ra = find(a);
		const rb = find(b);
		if (ra === rb) return;
		if (ra < rb) parent[rb] = ra;
		else parent[ra] = rb;
	};
	const linkByKey = (firstByKey: Map<string, number>, key: string | null, i: number): void => {
		if (key === null) return;
		const first = firstByKey.get(key);
		if (first === undefined) firstByKey.set(key, i);
		else union(first, i);
	};

	const firstByIdentity = new Map<string, number>();
	const firstByCluster = new Map<string, number>();
	rows.forEach((row, i) => {
		linkByKey(firstByIdentity, autoPlaySongIdentity(row.title, row.artist), i);
		const cluster = typeof row.duplicate_cluster === 'string' ? row.duplicate_cluster.trim() : '';
		linkByKey(firstByCluster, cluster.length > 0 ? cluster : null, i);
	});

	const byRoot = new Map<number, string[]>();
	rows.forEach((row, i) => {
		const root = find(i);
		const group = byRoot.get(root);
		if (group === undefined) byRoot.set(root, [row.stable_id]);
		else group.push(row.stable_id);
	});
	const groups = [...byRoot.entries()]
		.sort(([a], [b]) => a - b)
		.map(([, ids]) => ids)
		.filter((ids) => ids.length > 1);
	const count = groups.reduce((sum, ids) => sum + ids.length - 1, 0);
	return { count, groups };
}
