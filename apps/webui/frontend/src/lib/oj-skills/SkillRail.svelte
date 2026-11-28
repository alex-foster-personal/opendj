<script lang="ts">
	/**
	 * OJ-SKILLS skill list rail: "Yours" and "Built in", each skill's extra files and its "uses"
	 * branch, a used-by count and a lint dot. Type to filter; arrows, Enter and Left/Right work.
	 * The editor decides when it shows (rail.ts railShows); this only draws it.
	 */
	import { lintLevel, railRows, stepRow, type RailRow } from './rail';
	import type { SkillRow } from './skills-api';

	let {
		skills,
		current,
		currentFile = null,
		pinned,
		onpick,
		onpin
	}: {
		skills: SkillRow[];
		current: string | null;
		currentFile?: string | null;
		pinned: boolean;
		onpick: (name: string, file: string | null) => void;
		onpin: () => void;
	} = $props();

	let filter = $state('');
	let open = $state(new Set<string>());
	let focusIndex = $state(-1);
	let list = $state<HTMLUListElement | null>(null);
	const rows = $derived(railRows(skills, filter, open));

	function toggle(key: string): void {
		const next = new Set(open);
		if (next.has(key)) next.delete(key);
		else next.add(key);
		open = next;
	}

	function activate(row: RailRow): void {
		switch (row.kind) {
			case 'group':
				return;
			case 'skill':
				onpick(row.skill.name, null);
				return;
			case 'file':
				onpick(row.skill, row.path);
				return;
			case 'uses':
				toggle(row.key);
				return;
			case 'link':
				if (row.known) onpick(row.target, null);
				return;
			default: {
				const _exhaustive: never = row;
				throw new Error(`Unhandled rail row: ${JSON.stringify(_exhaustive)}`);
			}
		}
	}

	function focusRow(index: number): void {
		focusIndex = index;
		list?.querySelectorAll<HTMLElement>('[data-row]')[index]?.focus();
	}

	function onkey(event: KeyboardEvent): void {
		const row = rows[focusIndex];
		if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			event.preventDefault();
			const start = focusIndex < 0 && event.key === 'ArrowDown' ? -1 : focusIndex;
			focusRow(stepRow(rows, start, event.key === 'ArrowDown' ? 1 : -1));
		} else if (event.key === 'Enter' && row) {
			event.preventDefault();
			activate(row);
		} else if ((event.key === 'ArrowRight' || event.key === 'ArrowLeft') && row) {
			const expandable = row.kind === 'skill' || row.kind === 'uses';
			if (expandable && (event.key === 'ArrowRight') !== row.open) {
				event.preventDefault();
				toggle(row.key);
			}
		}
	}
</script>

<nav class="rail" aria-label="Skills" data-testid="skills-rail">
	<div class="top">
		<input
			class="filter"
			type="search"
			placeholder="Filter skills"
			aria-label="Filter skills"
			bind:value={filter}
			onkeydown={onkey}
		/>
		<button
			type="button"
			class="pin"
			class:on={pinned}
			aria-pressed={pinned}
			title={pinned ? 'Unpin the list' : 'Pin the list open'}
			aria-label={pinned ? 'Unpin the skill list' : 'Pin the skill list'}
			data-testid="skills-rail-pin"
			onclick={onpin}
		>
			<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 2h4l-1 4 3 3H4l3-3zM8 9v5" /></svg>
		</button>
	</div>
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<ul bind:this={list} role="tree" aria-label="Skill hierarchy" onkeydown={onkey}>
		{#each rows as row, i (row.key)}
			{#if row.kind === 'group'}
				<li class="group" role="presentation">{row.label} <span class="dim">{row.count}</span></li>
			{:else}
				<li role="none">
					<button
						type="button"
						role="treeitem"
						aria-selected={(row.kind === 'skill' &&
							row.skill.name === current &&
							currentFile === null) ||
							(row.kind === 'file' && row.skill === current && row.path === currentFile)}
						aria-expanded={row.kind === 'skill' || row.kind === 'uses' ? row.open : undefined}
						class="row {row.kind}"
						class:current={(row.kind === 'skill' &&
							row.skill.name === current &&
							currentFile === null) ||
							(row.kind === 'file' && row.skill === current && row.path === currentFile)}
						data-row
						data-testid="skills-rail-{row.kind}"
						tabindex={i === focusIndex ? 0 : -1}
						onfocus={() => (focusIndex = i)}
						onclick={() => activate(row)}
					>
						{#if row.kind === 'skill'}
							<span
								class="twisty"
								role="presentation"
								aria-hidden="true"
								onclick={(e) => {
									e.stopPropagation();
									toggle(row.key);
								}}
								><svg class="chev" class:open={row.open} viewBox="0 0 10 10" aria-hidden="true"
									><path d="M3 2l4 3-4 3" /></svg
								></span
							>
							<span class="dot {lintLevel(row.skill)}" title="Lint: {lintLevel(row.skill)}"></span>
							<span class="name">{row.skill.name}</span>
							{#if row.skill.used_by.length > 0}
								<span class="dim" title="Used by {row.skill.used_by.join(', ')}"
									>{row.skill.used_by.length}</span
								>
							{/if}
						{:else if row.kind === 'file'}
							<span class="name">{row.path}</span>
						{:else if row.kind === 'uses'}
							<span class="twisty" aria-hidden="true"
								><svg class="chev" class:open={row.open} viewBox="0 0 10 10" aria-hidden="true"
									><path d="M3 2l4 3-4 3" /></svg
								></span
							>
							<span class="name">uses <span class="dim">{row.count}</span></span>
						{:else}
							<span class="name" class:missing={!row.known}>{row.target}</span>
						{/if}
					</button>
				</li>
			{/if}
		{/each}
	</ul>
</nav>

<style>
	.rail {
		display: flex;
		flex-direction: column;
		width: 240px;
		height: 100%;
		background: var(--rb-panel-raised, #1d1f24);
		border-right: 1px solid var(--rb-border, #2c2f36);
		color: var(--rb-text, #e8e8e8);
		font-size: 0.92em;
	}
	.top {
		display: flex;
		gap: 4px;
		padding: 8px;
		border-bottom: 1px solid var(--rb-border, #2c2f36);
	}
	.filter {
		flex: 1;
		min-width: 0;
		padding: 4px 6px;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 3px;
		background: var(--rb-bg, #121317);
		color: inherit;
		font: inherit;
	}
	.pin {
		background: transparent;
		border: 1px solid transparent;
		border-radius: 3px;
		color: var(--rb-text-dim, #9aa0a6);
		cursor: pointer;
		padding: 2px 4px;
	}
	.pin.on {
		color: var(--rb-accent, #4fa3ff);
		border-color: var(--rb-border, #2c2f36);
	}
	svg {
		width: 14px;
		height: 14px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 4px 0;
		overflow-y: auto;
		flex: 1;
	}
	.group {
		padding: 8px 10px 2px;
		color: var(--rb-text-dim, #9aa0a6);
		font-size: 0.85em;
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}
	.row {
		display: flex;
		align-items: center;
		gap: 6px;
		width: 100%;
		padding: 3px 10px;
		border: none;
		background: transparent;
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	.row:hover,
	.row:focus-visible {
		background: color-mix(in srgb, var(--rb-accent, #4fa3ff) 12%, transparent);
		outline: none;
	}
	.row.current {
		background: color-mix(in srgb, var(--rb-accent, #4fa3ff) 22%, transparent);
	}
	.row.file,
	.row.uses {
		padding-left: 34px;
	}
	.row.link {
		padding-left: 52px;
		color: var(--rb-accent-text, #8cc4ff);
	}
	.name {
		flex: 1;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.missing {
		color: var(--rb-red, #ff6b6b);
		text-decoration: line-through;
	}
	.chev {
		width: 10px;
		height: 10px;
		transition: transform 80ms;
	}
	.chev.open {
		transform: rotate(90deg);
	}
	.twisty {
		display: inline-flex;
		width: 10px;
		color: var(--rb-text-dim, #9aa0a6);
	}
	.dim {
		color: var(--rb-text-dim, #9aa0a6);
	}
	.dot {
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: var(--rb-green, #3ecf8e);
		flex: none;
	}
	.dot.info {
		background: var(--rb-text-dim, #9aa0a6);
	}
	.dot.warning {
		background: var(--rb-orange, #f5a623);
	}
	.dot.error {
		background: var(--rb-red, #ff6b6b);
	}
</style>
