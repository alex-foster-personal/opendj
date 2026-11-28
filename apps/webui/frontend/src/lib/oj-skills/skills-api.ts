/**
 * OJ-SKILLS: the skill store's routes, the same ones `opendj oj skills ...` and OJ's tools use.
 * Every call throws on a non-2xx answer except a save's 409, which comes back as a conflict
 * carrying the engine's current row so the editor can show both versions.
 */
import { API_BASE } from '$lib/api/base';

export const SKILLS_PATH = '/api/v1/assistant/skills';

export type SkillSource = 'user' | 'builtin' | 'user_override';

export interface SkillLint {
	level: 'info' | 'warning' | 'error';
	code: string;
	message: string;
}

export interface SkillRow {
	name: string;
	description: string;
	source: SkillSource;
	files: string[];
	uses: string[];
	used_by: string[];
	lint: SkillLint[];
	updated_at: string | null;
	last_used_at: string | null;
	use_count: number;
}

export interface SkillDetail extends SkillRow {
	body: string;
	raw: string;
}

export interface SkillList {
	skills: SkillRow[];
	index_chars: number;
	index_cap: number;
}

export interface SkillVersion {
	version: number;
	saved_at: string;
	by: 'user' | 'oj';
	chars: number;
}

export type SaveAnswer = { ok: true; row: SkillRow } | { ok: false; conflict: SkillDetail };

const JSON_HEADERS = { 'Content-Type': 'application/json' };

/** Errors arrive as `{detail: {code, message, lint}}` (or a FastAPI string detail). */
type ErrorDetail = { code?: string; message?: string; current?: SkillDetail } | string;

/** The engine's own words when it has them, so a failed save says why. */
async function failure(response: Response, what: string): Promise<Error> {
	let words = '';
	try {
		const detail = ((await response.json()) as { detail?: ErrorDetail }).detail;
		if (typeof detail === 'string') words = `: ${detail}`;
		else if (detail?.message) words = `: ${detail.message}`;
	} catch {
		words = '';
	}
	return new Error(`${what} answered ${response.status}${words}`);
}

async function answer<T>(response: Response, what: string): Promise<T> {
	if (!response.ok) throw await failure(response, what);
	return (await response.json()) as T;
}

const skillUrl = (name: string, tail = ''): string =>
	`${API_BASE}${SKILLS_PATH}/${encodeURIComponent(name)}${tail}`;

const fileUrl = (name: string, path: string): string =>
	skillUrl(name, `/files/${path.split('/').map(encodeURIComponent).join('/')}`);

export async function listSkills(signal: AbortSignal | null = null): Promise<SkillList> {
	return answer<SkillList>(await fetch(`${API_BASE}${SKILLS_PATH}`, { signal }), 'list skills');
}

export async function getSkill(
	name: string,
	signal: AbortSignal | null = null
): Promise<SkillDetail> {
	return answer<SkillDetail>(await fetch(skillUrl(name), { signal }), `read skill ${name}`);
}

export async function saveSkill(
	name: string,
	fields: { description: string; body: string; expected_updated_at?: string | null }
): Promise<SaveAnswer> {
	const response = await fetch(skillUrl(name), {
		method: 'PUT',
		headers: JSON_HEADERS,
		body: JSON.stringify(fields)
	});
	if (response.status === 409) {
		const detail = ((await response.clone().json()) as { detail?: ErrorDetail }).detail;
		// 409 also means "name taken" or "built in"; only a stale save carries the current row.
		if (typeof detail === 'object' && detail?.current)
			return { ok: false, conflict: detail.current };
		throw await failure(response, `save skill ${name}`);
	}
	return { ok: true, row: await answer<SkillRow>(response, `save skill ${name}`) };
}

export async function lintSkill(
	fields: { name: string; description: string; body: string },
	signal: AbortSignal | null = null
): Promise<SkillLint[]> {
	const response = await fetch(`${API_BASE}${SKILLS_PATH}/lint`, {
		method: 'POST',
		headers: JSON_HEADERS,
		body: JSON.stringify(fields),
		signal
	});
	return (await answer<{ lint: SkillLint[] }>(response, 'lint skill')).lint;
}

export interface DeleteAnswer {
	deleted: string;
	trashed_as: string | null;
	source_after: SkillSource | null;
}

export async function deleteSkill(name: string): Promise<DeleteAnswer> {
	return answer<DeleteAnswer>(
		await fetch(skillUrl(name), { method: 'DELETE' }),
		`delete skill ${name}`
	);
}

export async function renameSkill(name: string, to: string): Promise<unknown> {
	const response = await fetch(skillUrl(name, '/rename'), {
		method: 'POST',
		headers: JSON_HEADERS,
		body: JSON.stringify({ to })
	});
	return answer<unknown>(response, `rename skill ${name}`);
}

export const SKILL_MD = 'SKILL.md';

/** Saved versions of one file of the skill, newest first. */
export async function skillHistory(name: string, file: string = SKILL_MD): Promise<SkillVersion[]> {
	const url = skillUrl(name, `/history?file=${encodeURIComponent(file)}`);
	return answer<SkillVersion[]>(await fetch(url), `history of ${name}/${file}`);
}

/** With a version: save that earlier version again. With null: bring a deleted skill back from trash. */
export async function restoreSkill(
	name: string,
	version: number | null,
	file: string = SKILL_MD
): Promise<unknown> {
	const response = await fetch(skillUrl(name, '/restore'), {
		method: 'POST',
		headers: JSON_HEADERS,
		body: JSON.stringify({ version, file })
	});
	return answer<unknown>(
		response,
		version === null ? `bring back ${name}` : `restore ${name} version ${version}`
	);
}

export async function readSkillFile(name: string, path: string): Promise<string> {
	return (await answer<{ text: string }>(await fetch(fileUrl(name, path)), `read ${path}`)).text;
}

export async function saveSkillFile(name: string, path: string, text: string): Promise<void> {
	const response = await fetch(fileUrl(name, path), {
		method: 'PUT',
		headers: JSON_HEADERS,
		body: JSON.stringify({ text })
	});
	await answer<unknown>(response, `save ${path}`);
}
