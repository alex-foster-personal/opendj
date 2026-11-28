// requirement: KEYSHIFT-05
// [if] the pointer rests on the library compatible checkbox [then] the dropdown shows the
//      Mode toggle, every Camelot rule, Key shift, BPM window and BPM direction

import { expect, test } from "@playwright/test";

import { CAMELOT_RULES } from "../../src/lib/player/key/camelot-rules.generated";

// Cold Vite compilation plus the real preference/feedback hydration.
test.setTimeout(90_000);

const SECTION_HEADINGS = [
  "Mode",
  "Key shift",
  "BPM window",
  "BPM direction",
] as const;

test("compatible filter dropdown renders all its options", async ({ page }) => {
  await page.goto("/performance?muted=1", { waitUntil: "domcontentloaded" });
  await page.waitForFunction(
    () => window.musicDjToolsPerformance?.version === 1,
  );

  const pop = page.locator(".compat-filter-pop").first();
  await expect(pop).toBeVisible();
  await page.mouse.move(0, 0);
  await pop.locator('input[type="checkbox"]').focus();

  // The panel is a lazy chunk loaded on first focus; allow the dev server time to serve it.
  const panel = page.getByRole("group", { name: "Compatible filter options" });
  await expect(panel).toBeVisible({ timeout: 20_000 });

  for (const heading of SECTION_HEADINGS) {
    await expect(
      panel.locator(".compat-filter-heading", { hasText: heading }).first(),
    ).toBeVisible();
  }
  await expect(panel.getByRole("button", { name: "Transition" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "Mashup" })).toBeVisible();

  // Transition mode lists one checkbox per Camelot rule.
  const rules = panel.locator('[data-testid^="compat-rule-"]');
  await expect(rules).toHaveCount(CAMELOT_RULES.length);
  await expect(rules.first()).toBeVisible();

  // Key shift: off and up to three semitones (titles name the shift).
  await expect(panel.locator('button[title="No key shift"]')).toBeVisible();
  await expect(
    panel.locator('button[title^="Match tracks up to"]'),
  ).toHaveCount(3);
});

// Issue #11518: exercise real DOM bubbling and disk-backed mode writes.
// [if] trigger keys arrive before binding [then] replay once in order, [else stop].
test.describe('focused compatible-filter trigger', () => {

  async function ready(page: import('@playwright/test').Page) {
    await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
    await page.mouse.move(0, 0);
    await expect.poll(async () => page.evaluate(async () => {
      const mod = await import(new URL('/src/lib/rb/feedback-store.svelte.ts', location.href).href);
      return mod.feedbackState.availability;
    })).toBe('ok');
  }

  async function armed(page: import('@playwright/test').Page): Promise<boolean> {
    return page.evaluate(async () => {
      const mod = await import(new URL('/src/lib/rb/feedback-store.svelte.ts', location.href).href);
      return mod.feedbackState.placementArmed;
    });
  }

  function modeWrites(page: import('@playwright/test').Page): string[] {
    const modes: string[] = [];
    page.on('response', (response) => {
      const request = response.request();
      if (request.method() === 'PUT' && new URL(request.url()).pathname === '/api/v1/ui-prefs') {
        const body = request.postDataJSON() as { compatible_filter?: { mode: string } };
        if (body.compatible_filter) {
          expect(response.ok()).toBe(true);
          modes.push(body.compatible_filter.mode);
        }
      }
    });
    return modes;
  }

  test('T/M persist once, WASD moves once, Escape closes, and plain M never arms pins', async ({ page }) => {
    await ready(page);
    const trigger = page.locator('.compat-filter-pop input[type="checkbox"]').first();
    const panel = page.getByRole('group', { name: 'Compatible filter options' });
    await trigger.focus();
    await expect(panel).toBeVisible();
    const writes = modeWrites(page);
    for (const [key, mode, label] of [['t', 'transition', 'Transition'], ['m', 'mashup', 'Mashup']]) {
      await page.keyboard.press(key);
      await expect(panel.getByRole('button', { name: label, exact: true })).toHaveAttribute('aria-pressed', 'true');
      await expect(trigger).toBeFocused();
      const response = await page.request.get('/api/v1/ui-prefs');
      expect(response.ok()).toBe(true);
      expect((await response.json()).compatible_filter.mode).toBe(mode);
    }
    expect(writes).toEqual(['transition', 'mashup']);
    expect(await armed(page)).toBe(false);
    const controls = panel.locator('button, input[type="checkbox"]');
    for (const [key, reverse] of [['a', true], ['d', false], ['w', true], ['s', false]] as const) {
      await trigger.focus();
      await page.keyboard.press(key);
      const count = await controls.count();
      await expect(controls.nth(reverse ? count - 2 : 0)).toBeFocused();
    }
    await controls.first().focus();
    await page.keyboard.press('d');
    await expect(controls.nth(1)).toBeFocused();
    await page.keyboard.press('m');
    await expect.poll(() => writes.length).toBe(3);
    expect(await armed(page)).toBe(false);
    await trigger.focus();
    await page.keyboard.press('Escape');
    await expect(panel).toHaveCount(0);
    await page.keyboard.press('Control+Shift+m');
    await expect.poll(() => armed(page)).toBe(true);
  });

  for (const cancel of [false, true]) {
    test(`cold panel ${cancel ? 'discards keys on Escape' : 'replays held keys once in order'}`, async ({ page }) => {
      let release!: () => void;
      let requested!: () => void;
      const held = new Promise<void>((resolve) => { release = resolve; });
      const arrived = new Promise<void>((resolve) => { requested = resolve; });
      // Delay the real module, never substitute a fake panel or API response.
      await page.route('**/CompatibleFilterPanel.svelte*', async (route) => {
        requested();
        await held;
        await route.continue();
      });
      try {
        await ready(page);
        const trigger = page.locator('.compat-filter-pop input[type="checkbox"]').first();
        const panel = page.getByRole('group', { name: 'Compatible filter options' });
        const writes = modeWrites(page);
        await trigger.focus();
        await arrived;
        await page.keyboard.press('t');
        await page.keyboard.press('m');
        // A held key emits repeat keydown events before the panel binds.
        await page.keyboard.down('d');
        await page.keyboard.down('d');
        await page.keyboard.up('d');
        expect(writes).toEqual([]);
        await expect(panel).toHaveCount(0);
        if (cancel) await page.keyboard.press('Escape');
        const loaded = page.waitForResponse((response) => response.url().includes('/CompatibleFilterPanel.svelte'));
        release();
        await loaded;
        if (cancel) {
          await expect(panel).toHaveCount(0);
          await trigger.blur();
          await trigger.focus();
        }
        await expect(panel).toBeVisible();
        if (cancel) {
          expect(writes).toEqual([]);
          await expect(trigger).toBeFocused();
        } else {
          await expect(panel.getByRole('button', { name: 'Mashup', exact: true })).toHaveAttribute('aria-pressed', 'true');
          await expect(panel.locator('button, input[type="checkbox"]').nth(1)).toBeFocused();
          await expect.poll(() => writes).toEqual(['transition', 'mashup']);
          expect(await armed(page)).toBe(false);
        }
      } finally {
        release();
      }
    });
  }
});
