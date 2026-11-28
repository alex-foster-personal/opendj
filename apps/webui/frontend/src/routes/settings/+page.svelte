<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { getSettings, type SettingsOut } from '$lib/api';
	import {
		RUN_SETUP_LABEL,
		RUN_SETUP_TITLE,
		runSetup,
		runSetupBlocked
	} from '$lib/setup/run-setup';
	import type { LinkSettingDef } from '$lib/settings/catalog-types';
	import ConfiguredMusicFolders from '$lib/components/settings/ConfiguredMusicFolders.svelte';
	import { openSettings } from '$lib/settings/overlay.svelte';
	import OpenInBrowserAction from '$lib/components/settings/OpenInBrowserAction.svelte';
	import {
		isRunButtonActionPending,
		runButtonAction,
		runButtonActionGate
	} from '$lib/ui/run-button-action';

	let settings = $state<SettingsOut | null>(null);
	let setupReopenAction = $state<string | null>(null);
	const setupReopenGate = runButtonActionGate(
		() => setupReopenAction,
		(value) => {
			setupReopenAction = value;
		}
	);
	let cloudsyncLinks = $state<readonly LinkSettingDef[]>([]);

	/** Why the setup wizard is unreachable from here, or null when it is not.
	 * Only a FINAL refusal disables; an unfinished health probe is resolved by
	 * the click itself rather than by greying the control out. */
	const setupBlocked = $derived(runSetupBlocked());

	/** One shared entry point with the Cmd+, overlay and the /admin Setup action
	 * ($lib/setup/run-setup), so three doors into the wizard cannot drift. */
	async function reopenSetup(): Promise<void> {
		await runButtonAction(
			setupReopenGate,
			'reopen-setup',
			async () => {
				const failure = await runSetup(goto, $page.url.pathname);
				if (failure !== null) throw new Error(failure);
			},
			{ toastMessage: (exc) => `Could not reopen setup: ${exc}` }
		);
	}

	async function load(): Promise<void> {
		await runButtonAction(
			setupReopenGate,
			'load-settings',
			async () => {
				const [{ catalogLinkSettings }, settingsOut] = await Promise.all([
					import('$lib/settings/catalog'),
					getSettings()
				]);
				cloudsyncLinks = catalogLinkSettings('cloudsync');
				settings = settingsOut;
			},
			{ toastMessage: (exc) => `Failed to load settings: ${exc}` }
		);
	}

	function displayValue(value: unknown): string {
		if (value === null || value === undefined) return '';
		if (Array.isArray(value)) return value.join(', ');
		if (typeof value === 'object') return JSON.stringify(value);
		return String(value);
	}

	onMount(load);
</script>

<header class="admin-page-head">
	<div>
		<h2>Settings</h2>
		<p class="admin-lede">
			Your music folders, library setup and browser access live here. Everything else you can
			change is in the settings panel.
		</p>
	</div>
	<button type="button" onclick={() => openSettings()} title="Open the settings panel (Cmd+,)">
		Open settings (Cmd+,)
	</button>
</header>

<section class="admin-section" aria-label="Configured music folders">
	<h3>Music folders</h3>
	<ConfiguredMusicFolders />
</section>

<section class="admin-section" aria-label="First-run setup">
	<h3>Library setup</h3>
	<p class="admin-lede">
		Import a rekordbox collection into this library. Setup opens on its own when the library is
		empty; use this to run it again.
		{#if setupBlocked !== null}
			<br />{setupBlocked}
		{/if}
	</p>
	<p>
		<button
			type="button"
			onclick={() => void reopenSetup()}
			disabled={setupBlocked !== null || isRunButtonActionPending(setupReopenGate)}
			aria-busy={isRunButtonActionPending(setupReopenGate, 'reopen-setup')}
			title={setupBlocked ?? RUN_SETUP_TITLE}
		>
			{RUN_SETUP_LABEL}
		</button>
	</p>
</section>

<section class="admin-section" aria-label="Open in browser">
	<h3>Browser</h3>
	<p class="admin-lede">
		A browser tab and the app window show the same library. The address stays the same after a
		relaunch unless another app already uses it.
	</p>
	<OpenInBrowserAction />
</section>

<section class="admin-section" aria-label="CloudSync">
	<h3>CloudSync</h3>
	<ul class="cloudsync-links">
		{#each cloudsyncLinks as def (def.id)}
			<li>
				<a href={def.control.href} title={def.title}>{def.label}</a>
			</li>
		{/each}
	</ul>
</section>

<details class="admin-tech">
	<summary>Technical detail</summary>
	{#if settings}
		<p class="admin-lede">What the engine is running with right now. Read only.</p>
		<dl class="admin-kv" aria-label="Engine configuration">
			{#each settings.groups as group}
				<dt class="admin-kv-group">{group.group}</dt>
				{#each group.items as item}
					<dt>{item.key}</dt>
					<dd>
						{item.tbd ? 'not reported' : displayValue(item.value)}
						{#if item.note}<span class="admin-kv-note">{item.note}</span>{/if}
					</dd>
				{/each}
			{/each}
		</dl>
	{:else}
		<p class="admin-lede">Loading...</p>
	{/if}
</details>

<style>
	.cloudsync-links {
		list-style: none;
		padding: 0;
		margin: 0;
	}
	.cloudsync-links li {
		margin: 4px 0;
	}
</style>
