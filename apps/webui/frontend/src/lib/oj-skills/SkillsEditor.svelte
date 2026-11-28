<script lang="ts">
	/**
	 * OJ-SKILLS editor: one component for both the pop-out window (/oj/skills) and the wide sheet.
	 * Name and "Use when" fields are the front matter (never shown as text), lint chips from the
	 * engine's one lint function, the body in OverType, autosave with an honest line, the 409
	 * choice, history and restore, and New, Duplicate, Rename, Delete, Reset to built-in. The
	 * skill list rail shows from the left edge (rail.ts).
	 */
	import { onMount } from 'svelte';
	import MarkdownBody from './MarkdownBody.svelte';
	import SkillRail from './SkillRail.svelte';
	import { autosaveLine, createAutosave, type Autosave, type AutosaveStatus } from './autosave';
	import { RAIL_WIDTH_PX, railShows } from './rail';
	import { SKILLS_CHANNEL, takePendingSkill } from './open-editor';
	import {
		deleteSkill,
		getSkill,
		lintSkill,
		listSkills,
		readSkillFile,
		renameSkill,
		restoreSkill,
		saveSkill,
		saveSkillFile,
		skillHistory,
		SKILL_MD,
		type SkillDetail,
		type SkillLint,
		type SkillRow,
		type SkillVersion
	} from './skills-api';

	let {
		initial = null,
		surface,
		onclose,
		onpopout,
		ongrab
	}: {
		initial?: string | null;
		surface: 'window' | 'sheet';
		onclose?: () => void;
		onpopout?: (name: string | null) => void;
		/** The sheet moves when its header is dragged (not from a button or field). */
		ongrab?: (event: PointerEvent) => void;
	} = $props();

	const DESCRIPTION_MAX = 160;
	const LINT_DELAY_MS = 300;
	const PIN_KEY = 'opendj.oj-skills.rail-pinned';

	let skills = $state<SkillRow[]>([]);
	let current = $state<string | null>(null);
	let currentFile = $state<string | null>(null);
	let source = $state<SkillRow['source'] | null>(null);
	let isNew = $state(false);
	let name = $state('');
	let description = $state('');
	let body = $state('');
	let lint = $state<SkillLint[]>([]);
	let status = $state<AutosaveStatus<SkillDetail>>({ kind: 'saved' });
	let problem = $state<string | null>(null);
	let notice = $state<{ text: string; undo?: () => Promise<void> } | null>(null);
	let history = $state<SkillVersion[] | null>(null);
	let pinned = $state(false);
	let keyed = $state(false);
	let railShown = $state(false);
	let pointerX: number | null = null;
	let root = $state<HTMLDivElement | null>(null);
	let nameInput = $state<HTMLInputElement | null>(null);
	let autosave: Autosave<SkillDetail> | null = null;
	let lintTimer: ReturnType<typeof setTimeout> | null = null;
	let lintAbort: AbortController | null = null;

	const conflict = $derived(status.kind === 'conflict' ? status.theirs : null);
	const lineCount = $derived(body === '' ? 0 : body.split('\n').length);
	const editingFile = $derived(currentFile !== null);

	//----- loading

	async function refreshList(): Promise<void> {
		skills = (await listSkills()).skills;
	}

	function startAutosave(draft: { description: string; body: string }, at: string | null): void {
		autosave?.dispose();
		autosave = createAutosave<SkillDetail>(draft, at, {
			save: async (d, expected) => {
				if (current === null && !isNew) return { ok: false, error: 'no skill open' };
				if (currentFile !== null && current !== null) {
					await saveSkillFile(current, currentFile, d.body);
					return { ok: true, updatedAt: null };
				}
				const target = isNew ? name.trim() : current!;
				if (target === '') return { ok: false, error: 'give the skill a name first' };
				const answer = await saveSkill(target, {
					description: d.description,
					body: d.body,
					expected_updated_at: isNew ? null : expected
				});
				if (!answer.ok) return { ok: false, conflict: answer.conflict };
				if (isNew) {
					isNew = false;
					current = answer.row.name;
				}
				source = answer.row.source;
				lint = answer.row.lint;
				void refreshList();
				return { ok: true, updatedAt: answer.row.updated_at };
			},
			onStatus: (s) => (status = s)
		});
	}

	async function open(target: string, file: string | null = null): Promise<void> {
		await autosave?.flush();
		problem = null;
		history = null;
		try {
			const detail = await getSkill(target);
			current = detail.name;
			source = detail.source;
			isNew = false;
			name = detail.name;
			if (file === null) {
				currentFile = null;
				description = detail.description;
				body = detail.body;
				lint = detail.lint;
				startAutosave({ description, body }, detail.updated_at);
			} else {
				currentFile = file;
				description = '';
				body = await readSkillFile(target, file);
				lint = [];
				startAutosave({ description, body }, null);
			}
		} catch (error) {
			problem = error instanceof Error ? error.message : String(error);
		}
	}

	//----- editing

	function edited(): void {
		autosave?.edit({ description, body });
		if (!editingFile) scheduleLint();
	}

	function scheduleLint(): void {
		if (lintTimer) clearTimeout(lintTimer);
		lintTimer = setTimeout(() => {
			lintAbort?.abort();
			lintAbort = new AbortController();
			const fields = { name: name.trim() || 'new-skill', description, body };
			lintSkill(fields, lintAbort.signal)
				.then((next) => (lint = next))
				.catch((error: unknown) => {
					if ((error as Error).name !== 'AbortError') problem = `Lint: ${(error as Error).message}`;
				});
		}, LINT_DELAY_MS);
	}

	async function commitName(): Promise<void> {
		const next = name.trim();
		if (isNew) {
			if (next !== '') edited();
			return;
		}
		if (current === null || next === current) return;
		try {
			await autosave?.flush();
			await renameSkill(current, next);
			await refreshList();
			await open(next);
			notice = { text: `Renamed to ${next}; links in your other skills now point at it.` };
		} catch (error) {
			problem = `Not renamed: ${(error as Error).message}`;
			name = current;
		}
	}

	async function newSkill(): Promise<void> {
		await autosave?.flush();
		current = null;
		currentFile = null;
		source = null;
		isNew = true;
		name = '';
		description = 'Use when ';
		body = '';
		lint = [];
		history = null;
		startAutosave({ description: '', body: '' }, null);
		nameInput?.focus();
	}

	async function duplicate(): Promise<void> {
		if (current === null) return;
		const taken = new Set(skills.map((s) => s.name));
		let copy = `${current}-copy`;
		for (let n = 2; taken.has(copy); n += 1) copy = `${current}-copy-${n}`;
		try {
			await autosave?.flush();
			const answer = await saveSkill(copy, { description, body });
			if (!answer.ok) throw new Error(`${copy} already exists`);
			await refreshList();
			await open(copy);
		} catch (error) {
			problem = `Not duplicated: ${(error as Error).message}`;
		}
	}

	async function remove(): Promise<void> {
		if (current === null) return;
		const gone = current;
		const wasOverride = source === 'user_override';
		try {
			autosave?.dispose();
			await deleteSkill(gone);
			await refreshList();
			const undo = () => bringBack(gone);
			if (wasOverride) {
				await open(gone);
				notice = { text: `Reset ${gone} to the built-in version.`, undo };
			} else {
				current = null;
				name = description = body = '';
				notice = { text: `Deleted ${gone} (kept in the skills trash).`, undo };
			}
		} catch (error) {
			problem = `Not deleted: ${(error as Error).message}`;
		}
	}

	async function bringBack(gone: string): Promise<void> {
		await restoreSkill(gone, null);
		notice = null;
		await refreshList();
		await open(gone);
	}

	async function showHistory(): Promise<void> {
		if (current === null) return;
		try {
			history = history === null ? await skillHistory(current, currentFile ?? SKILL_MD) : null;
		} catch (error) {
			problem = `History: ${(error as Error).message}`;
		}
	}

	async function restore(version: number): Promise<void> {
		if (current === null) return;
		try {
			await autosave?.flush();
			await restoreSkill(current, version, currentFile ?? SKILL_MD);
			await open(current, currentFile);
			notice = { text: `Restored version ${version}. The text before it is in the history too.` };
		} catch (error) {
			problem = `Not restored: ${(error as Error).message}`;
		}
	}

	function keepTheirs(theirs: SkillDetail): void {
		description = theirs.description;
		body = theirs.body;
		lint = theirs.lint;
		autosave?.reset({ description, body }, theirs.updated_at);
	}

	//----- rail and keys

	function revealRail(): void {
		railShown = railShows({ pinned, keyed, pointerX, shown: railShown });
	}

	function onpointer(event: PointerEvent): void {
		pointerX = root ? event.clientX - root.getBoundingClientRect().left : null;
		revealRail();
	}

	function togglePin(): void {
		pinned = !pinned;
		localStorage.setItem(PIN_KEY, pinned ? '1' : '0');
		revealRail();
	}

	function onkey(event: KeyboardEvent): void {
		const mod = event.metaKey || event.ctrlKey;
		if (mod && event.key === '\\') {
			event.preventDefault();
			keyed = !keyed;
			revealRail();
		} else if (mod && event.key.toLowerCase() === 's') {
			event.preventDefault();
			void autosave?.flush();
		} else if (event.key === 'Escape') {
			if (history !== null) history = null;
			else if (keyed) {
				keyed = false;
				revealRail();
			} else onclose?.();
		}
	}

	function when(iso: string): string {
		const d = new Date(iso);
		return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
	}

	onMount(() => {
		pinned = localStorage.getItem(PIN_KEY) === '1';
		revealRail();
		const channel =
			typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(SKILLS_CHANNEL);
		if (channel)
			channel.onmessage = (event: MessageEvent<{ show?: string | null }>) => {
				if (typeof event.data?.show === 'string') void open(event.data.show);
				window.focus();
			};
		void (async () => {
			try {
				await refreshList();
			} catch (error) {
				problem = `Skills did not load: ${(error as Error).message}`;
				return;
			}
			const first =
				initial ??
				takePendingSkill() ??
				skills.find((s) => s.source !== 'builtin')?.name ??
				skills[0]?.name ??
				null;
			if (first !== null) await open(first);
		})();
		const flush = (): void => void autosave?.flush();
		window.addEventListener('beforeunload', flush);
		return () => {
			window.removeEventListener('beforeunload', flush);
			channel?.close();
			void autosave?.flush().finally(() => autosave?.dispose());
		};
	});
</script>

<svelte:window onkeydown={onkey} />

<div
	class="skills-editor {surface}"
	class:pinned
	bind:this={root}
	onpointermove={onpointer}
	onpointerleave={() => {
		pointerX = null;
		revealRail();
	}}
	style:--rail-w="{RAIL_WIDTH_PX}px"
	data-testid="skills-editor"
	data-rail={railShown ? 'shown' : 'hidden'}
	role="region"
	aria-label="OJ skills editor"
>
	{#if railShown}
		<div class="rail-host" class:overlay={!pinned}>
			<SkillRail
				{skills}
				{current}
				{currentFile}
				{pinned}
				onpick={(n, f) => void open(n, f)}
				onpin={togglePin}
			/>
		</div>
	{/if}

	<section class="main">
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<header
			class:grab={ongrab !== undefined}
			onpointerdown={(e) => {
				if (!(e.target as HTMLElement).closest('button, input')) ongrab?.(e);
			}}
		>
			<h2>OJ skills</h2>
			<span class="hint">{pinned ? '' : 'Skill list: left edge or ⌘\\'}</span>
			<span class="grow"></span>
			<button type="button" onclick={newSkill} data-testid="skills-new">New</button>
			<button type="button" onclick={duplicate} disabled={current === null || editingFile}
				>Duplicate</button
			>
			<button
				type="button"
				onclick={() => nameInput?.select()}
				disabled={current === null || editingFile || source !== 'user'}>Rename</button
			>
			{#if source === 'user_override'}
				<button type="button" onclick={remove} data-testid="skills-reset">Reset to built-in</button>
			{:else}
				<button
					type="button"
					onclick={remove}
					disabled={current === null || source === 'builtin' || editingFile}>Delete</button
				>
			{/if}
			{#if onpopout}
				<button type="button" onclick={() => onpopout?.(current)} title="Open in its own window"
					>Pop out</button
				>
			{/if}
			{#if onclose}
				<button type="button" class="close" aria-label="Close the skills editor" onclick={onclose}
					><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg></button
				>
			{/if}
		</header>

		{#if problem}
			<p class="problem" role="alert">{problem}</p>
		{/if}
		{#if notice}
			<p class="notice" role="status">
				{notice.text}
				{#if notice.undo}
					<button
						type="button"
						onclick={() =>
							notice
								?.undo?.()
								.catch((e: unknown) => (problem = `Undo failed: ${(e as Error).message}`))}
						>Undo</button
					>
				{/if}
				<button type="button" class="link" aria-label="Dismiss" onclick={() => (notice = null)}
					><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg></button
				>
			</p>
		{/if}

		{#if current !== null || isNew}
			<div class="fields">
				<label class="name">
					<span>Name</span>
					<input
						bind:this={nameInput}
						bind:value={name}
						readonly={editingFile || (source !== null && source !== 'user')}
						spellcheck="false"
						placeholder="kebab-case-name"
						data-testid="skills-name"
						onkeydown={(e) => e.key === 'Enter' && void commitName()}
						onblur={() => void commitName()}
					/>
					{#if editingFile}<span class="dim">/ {currentFile}</span>{/if}
				</label>
				{#if !editingFile}
					<label class="when">
						<span>Use when</span>
						<input
							value={description}
							oninput={(e) => {
								description = e.currentTarget.value;
								edited();
							}}
							maxlength={DESCRIPTION_MAX * 2}
							data-testid="skills-description"
						/>
						<span class="count" class:over={description.length > DESCRIPTION_MAX}
							>{description.length}/{DESCRIPTION_MAX}</span
						>
					</label>
				{/if}
			</div>
			{#if source === 'builtin'}
				<p class="dim note">
					Built in. Your edits save as your own copy; Reset to built-in brings this back.
				</p>
			{/if}
			{#if !editingFile}
				<ul class="chips" aria-label="Lint" data-testid="skills-lint">
					<li class="chip">{lineCount} lines</li>
					<li class="chip">{body.length} chars</li>
					{#each lint as item (item.code + item.message)}
						<li class="chip {item.level}" title={item.code}>{item.message}</li>
					{/each}
				</ul>
			{/if}

			{#key `${current ?? 'new'}/${currentFile ?? ''}`}
				<MarkdownBody
					value={body}
					label={editingFile ? `${current}/${currentFile}` : 'Skill steps'}
					onchange={(text) => {
						body = text;
						edited();
					}}
				/>
			{/key}

			<footer>
				<span class="saved {status.kind}" data-testid="skills-saved" role="status"
					>{autosaveLine(status)}</span
				>
				{#if status.kind === 'failed'}
					<button type="button" onclick={() => void autosave?.flush()} data-testid="skills-retry"
						>Save now</button
					>
				{/if}
				<span class="grow"></span>
				<button
					type="button"
					class:on={history !== null}
					onclick={showHistory}
					disabled={current === null}
					data-testid="skills-history">History</button
				>
			</footer>
		{:else if !problem}
			<p class="dim empty">No skill open. Pick one from the list at the left edge, or press New.</p>
		{/if}
	</section>

	{#if history !== null}
		<aside class="history" aria-label="History" data-testid="skills-history-list">
			<h3>History</h3>
			{#if history.length === 0}
				<p class="dim">No earlier versions yet.</p>
			{/if}
			<ul>
				{#each history as v (v.version)}
					<li>
						<span>v{v.version}</span>
						<span class="dim">{when(v.saved_at)}</span>
						<span class="dim">{v.by === 'oj' ? 'by OJ' : 'by you'}, {v.chars} chars</span>
						<button type="button" onclick={() => void restore(v.version)}>Restore</button>
					</li>
				{/each}
			</ul>
		</aside>
	{/if}

	{#if conflict}
		<div
			class="conflict"
			role="dialog"
			aria-modal="true"
			aria-label="Pick a version"
			data-testid="skills-conflict"
		>
			<h3>This skill changed somewhere else</h3>
			<p class="dim">
				OJ or another window saved it while you typed. Keep one; the other stays in the history.
			</p>
			<div class="sides">
				<div>
					<h4>Yours</h4>
					<pre>{description}

{body}</pre>
					<button type="button" onclick={() => void autosave?.keepMine(conflict.updated_at)}
						>Keep mine</button
					>
				</div>
				<div>
					<h4>Saved</h4>
					<pre>{conflict.description}

{conflict.body}</pre>
					<button type="button" onclick={() => keepTheirs(conflict)}>Keep saved</button>
				</div>
			</div>
		</div>
	{/if}
</div>

<style>
	.skills-editor {
		position: relative;
		display: flex;
		height: 100%;
		min-height: 0;
		background: var(--rb-panel, #17181c);
		color: var(--rb-text, #e8e8e8);
		font-family: var(--rb-font, system-ui, sans-serif);
		font-size: 13px;
	}
	.rail-host {
		flex: none;
		height: 100%;
	}
	.rail-host.overlay {
		position: absolute;
		inset: 0 auto 0 0;
		z-index: 3;
		box-shadow: 8px 0 24px rgba(0, 0, 0, 0.45);
	}
	.main {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 8px;
		padding: 10px 16px 12px;
	}
	header {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	h2 {
		margin: 0;
		font-size: 1.05em;
		font-weight: 600;
	}
	.hint,
	.dim {
		color: var(--rb-text-dim, #9aa0a6);
	}
	.hint {
		font-size: 0.88em;
	}
	.grow {
		flex: 1;
	}
	button {
		padding: 3px 10px;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 3px;
		background: var(--rb-panel-raised, #1d1f24);
		color: inherit;
		font: inherit;
		cursor: pointer;
	}
	button:hover:not(:disabled),
	button:focus-visible,
	button.on {
		border-color: var(--rb-accent, #4fa3ff);
		outline: none;
	}
	button:disabled {
		opacity: 0.45;
		cursor: default;
	}
	button.link,
	.close {
		border-color: transparent;
		background: transparent;
	}
	.fields {
		display: flex;
		gap: 10px;
	}
	label {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	label > span:first-child {
		color: var(--rb-text-dim, #9aa0a6);
	}
	.name {
		flex: 0 0 300px;
	}
	.when {
		flex: 1;
	}
	input {
		flex: 1;
		min-width: 0;
		padding: 5px 7px;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 3px;
		background: var(--rb-bg, #121317);
		color: inherit;
		font: inherit;
	}
	input:focus {
		border-color: var(--rb-accent, #4fa3ff);
		outline: none;
	}
	input[readonly] {
		color: var(--rb-text-dim, #9aa0a6);
	}
	.count {
		font-variant-numeric: tabular-nums;
		color: var(--rb-text-dim, #9aa0a6);
	}
	.count.over {
		color: var(--rb-orange, #f5a623);
	}
	.note,
	.problem,
	.notice {
		margin: 0;
	}
	.problem {
		color: var(--rb-red, #ff6b6b);
	}
	.notice {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.chip {
		padding: 1px 8px;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 99px;
		color: var(--rb-text-dim, #9aa0a6);
		font-size: 0.9em;
	}
	.chip.warning {
		border-color: var(--rb-orange, #f5a623);
		color: var(--rb-orange, #f5a623);
	}
	.chip.error {
		border-color: var(--rb-red, #ff6b6b);
		color: var(--rb-red, #ff6b6b);
	}
	footer {
		display: flex;
		align-items: center;
		gap: 8px;
		min-height: 1.6em;
	}
	header.grab {
		cursor: grab;
		user-select: none;
	}
	.saved {
		color: var(--rb-text-dim, #9aa0a6);
	}
	.saved.saved {
		color: var(--rb-green, #3ecf8e);
	}
	.saved.failed,
	.saved.conflict {
		color: var(--rb-red, #ff6b6b);
	}
	button svg {
		width: 12px;
		height: 12px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.6;
		vertical-align: middle;
	}
	.empty {
		margin: 40px auto;
	}
	.history {
		flex: 0 0 280px;
		padding: 10px 12px;
		border-left: 1px solid var(--rb-border, #2c2f36);
		overflow-y: auto;
	}
	.history h3,
	.conflict h3 {
		margin: 0 0 8px;
		font-size: 1em;
	}
	.history ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.history li {
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 2px 8px;
		align-items: center;
	}
	.history li button {
		grid-column: 2;
		justify-self: start;
	}
	.conflict {
		position: absolute;
		inset: 40px 40px auto;
		z-index: 5;
		padding: 14px 16px;
		background: var(--rb-panel-raised, #1d1f24);
		border: 1px solid var(--rb-orange, #f5a623);
		border-radius: 6px;
		box-shadow: 0 12px 40px rgba(0, 0, 0, 0.6);
	}
	.sides {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 12px;
	}
	h4 {
		margin: 0 0 4px;
	}
	pre {
		max-height: 320px;
		overflow: auto;
		margin: 0 0 8px;
		padding: 8px;
		background: var(--rb-bg, #121317);
		border-radius: 4px;
		white-space: pre-wrap;
		font-size: 12px;
	}
</style>
