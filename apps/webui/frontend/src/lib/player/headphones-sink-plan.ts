/**
 * Pure sink-selection planners extracted from headphones.ts so that file's
 * cyclomatic complexity can drop without changing behaviour or the public API
 * (issue #16891). No Svelte, no graph, no AudioContext: these only decide
 * whether a setSinkId should run.
 */

/** Skip the setSinkId dance when the live sink is selected again (OUT-change lag). */
export function sinkSelectIsNoop(currentId: string | null, nextId: string, live: boolean): boolean {
	if (typeof nextId !== 'string' || nextId.trim() === '') {
		throw new TypeError('next sink id must be a non-empty string');
	}
	if (typeof live !== 'boolean') throw new TypeError('sink live flag must be boolean');
	if (currentId !== null && typeof currentId !== 'string') {
		throw new TypeError('current sink id must be a string or null');
	}
	return live && currentId === nextId;
}

export function cueOutputChangePlan(args: {
	currentCueId: string | null;
	nextCueId: string;
	currentActive: boolean;
}): { skip: boolean; applyMixBeforePlay: boolean; pinMasterInParallel: boolean } {
	if (sinkSelectIsNoop(args.currentCueId, args.nextCueId, args.currentActive)) {
		return { skip: true, applyMixBeforePlay: false, pinMasterInParallel: false };
	}
	return { skip: false, applyMixBeforePlay: true, pinMasterInParallel: true };
}

/** P0: the MAIN speaker line cannot be interrupted. Unplug, dead battery,
 * power-back-on, OS-default change, or devicechange of CUE never re-calls
 * AudioContext.setSinkId on a still-present pinned MASTER. */
export type PinnedSinkReapplyPlan = {
	applyMaster: boolean;
	applyCue: boolean;
	clearCue: boolean;
	restoreCue: boolean;
	applyBooth: boolean;
	clearBooth: boolean;
	restoreBooth: boolean;
	keepTwoOutputs: boolean;
};

export function pinnedSinkReapplyPlan(args: {
	previousMasterId: string | null;
	nextMasterId: string | null;
	previousCueId: string | null;
	nextCueId: string | null;
	rememberedCueId: string | null;
	cueClearedByOperator: boolean;
	previousBoothId?: string | null;
	nextBoothId?: string | null;
	rememberedBoothId?: string | null;
	boothClearedByOperator?: boolean;
	outputs: readonly { id: string }[];
}): PinnedSinkReapplyPlan {
	if (args.previousMasterId !== null && typeof args.previousMasterId !== 'string') {
		throw new TypeError('previous master id must be a string or null');
	}
	if (args.nextMasterId !== null && typeof args.nextMasterId !== 'string') {
		throw new TypeError('next master id must be a string or null');
	}
	if (args.previousCueId !== null && typeof args.previousCueId !== 'string') {
		throw new TypeError('previous cue id must be a string or null');
	}
	if (args.nextCueId !== null && typeof args.nextCueId !== 'string') {
		throw new TypeError('next cue id must be a string or null');
	}
	if (args.rememberedCueId !== null && typeof args.rememberedCueId !== 'string') {
		throw new TypeError('remembered cue id must be a string or null');
	}
	if (typeof args.cueClearedByOperator !== 'boolean') {
		throw new TypeError('cueClearedByOperator must be boolean');
	}
	const previousBoothId = args.previousBoothId ?? null;
	const nextBoothId = args.nextBoothId ?? null;
	const rememberedBoothId = args.rememberedBoothId ?? null;
	const boothClearedByOperator = args.boothClearedByOperator ?? false;
	for (const [name, value] of [
		['previous booth id', previousBoothId],
		['next booth id', nextBoothId],
		['remembered booth id', rememberedBoothId]
	] as const) {
		if (value !== null && typeof value !== 'string')
			throw new TypeError(`${name} must be a string or null`);
	}
	if (typeof boothClearedByOperator !== 'boolean')
		throw new TypeError('boothClearedByOperator must be boolean');
	const applyMaster = args.nextMasterId !== null && args.nextMasterId !== args.previousMasterId;
	const rememberedPresent =
		args.rememberedCueId !== null &&
		args.outputs.some((output) => output.id === args.rememberedCueId);
	const cue = args.cueClearedByOperator
		? { applyCue: false, clearCue: false, restoreCue: false, keepTwoOutputs: false }
		: args.previousCueId !== null && args.nextCueId === null
			? { applyCue: false, clearCue: true, restoreCue: false, keepTwoOutputs: true }
			: args.previousCueId === null && args.nextCueId === null && rememberedPresent
				? { applyCue: true, clearCue: false, restoreCue: true, keepTwoOutputs: true }
				: args.nextCueId !== null && args.nextCueId !== args.previousCueId
					? { applyCue: true, clearCue: false, restoreCue: false, keepTwoOutputs: true }
					: {
							applyCue: false,
							clearCue: false,
							restoreCue: false,
							keepTwoOutputs: args.nextCueId !== null
						};
	const rememberedBoothPresent =
		rememberedBoothId !== null && args.outputs.some((output) => output.id === rememberedBoothId);
	const booth = boothClearedByOperator
		? { applyBooth: false, clearBooth: false, restoreBooth: false }
		: previousBoothId !== null && nextBoothId === null
			? { applyBooth: false, clearBooth: true, restoreBooth: false }
			: previousBoothId === null && nextBoothId === null && rememberedBoothPresent
				? { applyBooth: true, clearBooth: false, restoreBooth: true }
				: nextBoothId !== null && nextBoothId !== previousBoothId
					? { applyBooth: true, clearBooth: false, restoreBooth: false }
					: { applyBooth: false, clearBooth: false, restoreBooth: false };
	return { applyMaster, ...cue, ...booth };
}
