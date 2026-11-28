/**
 * The status dots as an agent reads them (HEALTH-16486): every bottom-bar
 * dot's state, hover word and reason, published in the ui-mirror as
 * `status_dots`, so `GET /api/v1/state/ui-mirror` answers what the owner
 * sees without a screenshot. One module slot per writer: the strip, the
 * panel and the stem cache dot write, `ui-mirror.ts` reads.
 */

import type { ConnDotTip } from './conn-dot-tips';
import type { LibraryHealthDot } from './library-health-dots';

export type StatusDotMirrorRow = {
	id: string;
	label: string;
	state: string;
	word: string;
	detail: string;
};

export type StatusDotsMirror = {
	conn: StatusDotMirrorRow[];
	health: StatusDotMirrorRow[];
};

type HealthDotLike = { label: string; state: string; detail: string };

function connRow(tip: ConnDotTip): StatusDotMirrorRow {
	return {
		id: tip.id,
		label: tip.name,
		state: tip.status,
		word: tip.statusWord,
		detail: tip.meaning
	};
}

function healthRow(dot: HealthDotLike): StatusDotMirrorRow {
	return { id: dot.label, label: dot.label, state: dot.state, word: dot.state, detail: dot.detail };
}

let connSlot: StatusDotMirrorRow[] = [];
let healthSlot: StatusDotMirrorRow[] = [];
let stemCacheSlot: StatusDotMirrorRow | null = null;

/** ConnDotsStrip: its tips, soft then bright, in on-screen order. */
export function publishConnStatusDots(tips: readonly ConnDotTip[]): void {
	connSlot = tips.map(connRow);
}

/** BrowserPanel: the coverage row, in on-screen order. */
export function publishHealthStatusDots(dots: readonly LibraryHealthDot[]): void {
	healthSlot = dots.map(healthRow);
}

/** StemCacheHealthDot: the last dot of the coverage row. */
export function publishStemCacheStatusDot(dot: HealthDotLike): void {
	stemCacheSlot = healthRow(dot);
}

/** What the mirror publishes, copied so a reader cannot edit the slots. */
export function readStatusDotsMirror(): StatusDotsMirror {
	return {
		conn: connSlot.map((row) => ({ ...row })),
		health: [...healthSlot, ...(stemCacheSlot === null ? [] : [stemCacheSlot])].map((row) => ({
			...row
		}))
	};
}
