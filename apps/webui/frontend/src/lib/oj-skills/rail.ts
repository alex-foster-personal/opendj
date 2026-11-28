/**
 * OJ-SKILLS skill list rail: when it shows, what it lists, and how keys move through it.
 * Pure, so the edge-reveal rule and the hierarchy are unit tested with no browser.
 *
 * It shows when the pointer comes within EDGE_PX of the window's left edge, on Cmd+backslash,
 * or when pinned; once shown it stays while the pointer is over it, and hides when the pointer
 * leaves it (unpinned, not toggled on by the key).
 */
import type { SkillRow } from './skills-api';

export const RAIL_EDGE_PX = 12;
export const RAIL_WIDTH_PX = 240;
export const SKILL_FILE = 'SKILL.md';

export interface RailReveal {
	pinned: boolean;
	/** Cmd+backslash turned it on. */
	keyed: boolean;
	/** Pointer x in the window, null when the pointer is outside it. */
	pointerX: number | null;
	/** It is on screen now (so the pointer over it keeps it). */
	shown: boolean;
}

export function railShows(r: RailReveal): boolean {
	if (r.pinned || r.keyed) return true;
	if (r.pointerX === null) return false;
	if (r.pointerX <= RAIL_EDGE_PX) return true;
	return r.shown && r.pointerX <= RAIL_WIDTH_PX;
}

export type RailRow =
	| { kind: 'group'; key: string; label: string; count: number }
	| { kind: 'skill'; key: string; skill: SkillRow; open: boolean }
	| { kind: 'file'; key: string; skill: string; path: string }
	| { kind: 'uses'; key: string; skill: string; count: number; open: boolean }
	| { kind: 'link'; key: string; skill: string; target: string; known: boolean };

export const isYours = (skill: SkillRow): boolean => skill.source !== 'builtin';

export function skillMatches(skill: SkillRow, filter: string): boolean {
	const q = filter.trim().toLowerCase();
	return q === '' || skill.name.includes(q) || skill.description.toLowerCase().includes(q);
}

/** The rows in screen order. `open` holds the keys of expanded skill and uses rows. */
export function railRows(skills: SkillRow[], filter: string, open: ReadonlySet<string>): RailRow[] {
	const known = new Set(skills.map((s) => s.name));
	const shown = skills.filter((s) => skillMatches(s, filter));
	const rows: RailRow[] = [];
	const groups: [string, SkillRow[]][] = [
		['Yours', shown.filter(isYours)],
		['Built in', shown.filter((s) => !isYours(s))]
	];
	for (const [label, members] of groups) {
		rows.push({ kind: 'group', key: `group:${label}`, label, count: members.length });
		for (const skill of [...members].sort((a, b) => a.name.localeCompare(b.name))) {
			const key = `skill:${skill.name}`;
			const skillOpen = open.has(key) || filter.trim() !== '';
			rows.push({ kind: 'skill', key, skill, open: skillOpen });
			if (!skillOpen) continue;
			for (const path of skill.files.filter((f) => f !== SKILL_FILE))
				rows.push({ kind: 'file', key: `file:${skill.name}/${path}`, skill: skill.name, path });
			if (skill.uses.length === 0) continue;
			const usesKey = `uses:${skill.name}`;
			const usesOpen = open.has(usesKey);
			rows.push({
				kind: 'uses',
				key: usesKey,
				skill: skill.name,
				count: skill.uses.length,
				open: usesOpen
			});
			if (usesOpen)
				for (const target of skill.uses)
					rows.push({
						kind: 'link',
						key: `link:${skill.name}>${target}`,
						skill: skill.name,
						target,
						known: known.has(target)
					});
		}
	}
	return rows;
}

/** A lint dot's colour: the worst level the skill carries. */
export function lintLevel(skill: SkillRow): 'clean' | 'info' | 'warning' | 'error' {
	if (skill.lint.some((l) => l.level === 'error')) return 'error';
	if (skill.lint.some((l) => l.level === 'warning')) return 'warning';
	if (skill.lint.length > 0) return 'info';
	return 'clean';
}

/** Arrow keys move over every row but group headings. */
export function stepRow(rows: RailRow[], current: number, step: 1 | -1): number {
	for (let i = current + step; i >= 0 && i < rows.length; i += step)
		if (rows[i].kind !== 'group') return i;
	return current;
}
