/**
 * Headed e2e for playlist create / duplicate / delete in the tree (#168).
 *
 * Acceptance:
 * - [if] create does not appear in both tree and GET /api/v1/playlists [then stop]
 * - [if] duplicate does not appear as "<name> (copy)" in tree and API [then stop]
 * - [if] reload drops either playlist [then stop]
 * - [if] delete leaves a row behind in tree or API [then stop]
 */
import { expect, test, type Page } from '@playwright/test';

const TREE = '[data-testid="playlist-tree"]';
const ROW = '[data-testid="playlist-row"]';

async function _playlistNames(page: Page): Promise<string[]> {
	const response = await page.request.get('/api/v1/playlists');
	expect(response.ok()).toBeTruthy();
	const body = (await response.json()) as Array<{ name?: unknown }>;
	return body
		.map((row) => (typeof row.name === 'string' ? row.name : null))
		.filter((name): name is string => name !== null);
}

async function _deleteByName(page: Page, name: string): Promise<void> {
	const response = await page.request.get('/api/v1/playlists');
	if (!response.ok()) return;
	const rows = (await response.json()) as Array<{ playlist_id?: unknown; name?: unknown }>;
	const match = rows.find((row) => row.name === name);
	if (match === undefined || typeof match.playlist_id !== 'string') return;
	const detail = await page.request.get(`/api/v1/playlists/${match.playlist_id}`);
	if (!detail.ok()) return;
	const etag = detail.headers().etag;
	if (etag === undefined || etag === '') return;
	await page.request.delete(`/api/v1/playlists/${match.playlist_id}`, {
		headers: { 'If-Match': etag }
	});
}

function _playlistRow(page: Page, name: string) {
	return page.locator(ROW).filter({ has: page.getByText(name, { exact: true }) });
}

function _deleteDialog(page: Page) {
	return page.getByRole('dialog', { name: 'Delete playlist' });
}

async function _createPlaylistViaUi(page: Page, name: string): Promise<void> {
	await page.locator('[data-testid="playlist-folder"]').getByTitle('Create playlist').click();
	const renameInput = page.getByRole('textbox', { name: 'Rename playlist' });
	await expect(renameInput).toBeVisible();
	await renameInput.fill(name);
	await renameInput.press('Enter');
	await expect(_playlistRow(page, name)).toBeVisible();
	expect(await _playlistNames(page)).toContain(name);
}

async function _openDeleteDialog(page: Page, name: string) {
	await _playlistRow(page, name).getByTitle('Delete playlist').click();
	const dialog = _deleteDialog(page);
	await expect(dialog).toBeVisible();
	await expect(dialog).toContainText(`Delete playlist "${name}"?`);
	return dialog;
}

async function _confirmDeleteDialog(page: Page, dialog: ReturnType<typeof _deleteDialog>) {
	await dialog.getByRole('button', { name: 'Delete', exact: true }).click();
	await expect(dialog).toBeHidden();
}

async function _deleteViaUi(page: Page, name: string): Promise<void> {
	const dialog = await _openDeleteDialog(page, name);
	await _confirmDeleteDialog(page, dialog);
}

async function _cancelDeleteViaUi(page: Page, name: string): Promise<void> {
	const dialog = await _openDeleteDialog(page, name);
	await dialog.getByRole('button', { name: 'Cancel' }).click();
	await expect(dialog).toBeHidden();
}

async function _gotoPerformanceTree(page: Page): Promise<void> {
	await page.goto('/performance');
	await expect(page.locator(TREE)).toBeVisible({ timeout: 30_000 });
	await expect(page.locator(ROW).first()).toBeVisible({ timeout: 30_000 });
}

// [if] a user confirms deletion in the rendered dialog [then] the row and API entry disappear, [else stop].
test('playlist delete: confirm in rendered dialog removes playlist', async ({ page }) => {
	const name = `Playlist delete confirm ${Date.now()}`;
	try {
		await _gotoPerformanceTree(page);
		await _createPlaylistViaUi(page, name);
		await _deleteViaUi(page, name);
		await expect(_playlistRow(page, name)).toHaveCount(0);
		expect(await _playlistNames(page)).not.toContain(name);
	} finally {
		await _deleteByName(page, name);
	}
});

// [if] a user cancels deletion in the rendered dialog [then] the row and API entry remain, [else stop].
test('playlist delete: cancel in rendered dialog keeps playlist', async ({ page }) => {
	const name = `Playlist delete cancel ${Date.now()}`;
	try {
		await _gotoPerformanceTree(page);
		await _createPlaylistViaUi(page, name);
		await _cancelDeleteViaUi(page, name);
		await expect(_playlistRow(page, name)).toBeVisible();
		expect(await _playlistNames(page)).toContain(name);
	} finally {
		await _deleteByName(page, name);
	}
});

// [if] a playlist was deleted through the dialog [then] reload keeps it out of the visible tree, [else stop].
test('playlist delete: reload omits deleted playlist from tree', async ({ page }) => {
	const name = `Playlist delete reload ${Date.now()}`;
	try {
		await _gotoPerformanceTree(page);
		await _createPlaylistViaUi(page, name);
		await _deleteViaUi(page, name);
		await page.reload();
		await expect(page.locator(TREE)).toBeVisible({ timeout: 30_000 });
		await expect(_playlistRow(page, name)).toHaveCount(0);
		expect(await _playlistNames(page)).not.toContain(name);
	} finally {
		await _deleteByName(page, name);
	}
});

test('playlist tree: create, duplicate, reload persistence, and delete', async ({ page }) => {
	const baseName = `Playlist CRUD ${Date.now()}`;
	const copyName = `${baseName} (copy)`;

	try {
		await _gotoPerformanceTree(page);

		await _createPlaylistViaUi(page, baseName);

		await _playlistRow(page, baseName).click({ button: 'right' });
		await page.getByRole('menuitem', { name: 'Duplicate', exact: true }).click();
		await expect(_playlistRow(page, copyName)).toBeVisible();
		expect(await _playlistNames(page)).toContain(copyName);

		await page.reload();
		await expect(page.locator(TREE)).toBeVisible({ timeout: 30_000 });
		await expect(_playlistRow(page, baseName)).toBeVisible();
		await expect(_playlistRow(page, copyName)).toBeVisible();
		const afterReload = await _playlistNames(page);
		expect(afterReload).toContain(baseName);
		expect(afterReload).toContain(copyName);

		await _deleteViaUi(page, baseName);
		await expect(_playlistRow(page, baseName)).toHaveCount(0);
		expect(await _playlistNames(page)).not.toContain(baseName);
		await expect(_playlistRow(page, copyName)).toBeVisible();

		await _deleteViaUi(page, copyName);
		await expect(_playlistRow(page, copyName)).toHaveCount(0);
		expect(await _playlistNames(page)).not.toContain(copyName);
	} finally {
		await _deleteByName(page, baseName);
		await _deleteByName(page, copyName);
	}
});
