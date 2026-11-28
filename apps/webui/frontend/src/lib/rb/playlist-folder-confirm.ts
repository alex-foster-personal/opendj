// Issue #15616 (R-FOLD-4, R-FOLD-5): the words of the folder confirms, pure.
// The sidebar wiring child of #15601 opens these; the track table hookup for
// the remove-from-All confirm comes after it.

export interface ConfirmText {
	title: string;
	body: string;
	confirm: string;
}

const count = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`;

/** R-FOLD-5: deleting a list or folder says how many tracks it holds, that no
 * track leaves the collection, and which sub-lists and sets go with it. */
export function deleteListConfirm(args: {
	name: string;
	trackCount: number;
	childCount: number;
	setNames: readonly string[];
}): ConfirmText {
	const lines = [
		`"${args.name}" holds ${count(args.trackCount, 'track', 'tracks')}. The tracks stay in your collection.`
	];
	if (args.childCount > 0) {
		lines.push(`Its ${count(args.childCount, 'sub-list is', 'sub-lists are')} deleted too.`);
	}
	if (args.setNames.length > 0) {
		const names = args.setNames.map((name) => `"${name}"`).join(', ');
		lines.push(
			`${args.setNames.length === 1 ? 'The set' : 'The sets'} ${names} ${args.setNames.length === 1 ? 'is' : 'are'} deleted too.`
		);
	}
	return { title: `Delete "${args.name}"?`, body: lines.join(' '), confirm: 'Delete' };
}

/** R-FOLD-4: removing a track from a folder's All also takes it out of the
 * sub-lists that hold it; the confirm says how many. */
export function removeFromAllConfirm(args: {
	trackTitle: string;
	sublistCount: number;
}): ConfirmText {
	const body =
		args.sublistCount > 0
			? `"${args.trackTitle}" also leaves ${count(args.sublistCount, 'sub-list', 'sub-lists')} in this folder.`
			: `No sub-list in this folder holds "${args.trackTitle}".`;
	return { title: `Remove "${args.trackTitle}" from All?`, body, confirm: 'Remove' };
}
