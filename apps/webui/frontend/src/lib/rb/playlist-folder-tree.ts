// Issue #15623 (R-FOLD-1, R-SET-1): the folder, sub-list and set tree, pure.
// Turns the flat library playlist nodes plus the organization rows of
// GET /api/v1/playlist-tree/organization into nested nodes. No fetch here: the
// sidebar wiring child of #15601 draws what this returns.
import type { PlaylistNode } from './library-types';

/** One row of GET /api/v1/playlist-tree/organization (the fields read here). */
export interface PlaylistOrgRow {
	playlist_id: string;
	parent_id: string | null;
	kind: 'folder' | 'playlist' | 'set';
	set_status?: string | null;
	sort_index?: number | null;
}

/** A tree node: a set row carries `set: true` and its status. */
export interface FolderTreeNode extends PlaylistNode {
	set?: true;
	set_status?: string | null;
	children: FolderTreeNode[];
}

/** The label of a folder's own list (its master), never "All Tracks". */
export const FOLDER_ALL_LABEL = 'All';

/** True when walking up from `id` reaches the root without a missing parent or a loop. */
function reachesRoot(id: string, org: Map<string, PlaylistOrgRow>, known: Set<string>): boolean {
	const seen = new Set<string>([id]);
	let parent = org.get(id)?.parent_id ?? null;
	while (parent !== null) {
		if (seen.has(parent) || !known.has(parent)) return false;
		seen.add(parent);
		parent = org.get(parent)?.parent_id ?? null;
	}
	return true;
}

/** Nest `nodes` (flat, in tree order) by their organization rows. A folder's
 * children are its "All" (the folder's own tracks, holding the sets made from
 * it), then its sub-lists by `sort_index` then tree order. A set sits one
 * indent deeper under the list that is its parent. A row whose parent is
 * missing, or whose parent chain loops, stays at the root. */
export function buildFolderTree(
	nodes: readonly PlaylistNode[],
	orgRows: readonly PlaylistOrgRow[]
): FolderTreeNode[] {
	const org = new Map(orgRows.map((row) => [row.playlist_id, row]));
	const known = new Set(nodes.map((node) => node.playlist_id));
	const treeIndex = new Map(nodes.map((node, index) => [node.playlist_id, index]));
	const placed = new Map<string, string>();
	for (const node of nodes) {
		const parent = org.get(node.playlist_id)?.parent_id ?? null;
		if (parent !== null && reachesRoot(node.playlist_id, org, known))
			placed.set(node.playlist_id, parent);
	}
	const childrenOf = new Map<string, PlaylistNode[]>();
	for (const node of nodes) {
		const parent = placed.get(node.playlist_id);
		if (parent !== undefined) childrenOf.set(parent, [...(childrenOf.get(parent) ?? []), node]);
	}
	const bySortThenTree = (a: PlaylistNode, b: PlaylistNode): number => {
		const sa = org.get(a.playlist_id)?.sort_index ?? Number.POSITIVE_INFINITY;
		const sb = org.get(b.playlist_id)?.sort_index ?? Number.POSITIVE_INFINITY;
		if (sa !== sb) return sa < sb ? -1 : 1;
		return (treeIndex.get(a.playlist_id) ?? 0) - (treeIndex.get(b.playlist_id) ?? 0);
	};
	const isSet = (node: PlaylistNode): boolean => org.get(node.playlist_id)?.kind === 'set';

	function build(node: PlaylistNode): FolderTreeNode {
		const row = org.get(node.playlist_id);
		const kids = [...(childrenOf.get(node.playlist_id) ?? [])].sort(bySortThenTree);
		const sets = kids.filter(isSet).map(build);
		if (row?.kind === 'folder') {
			const all: FolderTreeNode = {
				...node,
				name: FOLDER_ALL_LABEL,
				kind: 'playlist',
				children: sets
			};
			const sublists = kids.filter((kid) => !isSet(kid)).map(build);
			return { ...node, kind: 'folder', children: [all, ...sublists] };
		}
		const built: FolderTreeNode = {
			...node,
			children: [...kids.filter((kid) => !isSet(kid)).map(build), ...sets]
		};
		if (row?.kind === 'set') {
			built.set = true;
			built.set_status = row.set_status ?? null;
		}
		return built;
	}

	return nodes.filter((node) => !placed.has(node.playlist_id)).map(build);
}

/** One drawn sidebar row: the node, its indent and a key unique in the tree
 * (a folder and its All share a playlist id, so the key is the id path). */
export interface FolderTreeRow<T extends PlaylistNode = PlaylistNode> {
	node: T;
	depth: number;
	key: string;
}

/** Issue #15626: the rows the sidebar draws, top to bottom. A folder's
 * children show only while `isFolderOpen` says so; a list's sets always show
 * under it. With no organization rows every node is a root row, so this is
 * the flat tree in the same order. */
export function visibleFolderRows<T extends PlaylistNode>(
	nodes: readonly T[],
	isFolderOpen: (folderId: string) => boolean
): FolderTreeRow<T>[] {
	const out: FolderTreeRow<T>[] = [];
	const walk = (list: readonly T[], depth: number, prefix: string): void => {
		for (const node of list) {
			const key = prefix === '' ? node.playlist_id : `${prefix}/${node.playlist_id}`;
			out.push({ node, depth, key });
			const folder = node.kind === 'folder';
			if (folder && !isFolderOpen(node.playlist_id)) continue;
			walk(node.children as T[], depth + 1, key);
		}
	};
	walk(nodes, 0, '');
	return out;
}
