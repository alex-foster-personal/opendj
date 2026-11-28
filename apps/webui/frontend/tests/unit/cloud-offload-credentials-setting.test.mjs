import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * OFFLOAD-16557: Settings > Cloud offload sets the R2 credentials in the app.
 *
 * Regression lines:
 * - if the row is gone then a Finder-launched app has nowhere to set R2 credentials
 * - if a blank secret is sent then saving the bucket alone wipes the stored secret
 * - if the not-set-up toast stops naming Settings > Cloud offload then the owner cannot find it
 */

test('the Cloud offload row is live in the CloudSync group', async () => {
	const { SETTINGS_CATALOG } = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const row = SETTINGS_CATALOG.find((s) => s.id === 'cloud_offload.credentials');
	assert.ok(row, 'if the row is gone then credentials cannot be set in the app');
	assert.equal(row.label, 'Cloud offload');
	assert.equal(row.implemented, true);
	assert.equal(row.control.kind, 'cloud_offload_credentials');
});

test('a blank secret is omitted so the stored one is kept and never round-trips', async () => {
	const { credentialsPatch, testResultLine } = await loadTypeScriptModule(
		'src/lib/offload/api-offload-credentials.ts'
	);
	assert.deepEqual(credentialsPatch({ accountId: ' a ', keyId: 'k', bucket: 'b', secret: '  ' }), {
		account_id: 'a',
		access_key_id: 'k',
		bucket: 'b'
	});
	assert.equal(
		credentialsPatch({ accountId: 'a', keyId: 'k', bucket: 'b', secret: 's1' }).secret_access_key,
		's1'
	);
	assert.match(testResultLine({ ok: true, bucket: 'b' }), /^Connected/);
	assert.equal(
		testResultLine({ ok: false, error: 'AccessDenied: no' }),
		'Failed: AccessDenied: no'
	);
});

test('the not-set-up toast says where to set the credentials', async () => {
	const { OFFLOAD_SET_UP_WHERE } = await loadTypeScriptModule('src/lib/offload/offload-reason.ts');
	assert.match(OFFLOAD_SET_UP_WHERE, /Settings > Cloud offload/);
	const ops = readFileSync('src/lib/offload/offload-ops.svelte.ts', 'utf8');
	assert.match(ops, /OFFLOAD_SET_UP_WHERE/);
});

// requirement OFFLOAD-16579: every line under the Cloud offload row names fields by their on-screen labels.
test('a 422 names the field by its label and gives the reason, not the bare status text', async () => {
	const { credentialsErrorLine } = await loadTypeScriptModule(
		'src/lib/offload/api-offload-credentials.ts'
	);
	const err = Object.assign(new Error('Unprocessable Entity'), {
		name: 'ApiError',
		status: 422,
		body: {
			detail: [{ loc: ['body', 'account_id'], msg: 'String should have at most 256 characters' }]
		}
	});
	assert.equal(credentialsErrorLine(err), 'Account ID: String should have at most 256 characters');
	assert.equal(credentialsErrorLine(new Error('boom')), 'boom');
});

test('a test with a missing field names it by label, the CLI error text is untouched', async () => {
	const { testResultLine } = await loadTypeScriptModule(
		'src/lib/offload/api-offload-credentials.ts'
	);
	assert.equal(
		testResultLine({
			ok: false,
			error: 'OFFLOAD_CREDENTIALS_MISSING: Missing required env vars: R2_SECRET_ACCESS_KEY.',
			missing: ['R2_SECRET_ACCESS_KEY']
		}),
		'Failed: Secret access key is not set.'
	);
	assert.equal(
		testResultLine({ ok: false, error: 'x', missing: ['R2_ACCOUNT_ID', 'MUSIC_DJ_AUDIO_BUCKET'] }),
		'Failed: Account ID and Bucket are not set.'
	);
});

test('Save says Nothing to save when nothing changed, and Secret kept when the secret was blank', async () => {
	const { saveChanges, saveResultLine } = await loadTypeScriptModule(
		'src/lib/offload/api-offload-credentials.ts'
	);
	const stored = { accountId: 'a', keyId: 'k', bucket: 'b' };
	assert.equal(
		saveChanges(
			{ accountId: '', keyId: '', bucket: '', secret: '' },
			{ accountId: '', keyId: '', bucket: '' }
		),
		false
	);
	assert.equal(saveChanges({ ...stored, secret: '   ' }, stored), false);
	assert.equal(saveChanges({ ...stored, bucket: 'b2', secret: '' }, stored), true);
	assert.equal(saveChanges({ ...stored, secret: 's' }, stored), true);
	assert.equal(saveResultLine(false, { secret: '', secretSet: true }), 'Nothing to save.');
	assert.equal(saveResultLine(true, { secret: '', secretSet: true }), 'Saved. Secret kept.');
	assert.equal(
		saveResultLine(true, { secret: ' ', secretSet: false }),
		'Saved. No secret access key is set yet.'
	);
	assert.equal(saveResultLine(true, { secret: 's', secretSet: true }), 'Saved.');
});

/**
 * Test connection with unsaved edits saves them first, so the test uses what the fields show.
 *
 * Regression lines:
 * - if Test connection skips the save when fields were edited then it reports typed values as not set
 * - if Test connection saves when nothing changed then it rewrites settings for no reason
 */
test('Test connection saves unsaved edits first and only then', async () => {
	const { testConnectionNeedsSave, testAfterSaveLine } = await loadTypeScriptModule(
		'src/lib/offload/api-offload-credentials.ts'
	);
	const stored = { accountId: '', keyId: '', bucket: '' };
	const typed = { accountId: 'a', keyId: 'k', bucket: 'b', secret: 's' };
	assert.equal(
		testConnectionNeedsSave(typed, stored),
		true,
		'if Test connection skips the save when fields were edited then it reports typed values as not set'
	);
	assert.equal(
		testConnectionNeedsSave({ ...stored, secret: '' }, stored),
		false,
		'if Test connection saves when nothing changed then it rewrites settings for no reason'
	);
	assert.equal(
		testAfterSaveLine(true, { ok: true, bucket: 'b' }),
		'Saved. Connected: bucket b answered.'
	);
	assert.equal(testAfterSaveLine(false, { ok: false, error: 'x' }), 'Failed: x');
});
