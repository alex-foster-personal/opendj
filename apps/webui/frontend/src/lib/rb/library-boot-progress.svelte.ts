/**
 * Where the boot library index walk stands (#15949), so the library header can say the
 * list is still incomplete. `library-boot-hydration.ts` sets `walking` when the walk
 * starts, `done` when the index lands and `failed` when it rejects; a route with no
 * All Tracks pane leaves it `idle`.
 */

export type LibraryBootPhase = 'idle' | 'walking' | 'done' | 'failed';

export const libraryBootProgress = $state<{ phase: LibraryBootPhase }>({ phase: 'idle' });

export function setLibraryBootPhase(phase: LibraryBootPhase): void {
	libraryBootProgress.phase = phase;
}

/** The loading note's render condition: only while the index walk is in flight. */
export function showsLibraryLoadingNote(phase: LibraryBootPhase): boolean {
	return phase === 'walking';
}
