/**
 * Parse typed palette command arguments from the text after the command name
 * (issue #15826). Pure: no Svelte, no IPC, no bar wiring.
 *
 * Tokens are matched to `args` in order. A missing token is named in
 * `missing` and is not invented. An invalid token is named in `error` and
 * is left out of `values`.
 */
import type { PaletteArg } from './commands';

/** Powers of two from 1/32 through 32, the legal beat-jump lengths. */
export const BEAT_POWERS: readonly number[] = [
	1 / 32,
	1 / 16,
	1 / 8,
	1 / 4,
	1 / 2,
	1,
	2,
	4,
	8,
	16,
	32
];

const BEAT_TOKENS: ReadonlyMap<string, number> = new Map(
	BEAT_POWERS.flatMap((value) => {
		const entries: [string, number][] = [[String(value), value]];
		if (value < 1) {
			const denom = Math.round(1 / value);
			entries.push([`1/${denom}`, value]);
		}
		return entries;
	})
);

export type ParsedArguments = {
	values: Record<string, string | number>;
	missing: string[];
	error: string | null;
};

function argName(arg: PaletteArg): string {
	return arg.kind === 'value' ? arg.name : arg.kind;
}

function parseDeck(token: string): number | null {
	const match = /^(?:d)?([1-4])$/i.exec(token);
	return match === null ? null : Number(match[1]);
}

function parseCueSlot(token: string): number | null {
	const match = /^([1-8])$/.exec(token);
	return match === null ? null : Number(match[1]);
}

function parseBeats(token: string): number | null {
	return BEAT_TOKENS.get(token) ?? null;
}

function parseValue(
	arg: Extract<PaletteArg, { kind: 'value' }>,
	token: string
): string | number | null {
	if (arg.options !== undefined) {
		return arg.options.includes(token) ? token : null;
	}
	const number = Number(token);
	if (!Number.isFinite(number)) return null;
	if (arg.min !== undefined && number < arg.min) return null;
	if (arg.max !== undefined && number > arg.max) return null;
	return number;
}

function parseToken(
	arg: PaletteArg,
	token: string
): { ok: true; value: string | number } | { ok: false; error: string } {
	if (arg.kind === 'deck') {
		const value = parseDeck(token);
		if (value === null) return { ok: false, error: `deck must be d1-d4 or 1-4, got ${token}` };
		return { ok: true, value };
	}
	if (arg.kind === 'cue_slot') {
		const value = parseCueSlot(token);
		if (value === null) return { ok: false, error: `cue_slot must be 1-8, got ${token}` };
		return { ok: true, value };
	}
	if (arg.kind === 'beats') {
		const value = parseBeats(token);
		if (value === null) {
			return { ok: false, error: `beats is not a power of two from 1/32 to 32, got ${token}` };
		}
		return { ok: true, value };
	}
	const value = parseValue(arg, token);
	if (value === null) {
		if (arg.options !== undefined) {
			return {
				ok: false,
				error: `${arg.name} must be one of ${arg.options.join(', ')}, got ${token}`
			};
		}
		const bounds = [
			arg.min !== undefined ? `min ${arg.min}` : null,
			arg.max !== undefined ? `max ${arg.max}` : null
		]
			.filter(Boolean)
			.join(', ');
		return {
			ok: false,
			error: `${arg.name} must be a number${bounds ? ` (${bounds})` : ''}, got ${token}`
		};
	}
	return { ok: true, value };
}

export function parseArguments(args: readonly PaletteArg[], text: string): ParsedArguments {
	const tokens = text.trim() === '' ? [] : text.trim().split(/\s+/);
	const values: Record<string, string | number> = {};
	const missing: string[] = [];
	let index = 0;
	for (const arg of args) {
		const name = argName(arg);
		if (index >= tokens.length) {
			missing.push(name);
			continue;
		}
		const parsed = parseToken(arg, tokens[index]);
		if (!parsed.ok) {
			return { values, missing, error: parsed.error };
		}
		values[name] = parsed.value;
		index += 1;
	}
	return { values, missing, error: null };
}
