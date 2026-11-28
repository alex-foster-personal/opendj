/**
 * Bottom-left connectivity-dot hover copy. Bright = LIB / BE / FE from the
 * same LibraryHealthDot rows BrowserPanel already paints. Soft = Spotify /
 * Rekordbox / djay (light, non-blocking).
 *
 * HEALTH-16483: the hover word follows the dot's real state. Amber that is
 * starting up or retrying is "busy", never "off": the subject is answering
 * slowly, which is not offline. Amber with a fault the user can fix (broken
 * links) is "attention". Only red reads down, and only a soft dependency that
 * is not set up reads "not set up".
 */

import type { LibraryHealthDot } from './library-health-dots';

export const CONN_DOT_POLICY =
	'Nothing leaves this machine until you submit. Copy and paste tips stay on this device.';

export type SoftDotState = {
	id: string;
	label: string;
	up: boolean;
	detail: string;
};

export type BrightId = 'lib' | 'be' | 'fe';

export type ConnDotStatus = 'up' | 'busy' | 'attention' | 'down' | 'unknown' | 'off';

const STATUS_WORD: Record<ConnDotStatus, string> = {
	up: 'ok',
	busy: 'busy, retrying',
	attention: 'needs attention',
	down: 'not answering',
	unknown: 'unknown',
	off: 'not set up'
};

const BUSY_LEAD = 'Starting up or slow to answer, retrying; this is not offline.';
const UNKNOWN_LEAD = 'Could not be measured right now; this is not a verdict.';

export type ConnDotTip = {
	id: string;
	name: string;
	kind: 'soft' | 'bright';
	up: boolean;
	status: ConnDotStatus;
	/** The word the hover and the aria label show for `status`. */
	statusWord: string;
	meaning: string;
	/** Present when status is not healthy; copy-friendly agent prompts. */
	askAgent?: string[];
};

const BRIGHT: Record<
	BrightId,
	{ name: string; upMeaning: string; attentionMeaning: string; downMeaning: string; ask: string[] }
> = {
	lib: {
		name: 'LIB (library)',
		upMeaning: 'Library health is green: tracks expected on this machine resolve.',
		attentionMeaning: 'Library answers, but some tracks expected on this machine do not resolve.',
		downMeaning: 'Library health failed: the library could not be read.',
		ask: [
			'Ask agent: check GET /api/v1/health state_db.tracks and that private-path-redacted exists.',
			'Ask agent: run `just watch-servers-once` and report LIB/BE; confirm --data-dir / worktree is correct.',
			'Ask agent: if you recently re-decrypted, verify master.plain.db import into state.db ran.',
			'Ask agent: compare this worktree ports vs another stack stealing the library path.'
		]
	},
	be: {
		name: 'BE (backend API)',
		upMeaning: 'Backend online: FastAPI answered the liveness probe.',
		attentionMeaning: 'Backend answers with a problem.',
		downMeaning: 'Backend down: refused or no answer several times in a row.',
		ask: [
			'Ask agent: is anything listening on the API port? `just watch-servers-once` and read PEERS.',
			'Ask agent: tail the worktree API log for the last traceback.',
			'Ask agent: confirm uvicorn was started from this checkout, not a stale worktree.',
			'Ask agent: if health is slow but port open, treat as WARN not DIY restart unless authorized.'
		]
	},
	fe: {
		name: 'FE (frontend)',
		upMeaning: 'Frontend online: this origin answered the dev-server probe (or App UI mirrors BE).',
		attentionMeaning: 'Frontend answers with a problem.',
		downMeaning: 'Frontend down: this page origin stopped answering.',
		ask: [
			'Ask agent: is Vite up for this worktree? Check `just watch-servers-once`.',
			'Ask agent: confirm the browser URL host/port matches the running FE (wrong wt = red FE).',
			'Ask agent: look for Vite compile errors in the FE terminal.',
			'Ask agent: if only FE is red, leave BE alone; restart Vite only with parent approval.'
		]
	}
};

const SOFT_ASK: Record<string, string[]> = {
	spotify: [
		'Ask agent: is SPOTIFY_CLIENT_ID set (key present, not the value) and token cache non-empty?',
		'Ask agent: follow `private-path-redacted` without opening a browser mid-set.',
		'Ask agent: confirm TOKEN_CACHE_PATH exists and is not zero bytes; never paste tokens into chat.',
		'Ask agent: soft-off is non-blocking; only chase if Spotify source panel is needed now.'
	],
	rekordbox: [
		'Ask agent: does private-path-redacted exist and have size > 0?',
		'Ask agent: if missing, re-decrypt per docs; then refresh anlz-cache only if instructed.',
		'Ask agent: confirm DATA_DIR points at this repo data/, not another worktree.',
		'Ask agent: soft rekordbox-off does not red LIB/BE; library may still serve state.db.'
	],
	djay: [
		'Ask agent: does the djay working DB path exist on the engine (apps.shared.paths.DJAY_WORKING_DB)?',
		'Ask agent: soft djay-off is fine if you are not using djay history/pairings right now.',
		'Ask agent: check djay_db helpers for path resolution without dumping DB contents.',
		'Ask agent: never upload the djay DB in a bug report; only path presence + size.'
	]
};

const SOFT_MEANING_UP: Record<string, string> = {
	spotify: 'Spotify client id + local auth token cache present (soft; non-blocking).',
	rekordbox: 'Decrypted Rekordbox working DB on disk (soft; non-blocking).',
	djay: 'djay working DB on disk (soft; non-blocking).'
};

export function connStatusFromHealthState(state: LibraryHealthDot['state']): ConnDotStatus {
	switch (state) {
		case 'complete':
			return 'up';
		case 'loading':
		case 'waiting':
			return 'busy';
		case 'incomplete':
			return 'attention';
		case 'error':
			return 'down';
		case 'unavailable':
			return 'unknown';
		default: {
			const _exhaustive: never = state;
			throw new Error(`Unhandled health state: ${String(_exhaustive)}`);
		}
	}
}

function brightLead(id: BrightId, status: ConnDotStatus): string {
	const meta = BRIGHT[id];
	if (status === 'up') return meta.upMeaning;
	if (status === 'busy') return BUSY_LEAD;
	if (status === 'attention') return meta.attentionMeaning;
	if (status === 'down') return meta.downMeaning;
	if (status === 'unknown') return UNKNOWN_LEAD;
	return meta.downMeaning;
}

/** Spotify's connect phase as a reason the user can read; the bare phase word is not one. */
export function spotifySoftDetail(phase: string, detail: string | null): string {
	if (detail !== null && detail !== '') return detail;
	if (phase === 'idle') return 'Spotify account not connected (optional)';
	return `Spotify ${phase}`;
}

export function brightIdFromHealthDot(dot: LibraryHealthDot): BrightId | null {
	if (dot.label === 'Library health') return 'lib';
	if (dot.label === 'Backend') return 'be';
	if (dot.label === 'Frontend' || dot.label === 'App UI') return 'fe';
	return null;
}

/** Map the live health dot row into a conn tip without inventing parallel copy. */
export function connTipFromHealthDot(dot: LibraryHealthDot): ConnDotTip | null {
	const id = brightIdFromHealthDot(dot);
	if (id === null) return null;
	const meta = BRIGHT[id];
	const status = connStatusFromHealthState(dot.state);
	const up = status === 'up';
	const meaning = `${brightLead(id, status)} Live detail: ${dot.detail}`;
	const tip: ConnDotTip = {
		id,
		name: meta.name,
		kind: 'bright',
		up,
		status,
		statusWord: STATUS_WORD[status],
		meaning
	};
	if (!up) tip.askAgent = meta.ask;
	return tip;
}

export function softDotTip(dot: SoftDotState): ConnDotTip {
	const up = Boolean(dot.up);
	const id = String(dot.id || 'soft');
	const name = String(dot.label || id);
	const meaning = up
		? (SOFT_MEANING_UP[id] ?? `${name} soft dependency looks present.`)
		: `Not set up: ${dot.detail || 'missing or unknown'}. Optional, never blocks playing.`;
	const tip: ConnDotTip = {
		id,
		name: `${name} (soft)`,
		kind: 'soft',
		up,
		status: up ? 'up' : 'off',
		statusWord: STATUS_WORD[up ? 'up' : 'off'],
		meaning
	};
	if (!up) {
		tip.askAgent = SOFT_ASK[id] ?? [
			`Ask agent: inspect soft dependency "${id}" detail: ${dot.detail || 'unknown'}.`,
			'Ask agent: confirm this is expected; soft dots never block LIB/BE/FE.',
			'Ask agent: do not restart servers solely for a soft-off dot.'
		];
	}
	return tip;
}

export function brightDotTip(id: BrightId, up: boolean): ConnDotTip {
	const meta = BRIGHT[id];
	const tip: ConnDotTip = {
		id,
		name: meta.name,
		kind: 'bright',
		up,
		status: up ? 'up' : 'down',
		statusWord: STATUS_WORD[up ? 'up' : 'down'],
		meaning: up ? meta.upMeaning : meta.downMeaning
	};
	if (!up) tip.askAgent = meta.ask;
	return tip;
}

export function tipTitle(tip: ConnDotTip): string {
	const lines = [`${tip.name}: ${tip.statusWord.toUpperCase()}`, tip.meaning];
	if (tip.askAgent && tip.askAgent.length > 0) {
		lines.push('Ask an agent:');
		for (const a of tip.askAgent.slice(0, 4)) lines.push(`- ${a}`);
	}
	return lines.join('\n');
}

/** Flatten every visible tip for copy-all (clipboard only, no network). */
export function formatCopyAllTips(tips: readonly ConnDotTip[]): string {
	const blocks: string[] = [CONN_DOT_POLICY, ''];
	for (const tip of tips) {
		blocks.push(tipTitle(tip));
		blocks.push('');
	}
	return blocks.join('\n').trim() + '\n';
}

export function shouldShowAskAgent(tip: ConnDotTip): boolean {
	return (
		tip.status === 'down' ||
		tip.status === 'unknown' ||
		tip.status === 'off' ||
		tip.status === 'attention'
	);
}

export function anyBrightDown(libUp: boolean, beUp: boolean, feUp: boolean): boolean {
	return !(libUp && beUp && feUp);
}
