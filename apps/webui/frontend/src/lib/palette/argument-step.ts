/**
 * Inline argument-step state for the Cmd K v2 bar (issue #15827).
 *
 * Pure: no Svelte and no IPC. The bar enters this step when a palette
 * command with a non-empty args list is picked, fills the args with
 * parseArguments, and only then rebuilds and runs the command.
 */
import { parseArguments, type ParsedArguments } from './arguments';
import {
	PALETTE_REGISTRY,
	type PaletteArg,
	type PaletteBarRun,
	type PaletteContext,
	type PaletteDeck
} from './commands';

export type ArgumentStep = {
	paletteId: string;
	label: string;
	args: readonly PaletteArg[];
	/** The list query to put back in the input if the step is cancelled. */
	previousQuery: string;
};

export type ArgumentFieldState = ParsedArguments & {
	canRun: boolean;
	/** Names a missing argument, or the parser error, for the field. */
	fieldMessage: string | null;
};

export function enterArgumentStep(
	command: { paletteId?: string; label: string; args?: readonly PaletteArg[] },
	previousQuery: string
): ArgumentStep | null {
	const args = command.args;
	const paletteId = command.paletteId;
	if (args === undefined || args.length === 0 || paletteId === undefined) return null;
	return { paletteId, label: command.label, args, previousQuery };
}

export function argumentFieldState(step: ArgumentStep, text: string): ArgumentFieldState {
	const parsed = parseArguments(step.args, text);
	const fieldMessage =
		parsed.error !== null
			? parsed.error
			: parsed.missing.length > 0
				? `missing ${parsed.missing.join(', ')}`
				: null;
	return {
		...parsed,
		canRun: parsed.error === null && parsed.missing.length === 0,
		fieldMessage
	};
}

export function paletteRunFromArguments(
	paletteId: string,
	values: Record<string, string | number>,
	ctx: PaletteContext
): PaletteBarRun | string {
	const entry = PALETTE_REGISTRY.commands.find((command) => command.id === paletteId);
	if (entry === undefined || entry.run?.kind !== 'bar') {
		return 'that command cannot take arguments';
	}
	let deck: PaletteDeck | null = null;
	if (entry.args.some((arg) => arg.kind === 'deck')) {
		const id = values.deck;
		if (typeof id !== 'number') return 'missing deck';
		deck = ctx.decks.find((item) => item.id === id) ?? null;
		if (deck === null) return `deck ${id} is not in the bar`;
	}
	return entry.run.build(ctx, deck);
}
