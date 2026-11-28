import { createHash } from 'node:crypto';

import { expect, test, type Page } from '@playwright/test';

// requirement: PAIR-16197 (issue #13468: spurious validation toast on /pairings load)
// [if] /pairings loads with empty form [then] no validation error toast fires [else stop]
// [if] user submits Add pairing with a missing ID [then] one error toast names both IDs required [else stop]
// [if] user submits two valid library IDs [then] pairing is created without an entry validation toast [else stop]

interface PairingRow {
	pairing_id: string;
	from_stable_id: string;
	to_stable_id: string;
	direction: string;
	source: string;
	notes: string | null;
	snapshot: unknown;
	updated_at: string;
}

interface Init {
	method: string;
	body?: unknown;
	ifMatch?: string;
}

function _attachValidationToastTap(page: Page): string[] {
	const validationToasts: string[] = [];
	page.on('console', (message) => {
		const text = message.text();
		if (text.startsWith('[perf-event] toast-error') && text.includes('Both track IDs required')) {
			validationToasts.push(text);
		}
	});
	return validationToasts;
}

async function _api<T>(page: Page, path: string, init?: Init): Promise<T> {
	return page.evaluate(
		async ([url, opts]) => {
			const headers: Record<string, string> = {};
			if (opts?.body !== undefined) headers['content-type'] = 'application/json';
			if (opts?.ifMatch !== undefined) headers['if-match'] = opts.ifMatch;
			const res = await fetch(url, {
				method: opts?.method ?? 'GET',
				headers,
				body: opts?.body === undefined ? null : JSON.stringify(opts.body)
			});
			if (!res.ok) throw new Error(`${opts?.method ?? 'GET'} ${url} -> ${res.status}`);
			return res.status === 204 ? null : res.json();
		},
		[path, init] as const
	) as Promise<T>;
}

function _etag(row: PairingRow): string {
	return `"${createHash('sha1').update(`${row.pairing_id}:${row.updated_at}`).digest('hex')}"`;
}

async function _pairingsTouching(page: Page, ids: readonly string[]): Promise<PairingRow[]> {
	return (await _api<PairingRow[]>(page, '/api/v1/pairings')).filter(
		(row) => ids.includes(row.from_stable_id) || ids.includes(row.to_stable_id)
	);
}

async function _deletePairingsTouching(page: Page, ids: readonly string[]): Promise<void> {
	for (const row of await _pairingsTouching(page, ids)) {
		await _api(page, `/api/v1/pairings/${row.pairing_id}`, {
			method: 'DELETE',
			ifMatch: _etag(row)
		});
	}
}

async function _waitForPairingsSettle(page: Page): Promise<void> {
	const response = page.waitForResponse(
		(res) => res.url().includes('/api/v1/pairings') && res.request().method() === 'GET'
	);
	await page.goto('/pairings');
	await response;
	await expect(page.getByRole('heading', { name: 'Pairings' })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Add pairing' })).toBeVisible();
	await expect(page.getByText('Loading pairings...')).toHaveCount(0);
}

async function _twoLibraryTrackIds(page: Page): Promise<[string, string]> {
	const res = await page.request.get('/api/v1/tracks?limit=20');
	expect(res.ok(), 'fixture library must expose tracks').toBe(true);
	const body = (await res.json()) as { items?: { stable_id?: string }[] };
	const ids = (body.items ?? [])
		.map((row) => row.stable_id)
		.filter((id): id is string => typeof id === 'string' && id.length > 0);
	const distinct = [...new Set(ids)];
	expect(distinct.length, 'fixture must include at least two tracks').toBeGreaterThanOrEqual(2);
	return [distinct[0], distinct[1]];
}

test.describe('CAT-05a pairings page', () => {
	test('shows empty state or create form', async ({ page }) => {
		await _waitForPairingsSettle(page);
		await expect(page.getByRole('heading', { name: 'Pairings' })).toBeVisible();
	});
});

test.describe('issue #13468 pairings validation toasts', () => {
	test('quiet initial load shows no Both track IDs required toast', async ({ page }) => {
		const validationToasts = _attachValidationToastTap(page);
		await _waitForPairingsSettle(page);
		await expect.poll(() => validationToasts.length).toBe(0);
	});

	test('empty Add pairing submit shows Both track IDs required once', async ({ page }) => {
		const validationToasts = _attachValidationToastTap(page);
		await _waitForPairingsSettle(page);
		await page.getByRole('button', { name: 'Add pairing' }).click();
		await expect.poll(() => validationToasts.length).toBe(1);
		await expect(page.getByText('Both track IDs required')).toBeVisible();
	});

	test('valid save creates pairing without spurious validation toast', async ({ page }) => {
		const [fromId, toId] = await _twoLibraryTrackIds(page);
		const validationToasts = _attachValidationToastTap(page);
		await page.goto('/pairings');
		await _deletePairingsTouching(page, [fromId, toId]);
		try {
			await _waitForPairingsSettle(page);
			expect(validationToasts.length).toBe(0);
			await page.getByRole('textbox', { name: 'From track ID' }).fill(fromId);
			await page.getByRole('textbox', { name: 'To track ID' }).fill(toId);
			await page.getByRole('button', { name: 'Add pairing' }).click();
			await expect(page.getByText('Pairing created')).toBeVisible();
			expect(validationToasts.length).toBe(0);
			expect(await _pairingsTouching(page, [fromId, toId])).toHaveLength(1);
		} finally {
			await _deletePairingsTouching(page, [fromId, toId]);
		}
	});
});
