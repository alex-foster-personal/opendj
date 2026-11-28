<script lang="ts">
	/**
	 * OJ-SKILLS body editor: OverType (MIT) styles the Markdown in place over a plain textarea,
	 * so the text on screen is the file byte for byte (oj-skills EDITOR-MEASURED: 20 of 20 bodies
	 * unchanged). Loaded on mount, so the library joins the editor's lazy chunk only.
	 *
	 * OverType fires onChange on mount with the value unchanged; `shown` drops any event whose
	 * text equals the last text known here, so an open with no edit reports nothing.
	 */
	import { onMount } from 'svelte';
	import type { OverTypeInstance, Theme } from 'overtype';

	let {
		value,
		label,
		onchange
	}: { value: string; label: string; onchange: (text: string) => void } = $props();

	let host = $state<HTMLDivElement | null>(null);
	let editor: OverTypeInstance | null = null;
	let shown = '';

	const THEME: Theme = {
		name: 'opendj',
		colors: {
			bgPrimary: 'var(--rb-bg, #121317)',
			bgSecondary: 'var(--rb-panel, #17181c)',
			text: 'var(--rb-text, #e8e8e8)',
			textPrimary: 'var(--rb-text, #e8e8e8)',
			textSecondary: 'var(--rb-text-dim, #9aa0a6)',
			h1: 'var(--rb-text, #e8e8e8)',
			h2: 'var(--rb-text, #e8e8e8)',
			h3: 'var(--rb-text, #e8e8e8)',
			strong: 'var(--rb-text, #e8e8e8)',
			em: 'var(--rb-text, #e8e8e8)',
			link: 'var(--rb-accent-text, #8cc4ff)',
			code: 'var(--rb-orange, #f5a623)',
			codeBg: 'rgba(255, 255, 255, 0.06)',
			blockquote: 'var(--rb-text-dim, #9aa0a6)',
			hr: 'var(--rb-border, #2c2f36)',
			syntaxMarker: 'rgba(232, 232, 232, 0.4)',
			listMarker: 'var(--rb-accent, #4fa3ff)',
			cursor: 'var(--rb-accent, #4fa3ff)',
			selection: 'rgba(79, 163, 255, 0.3)',
			border: 'var(--rb-border, #2c2f36)',
			placeholder: 'var(--rb-text-dim, #9aa0a6)'
		}
	};

	/** `[[other-skill]]` links get their own colour; same characters, so the overlay stays aligned. */
	const markSkillLinks = (html: string): string =>
		html.replace(/\[\[([a-z0-9-]+)\]\]/g, '<span class="oj-skill-link">[[$1]]</span>');

	onMount(() => {
		let alive = true;
		void import('overtype').then(({ default: OverType }) => {
			if (!alive || !host) return;
			shown = value;
			[editor] = new OverType(host, {
				value,
				toolbar: false,
				smartLists: true,
				spellcheck: true,
				fontSize: '14px',
				lineHeight: 1.55,
				padding: '12px 14px',
				theme: THEME,
				customSyntax: markSkillLinks,
				textareaProps: { 'aria-label': label, 'data-testid': 'skills-body' },
				onChange: (text) => {
					if (text === shown) return;
					shown = text;
					onchange(text);
				}
			});
		});
		return () => {
			alive = false;
			editor?.destroy();
			editor = null;
		};
	});

	// A new skill, a restore or a chosen conflict side replaces the text from outside.
	$effect(() => {
		const next = value;
		if (editor && next !== shown) {
			shown = next;
			editor.setValue(next);
		}
	});
</script>

<div class="body" bind:this={host} data-testid="skills-body-host"></div>

<style>
	.body {
		flex: 1;
		min-height: 0;
		border: 1px solid var(--rb-border, #2c2f36);
		border-radius: 4px;
		overflow: hidden;
	}
	.body :global(.oj-skill-link) {
		color: var(--rb-accent-text, #8cc4ff);
		background: rgba(79, 163, 255, 0.12);
		border-radius: 2px;
	}
</style>
