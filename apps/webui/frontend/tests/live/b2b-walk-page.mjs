/**
 * B2BBOOTH-16134f: hold ONE real /performance page open for the two-host B2B walk
 * (tests/webui/b2b_two_host_walk.py). Every action in the walk goes through the app's own MCP tools
 * and routes; this holder never clicks, types or writes page state. It only observes:
 *
 *   stdin `shot <path>`   write a PNG still of the page to <path>, answer `SHOT <path>`
 *   stdin `read <path>`   write what the page shows per deck (partner attribute, "from" label,
 *                         its title, the waveform row and mixer strip attributes, the partner
 *                         colour as computed) and the booth mirror's own status (its position
 *                         lock per deck) as JSON to <path>, answer `READ <path>`
 *   stdout `READY`        the page loaded and the four decks are in the DOM
 *   stdout `[page] ...`   a console error or page error (never hidden)
 * Closing stdin closes the browser and exits 0.
 *
 * Run (from apps/webui/frontend): node tests/live/b2b-walk-page.mjs <url>
 */
import { writeFile } from 'node:fs/promises';
import { createInterface } from 'node:readline';

import { chromium } from '@playwright/test';

const url = process.argv[2];
if (url === undefined) throw new Error('usage: b2b-walk-page.mjs <url>');

const browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
page.on('console', (message) => {
	if (message.type() === 'error') console.log(`[page] ${message.text()}`);
});
page.on('pageerror', (error) => console.log(`[page] ${error.message}`));
await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 120_000 });
await page.waitForSelector('section.rb-deck[data-deck="1"]', { timeout: 120_000 });
console.log('READY');

async function readDecks() {
	return page.evaluate(() => {
		const decks = {};
		for (const deck of [1, 2, 3, 4]) {
			const panel = document.querySelector(`section.rb-deck[data-deck="${deck}"]`);
			const row = document.querySelector(`.rb-waverow[data-deck="${deck}"]`);
			const strip = document.querySelector(`[data-mixer-channel="${deck}"]`);
			const label = panel?.querySelector('[data-testid="deck-partner-from"]') ?? null;
			decks[deck] = {
				present: panel !== null,
				partner: panel?.getAttribute('data-partner-deck') === 'true',
				from_label: label?.textContent?.trim() ?? null,
				panel_shadow: panel === null ? null : getComputedStyle(panel).boxShadow,
				partner_colour:
					panel === null ? null : getComputedStyle(panel).getPropertyValue('--rb-partner').trim(),
				wave_low:
					row === null ? null : getComputedStyle(row).getPropertyValue('--rb-wave-low').trim(),
				waverow_partner: row?.getAttribute('data-partner-deck') === 'true',
				strip_partner: strip?.getAttribute('data-partner-deck') === 'true',
				title:
					panel?.querySelector('.title, [data-testid="deck-title"]')?.textContent?.trim() ?? null
			};
		}
		const mirror = window.musicDjToolsBoothMirror;
		return { decks, booth_mirror: mirror === undefined ? null : mirror.status() };
	});
}

const lines = createInterface({ input: process.stdin });
for await (const line of lines) {
	const [verb, path] = line.trim().split(/\s+/, 2);
	try {
		if (verb === 'shot') {
			await page.screenshot({ path, fullPage: false });
			console.log(`SHOT ${path}`);
		} else if (verb === 'read') {
			await writeFile(path, JSON.stringify(await readDecks(), null, 2));
			console.log(`READ ${path}`);
		} else if (verb !== '') {
			console.log(`[holder] unknown verb ${verb}`);
		}
	} catch (error) {
		console.log(
			`[holder] ${verb} failed: ${error instanceof Error ? error.message : String(error)}`
		);
	}
}
await browser.close();
