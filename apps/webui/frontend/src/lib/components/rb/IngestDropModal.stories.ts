import type { Meta, StoryObj } from '@storybook/sveltekit';
import { http, HttpResponse } from 'msw';

import type { IngestConfig, UploadFileResult, UploadOut } from '$lib/rb/api-ingest';

import { contracts } from './IngestDropModal.contract';
import { DECIDE_ERROR, FILENAME } from './IngestDropModal.contract';
import IngestDropModal from './IngestDropModal.svelte';
import IngestDropModalStoryDock from './IngestDropModalStoryDock.svelte';

/**
 * Ingest drop modal duplicate-decision failures (issue #12215). No ingest sandbox
 * recording exists in src/sandbox/recordings.json; MSW bodies are synthesized here.
 */
const dupTitle = 'Night Drive';
const DUPLICATE_OF: NonNullable<UploadFileResult['duplicate_of']> = {
	stable_id: 'fixture-night-drive',
	title: dupTitle,
	artist: null,
	method: 'chromaprint',
	score: 0.92
};

const INGEST_CONFIG: IngestConfig = {
	path: 'private-path-redacted',
	steps: [
		{
			id: 'analysis',
			label: 'Run analysis on staged files',
			enabled: true,
			default_enabled: true,
			requires_rb_row: false,
			hint: 'BPM, key, beatgrid'
		},
		{
			id: 'stems',
			label: 'Extract stems',
			enabled: false,
			default_enabled: false,
			requires_rb_row: true,
			hint: 'after Rekordbox import'
		},
		{
			id: 'vocals',
			label: 'Extract vocals',
			enabled: false,
			default_enabled: false,
			requires_rb_row: true,
			hint: 'after Rekordbox import'
		}
	]
};

function uploadOutForBatch(batch: string): UploadOut {
	const row: UploadFileResult = {
		filename: FILENAME,
		staged_path: `private-path-redacted/${batch}/${FILENAME}`,
		skipped_duplicate: false,
		verdict: 'possible_duplicate',
		duplicate_of: DUPLICATE_OF,
		duration_s: 241.5,
		fingerprint_method: 'chromaprint',
		unchecked_library_tracks: []
	};
	return {
		batch,
		dest_dir: `private-path-redacted/${batch}`,
		results: [row]
	};
}

const decideFailHandler = http.post('/api/v1/ingest/upload/decide', () =>
	HttpResponse.json({ detail: DECIDE_ERROR }, { status: 409 })
);

const ingestHandlers = [
	http.get('/api/v1/settings', () => HttpResponse.json({ groups: [] })),
	http.get('/api/v1/ingest/config', () => HttpResponse.json(INGEST_CONFIG)),
	http.post('/api/v1/ingest/upload', async ({ request }) => {
		const form = await request.formData();
		const batch = String(form.get('batch') ?? 'drop-contract-batch');
		return HttpResponse.json(uploadOutForBatch(batch));
	}),
	decideFailHandler,
	http.post('/api/v1/client-errors', () => new HttpResponse(null, { status: 204 }))
];

const meta = {
	title: 'Contracts/Root/IngestDropModal',
	component: IngestDropModal,
	tags: ['autodocs'],
	parameters: {
		layout: 'fullscreen',
		msw: {
			handlers: ingestHandlers
		}
	},
	decorators: [() => ({ Component: IngestDropModalStoryDock })]
} satisfies Meta<typeof IngestDropModal>;

export default meta;
type Story = StoryObj<typeof meta>;

export const AcceptFails: Story = contracts.AcceptFails;
export const RejectFails: Story = contracts.RejectFails;
