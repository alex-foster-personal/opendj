/**
 * Real-browser coverage for playlist folders and nested sub-lists in the left
 * sidebar (private-path-redacted R-FOLD-1, R-FOLD-2,
 * R-FOLD-5). The root Playwright config starts a real fixture engine and Vite;
 * the folder tree is seeded through the same routes the sidebar and agents use
 * (POST /api/v1/playlists, PUT /api/v1/playlists/{id}/organization), with no
 * intercepted responses.
 *
 * Empty lists and folders would be hidden by the Broken filter, so the spec
 * pins hide_broken_links off in the ui-prefs local store before boot.
 *
 * Acceptance:
 * - [if] a seeded folder is not a depth 0 row, or its children show before it is opened [then stop]
 * - [if] clicking the folder name does not select its All row and show depth 1 children [then stop]
 * - [if] the chevron collapse changes the selected list [then stop]
 * - [if] dragging a sub-list out to the root, or back in, does not change its parent_id [then stop]
 * - [if] New sub-list from the folder menu does not add a child in inline rename [then stop]
 * - [if] New sub-list in a folder pinned closed leaves the new row hidden or loses the typed name [then stop]
 * - [if] a sub-list made in a folder disappears after one click on All Tracks [then stop]
 */
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';

import { waitForPerformanceIpc } from './support/performance-ready';

const PREFS_STORAGE_KEY = 'mdt.rb.ui-prefs.v1';
const UNDO = { 'X-Undo-Session': 'e2e-playlist-folders-sidebar' };
const TAG = `E2E Viva ${Date.now().toString(36)}`;
const NAMES = {
	folder: TAG,
	subA: `${TAG} Sub A`,
	subB: `${TAG} Sub B`,
	nested: `${TAG} Nested`,
	nestedList: `${TAG} Nested List`
};

type OrgRow = { playlist_id: string; parent_id: string | null; kind: string };

const created: string[] = [];

async function createList(request: APIRequestContext, name: string): Promise<string> {
	const response = await request.post('/api/v1/playlists', { data: { name }, headers: UNDO });
	expect(response.ok(), `create ${name}: ${response.status()} ${await response.text()}`).toBe(true);
	const body = (await response.json()) as { playlist_id: string };
	created.push(body.playlist_id);
	return body.playlist_id;
}

async function organize(
	request: APIRequestContext,
	id: string,
	change: Record<string, unknown>
): Promise<void> {
	const response = await request.put(`/api/v1/playlists/${encodeURIComponent(id)}/organization`, {
		data: change,
		headers: UNDO
	});
	expect(response.ok(), `organize ${id}: ${response.status()} ${await response.text()}`).toBe(true);
}

async function orgRows(request: APIRequestContext): Promise<OrgRow[]> {
	const response = await request.get('/api/v1/playlist-tree/organization');
	expect(response.ok()).toBe(true);
	return ((await response.json()) as { rows: OrgRow[] }).rows;
}

async function parentOf(
	request: APIRequestContext,
	id: string
): Promise<string | null | undefined> {
	return (await orgRows(request)).find((row) => row.playlist_id === id)?.parent_id;
}

async function deleteList(request: APIRequestContext, id: string): Promise<void> {
	const path = `/api/v1/playlists/${encodeURIComponent(id)}`;
	const read = await request.get(path);
	if (read.status() === 404) return;
	const etag = read.headers()['etag'] ?? '';
	const response = await request.delete(path, { headers: { ...UNDO, 'If-Match': etag } });
	expect([200, 204, 404], `delete ${id}: ${await response.text()}`).toContain(response.status());
}

/**
 * The tree's HTML5 drag, dispatched as real DragEvents sharing one DataTransfer
 * (the playlist-move.spec.ts pattern): headless Chromium does not start a
 * native drag from mouse moves, so this is the reliable way to run the real
 * dragstart, dragover and drop handlers. `yFraction` picks the drop place on
 * the target row (top third before, middle third into a folder).
 */
async function dragRow(source: Locator, target: Locator, yFraction: number): Promise<void> {
	await source.scrollIntoViewIfNeeded();
	const targetHandle = await target.elementHandle();
	await source.evaluate(
		(sourceEl, { targetEl, fraction }) => {
			if (!(targetEl instanceof HTMLElement)) throw new Error('drag target is not an element');
			const dt = new DataTransfer();
			const box = targetEl.getBoundingClientRect();
			const at = { clientX: box.left + 20, clientY: box.top + box.height * fraction };
			sourceEl.dispatchEvent(
				new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt })
			);
			for (const type of ['dragenter', 'dragover', 'drop']) {
				targetEl.dispatchEvent(
					new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt, ...at })
				);
			}
			sourceEl.dispatchEvent(
				new DragEvent('dragend', { bubbles: true, cancelable: true, dataTransfer: dt })
			);
		},
		{ targetEl: targetHandle, fraction: yFraction }
	);
}

function row(page: Page, id: string, depth: number): Locator {
	return page.locator(
		`[data-testid="playlist-row"][data-playlist-id="${id}"][data-depth="${depth}"]`
	);
}

test.afterAll(async ({ request }) => {
	// Children first, so no delete is refused for a non-empty folder.
	for (const id of [...created].reverse()) await deleteList(request, id);
});

test('folders and nested sub-lists open, collapse, move and create in the sidebar', async ({
	page,
	request
}) => {
	test.setTimeout(90_000);
	const ids = {
		folder: await createList(request, NAMES.folder),
		subA: await createList(request, NAMES.subA),
		subB: await createList(request, NAMES.subB),
		nested: await createList(request, NAMES.nested),
		nestedList: await createList(request, NAMES.nestedList)
	};
	await organize(request, ids.folder, { kind: 'folder' });
	await organize(request, ids.nested, { kind: 'folder' });
	await organize(request, ids.subA, { parent_id: ids.folder });
	await organize(request, ids.subB, { parent_id: ids.folder });
	await organize(request, ids.nested, { parent_id: ids.folder });
	await organize(request, ids.nestedList, { parent_id: ids.nested });

	await page.addInitScript((key) => {
		window.localStorage.setItem(key, JSON.stringify({ hide_broken_links: false }));
	}, PREFS_STORAGE_KEY);
	await page.goto('/performance?playlist=all');
	await expect(page.getByTestId('playlist-tree-panel')).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);

	const folderRow = row(page, ids.folder, 0);
	const allRow = row(page, ids.folder, 1);

	await test.step('R-FOLD-1: the folder is a depth 0 row and its children are hidden until opened', async () => {
		await expect(folderRow).toBeVisible({ timeout: 15_000 });
		await expect(folderRow).toHaveAttribute('data-node-kind', 'folder');
		await expect(folderRow.getByTestId('playlist-folder-chevron')).toHaveAttribute(
			'aria-expanded',
			'false'
		);
		await expect(row(page, ids.subA, 1)).toHaveCount(0);
		await expect(row(page, ids.nested, 1)).toHaveCount(0);
		await expect(allRow).toHaveCount(0);
	});

	await test.step('R-FOLD-2: clicking the folder name selects its All and shows sub-lists and the nested folder', async () => {
		await folderRow.locator('.name').click();
		await expect(allRow).toBeVisible();
		await expect(allRow).toHaveText(/All/);
		await expect(allRow).toHaveClass(/\bselected\b/);
		await expect(row(page, ids.subA, 1)).toBeVisible();
		await expect(row(page, ids.subB, 1)).toBeVisible();
		await expect(row(page, ids.nested, 1)).toHaveAttribute('data-node-kind', 'folder');
		await expect(row(page, ids.nestedList, 2)).toHaveCount(0);
	});

	await test.step('R-FOLD-2: the chevron collapses the folder without changing the selected list', async () => {
		const chevron = folderRow.getByTestId('playlist-folder-chevron');
		await chevron.click();
		await expect(allRow).toHaveCount(0);
		await expect(row(page, ids.subA, 1)).toHaveCount(0);
		await chevron.click();
		await expect(allRow).toBeVisible();
		await expect(allRow).toHaveClass(/\bselected\b/);
	});

	await test.step('R-FOLD-5: dragging a sub-list out to the root and back in rewrites its parent', async () => {
		await expect(row(page, ids.subA, 1)).toBeVisible();
		// The top third of the folder row is 'before' it, which is the root.
		await dragRow(row(page, ids.subA, 1), folderRow, 0.15);
		await expect.poll(() => parentOf(request, ids.subA)).toBeNull();
		await expect(row(page, ids.subA, 0)).toBeVisible();

		await dragRow(row(page, ids.subA, 0), folderRow, 0.5);
		await expect.poll(() => parentOf(request, ids.subA)).toBe(ids.folder);
		await expect(row(page, ids.subA, 1)).toBeVisible();
	});
});

test('New sub-list from a folder menu adds a child that starts in inline rename', async ({
	page,
	request
}) => {
	test.setTimeout(60_000);
	const folderId = await createList(request, `${TAG} Menu Folder`);
	await organize(request, folderId, { kind: 'folder' });
	await page.addInitScript((key) => {
		window.localStorage.setItem(key, JSON.stringify({ hide_broken_links: false }));
	}, PREFS_STORAGE_KEY);
	await page.goto('/performance?playlist=all');
	await expect(page.getByTestId('playlist-tree-panel')).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	const folderRow = row(page, folderId, 0);
	await expect(folderRow).toBeVisible({ timeout: 15_000 });
	const ids = { folder: folderId };

	await test.step('R-FOLD-1: New sub-list from the folder menu adds a child in inline rename', async () => {
		const before = new Set((await orgRows(request)).map((r) => r.playlist_id));
		await folderRow.click({ button: 'right' });
		await page.getByRole('menuitem', { name: 'New sub-list', exact: true }).click();
		let newId = '';
		await expect
			.poll(async () => {
				const fresh = (await orgRows(request)).find(
					(r) => !before.has(r.playlist_id) && r.parent_id === ids.folder
				);
				newId = fresh?.playlist_id ?? '';
				return newId;
			})
			.not.toBe('');
		created.push(newId);
		const child = row(page, newId, 1);
		await expect(child).toBeVisible();
		await expect(child.getByRole('textbox', { name: 'Rename playlist' })).toBeFocused();
		await page.keyboard.press('Escape');
	});
});

test('New sub-list in a folder pinned closed opens it and keeps the typed name', async ({
	page,
	request
}) => {
	test.setTimeout(60_000);
	const folderId = await createList(request, `${TAG} Closed Folder`);
	await organize(request, folderId, { kind: 'folder' });
	await page.addInitScript((key) => {
		window.localStorage.setItem(key, JSON.stringify({ hide_broken_links: false }));
	}, PREFS_STORAGE_KEY);
	await page.goto('/performance?playlist=all');
	await expect(page.getByTestId('playlist-tree-panel')).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	const folderRow = row(page, folderId, 0);
	await expect(folderRow).toBeVisible({ timeout: 15_000 });
	const chevron = folderRow.getByTestId('playlist-folder-chevron');
	await chevron.click();
	await chevron.click();
	await expect(chevron).toHaveAttribute('aria-expanded', 'false');

	const before = new Set((await orgRows(request)).map((r) => r.playlist_id));
	await folderRow.click({ button: 'right' });
	await page.getByRole('menuitem', { name: 'New sub-list', exact: true }).click();
	let newId = '';
	await expect
		.poll(async () => {
			const fresh = (await orgRows(request)).find(
				(r) => !before.has(r.playlist_id) && r.parent_id === folderId
			);
			newId = fresh?.playlist_id ?? '';
			return newId;
		})
		.not.toBe('');
	created.push(newId);
	const child = row(page, newId, 1);
	await expect(child).toBeVisible();
	const box = child.getByRole('textbox', { name: 'Rename playlist' });
	await expect(box).toBeFocused();
	const name = `${TAG} Typed`;
	await box.fill(name);
	await page.keyboard.press('Enter');
	await expect(child).toContainText(name);
	await expect(chevron).toHaveAttribute('aria-expanded', 'true');
});

test('A sub-list made in a folder stays visible after clicking All Tracks', async ({
	page,
	request
}) => {
	test.setTimeout(60_000);
	const folderId = await createList(request, `${TAG} Stay Open Folder`);
	await organize(request, folderId, { kind: 'folder' });
	await page.addInitScript((key) => {
		window.localStorage.setItem(key, JSON.stringify({ hide_broken_links: false }));
	}, PREFS_STORAGE_KEY);
	await page.goto('/performance?playlist=all');
	await expect(page.getByTestId('playlist-tree-panel')).toBeVisible({ timeout: 30_000 });
	await waitForPerformanceIpc(page);
	const folderRow = row(page, folderId, 0);
	await expect(folderRow).toBeVisible({ timeout: 15_000 });

	const before = new Set((await orgRows(request)).map((r) => r.playlist_id));
	await folderRow.click({ button: 'right' });
	await page.getByRole('menuitem', { name: 'New sub-list', exact: true }).click();
	let newId = '';
	await expect
		.poll(async () => {
			const fresh = (await orgRows(request)).find(
				(r) => !before.has(r.playlist_id) && r.parent_id === folderId
			);
			newId = fresh?.playlist_id ?? '';
			return newId;
		})
		.not.toBe('');
	created.push(newId);
	const child = row(page, newId, 1);
	await expect(child.getByRole('textbox', { name: 'Rename playlist' })).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(child).toBeVisible();

	await page.getByTestId('playlist-all-tracks').click();
	await expect(child).toBeVisible();
	await expect(folderRow.getByTestId('playlist-folder-chevron')).toHaveAttribute(
		'aria-expanded',
		'true'
	);
});
