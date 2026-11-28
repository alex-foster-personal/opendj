/**
 * Taste variants on the performance bus (issue #10057): `set_variant {id, value}` and the query
 * mirror's `variants` object, so an agent or a rating script flips a variant exactly as the
 * developer-only settings row does (epic #10045). The registry is `settings/variant-setting.ts`;
 * the pick persists through `setVariant` in prefs, which the settings row also calls.
 *
 * Sound families (`variant_fx_*`, `variant_sndcol_*`: NOISE, pitch FX, stutter FX) are Web Audio
 * kernels, so while the Rust engine plays a pick is still stored as a preference and the mirror
 * marks it `active: false` with the engine that would play it. Animation families
 * (`variant_anim_*`) draw on the page and are always active.
 */
import '../settings/variant-families';
import { VARIANT_REGISTRY } from '../settings/variant-setting';

export interface SetVariantCommand {
	type: 'set_variant';
	id: string;
	value: string;
}

/** One variant as the mirror reports it. */
export interface VariantView {
	value: string;
	default: string;
	options: string[];
	/** Whether the engine that plays this variant is the one running now. */
	active: boolean;
	/** What plays it: the Web Audio engine (sound families) or the page itself (animation families). */
	engine: 'webaudio' | 'page';
}

/** The engine that plays variant `id`, from its family. */
export function variantEngine(id: string): VariantView['engine'] {
	return id.startsWith('variant_anim_') ? 'page' : 'webaudio';
}

/** Validate a `set_variant` wire record; an unknown id or a value outside its options is refused naming both. */
export function parseSetVariantCommand(record: Record<string, unknown>): SetVariantCommand {
	for (const key of Object.keys(record)) {
		if (key !== 'type' && key !== 'id' && key !== 'value')
			throw new TypeError(`set_variant has unexpected field ${key}`);
	}
	const { id, value } = record;
	if (typeof id !== 'string' || typeof value !== 'string')
		throw new TypeError('set_variant needs a string id and a string value');
	const def = VARIANT_REGISTRY.find((entry) => entry.id === id);
	if (def === undefined) {
		const known = VARIANT_REGISTRY.map((entry) => entry.id).join(', ') || '(none)';
		throw new RangeError(
			`set_variant: unknown variant ${id} (value ${value}); registered: ${known}`
		);
	}
	const options = def.variants.map((variant) => variant.value);
	if (!options.includes(value))
		throw new RangeError(
			`set_variant: variant ${id} has no value ${value}; options: ${options.join('|')}`
		);
	return { type: 'set_variant', id, value };
}

/** Every registered variant's current value, default and options, and whether its engine is running. */
export function variantsView(
	readVariant: (id: string) => string,
	rustEngine: boolean
): Record<string, VariantView> {
	return Object.fromEntries(
		VARIANT_REGISTRY.map((def) => [
			def.id,
			{
				value: readVariant(def.id),
				default: def.defaultValue,
				options: def.variants.map((variant) => variant.value),
				active: variantEngine(def.id) === 'page' || !rustEngine,
				engine: variantEngine(def.id)
			}
		])
	);
}
