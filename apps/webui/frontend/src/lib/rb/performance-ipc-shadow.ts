/**
 * Shadow deck clock-lock dispatch (issue #15198).
 *
 * Engine wire: `apps/audio-engine/src/protocol.rs` `shadow_start` / `shadow_stop`
 * (`deck` 5-8, `parent` 1-4, host `path` from validated bundle resolution). The IPC
 * field stays `parent_deck`; only the engine wire names it `parent`.
 */

import { AUDIO_ENGINE_PATH } from '$lib/audio-engine/client';
import { initRustMode, rustMode } from '$lib/audio-engine/rust-mode.svelte';
import { send } from '$lib/audio-engine/rust-link';
import { ALL_STEM_PARTS, RB_API_BASE, type StemPartName } from '$lib/rb/api-rb';
import { isLiveDeck, isShadowDeck, type DeckId, type ShadowDeckId } from '$lib/rb/deck-id';
import type {
	ShadowStartPerformanceCommand,
	ShadowStopPerformanceCommand
} from '$lib/rb/performance-ipc-types';

export type ShadowEngine = {
	shadowStart?: (shadow: ShadowDeckId, parent: DeckId, path: string) => Promise<void> | void;
	shadowStop?: (shadow: ShadowDeckId) => Promise<void> | void;
};

export type ShadowDispatchContext = {
	engine: object;
};

export type ShadowResolveDeps = {
	resolvePath?: (stableId: string, part: StemPartName) => Promise<string>;
};

async function defaultResolveShadowPartPath(stableId: string, part: StemPartName): Promise<string> {
	const res = await fetch(`${RB_API_BASE}${AUDIO_ENGINE_PATH}/shadow-part`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ stable_id: stableId, part })
	});
	if (!res.ok) {
		const body = (await res.json().catch(() => null)) as { detail?: string; error?: string } | null;
		const msg = body?.detail ?? body?.error ?? res.statusText;
		throw new Error(typeof msg === 'string' ? msg : `shadow-part resolve failed (${res.status})`);
	}
	const data = (await res.json()) as { path?: unknown };
	if (typeof data.path !== 'string' || data.path.trim() === '') {
		throw new Error('shadow-part resolve returned no path');
	}
	return data.path;
}

function assertShadowPair(shadowDeck: ShadowDeckId, parentDeck: DeckId): void {
	if (!isShadowDeck(shadowDeck)) {
		throw new RangeError(`shadow_deck must be a shadow slot 5..8; got ${shadowDeck}`);
	}
	if (!isLiveDeck(parentDeck)) {
		throw new RangeError(`parent_deck must be a live deck 1..4; got ${parentDeck}`);
	}
}

/** Engine wire shape for shadow_start; protocol.rs reads the parent deck as `parent`. */
export function shadowStartWire(shadowDeck: ShadowDeckId, parentDeck: DeckId, path: string) {
	return { type: 'shadow_start', deck: shadowDeck, parent: parentDeck, path } as const;
}

/** Engine wire shape for shadow_stop. */
export function shadowStopWire(shadowDeck: ShadowDeckId) {
	return { type: 'shadow_stop', deck: shadowDeck } as const;
}

export function parseManifestStemPart(value: unknown): StemPartName {
	if (typeof value !== 'string' || !(ALL_STEM_PARTS as readonly string[]).includes(value)) {
		throw new RangeError(`part must be one of ${ALL_STEM_PARTS.join(', ')}; got ${String(value)}`);
	}
	return value as StemPartName;
}

export async function runShadowStart(
	command: ShadowStartPerformanceCommand,
	ctx: ShadowDispatchContext,
	deps: ShadowResolveDeps = {}
): Promise<void> {
	assertShadowPair(command.shadow_deck, command.parent_deck);
	const part = parseManifestStemPart(command.part);
	// The resolver validates both the bundle and requested part server-side,
	// before this path sends an engine command. Keeping that validation at the
	// resolver avoids creating another browser stem-probe entry point.
	const resolvePath = deps.resolvePath ?? defaultResolveShadowPartPath;
	const path = await resolvePath(command.stable_id, part);
	initRustMode();
	if (rustMode.enabled) {
		await send(shadowStartWire(command.shadow_deck, command.parent_deck, path));
		return;
	}
	const engine = ctx.engine as ShadowEngine;
	if (typeof engine.shadowStart !== 'function') {
		throw new Error('shadow_start requires the Rust audio engine');
	}
	await engine.shadowStart(command.shadow_deck, command.parent_deck, path);
}

export async function runShadowStop(
	command: ShadowStopPerformanceCommand,
	ctx: ShadowDispatchContext
): Promise<void> {
	if (!isShadowDeck(command.shadow_deck)) {
		throw new RangeError(`shadow_deck must be a shadow slot 5..8; got ${command.shadow_deck}`);
	}
	initRustMode();
	if (rustMode.enabled) {
		await send(shadowStopWire(command.shadow_deck));
		return;
	}
	const engine = ctx.engine as ShadowEngine;
	if (typeof engine.shadowStop !== 'function') {
		throw new Error('shadow_stop requires the Rust audio engine');
	}
	await engine.shadowStop(command.shadow_deck);
}
