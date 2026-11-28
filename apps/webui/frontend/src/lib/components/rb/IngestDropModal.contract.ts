import { expect, userEvent, waitFor, within } from 'storybook/test';

/**
 * IngestDropModal duplicate-decision failure contracts (issue #12215).
 * MSW in IngestDropModal.stories.ts intercepts the real ingest client; no production stubs.
 */

export const FILENAME = 'Night Drive.mp3';

/** String detail returned by the decide MSW handler (matches ingest_upload.py 409 wording). */
export const DECIDE_ERROR = `'${FILENAME}' already staged`;

async function openModalWithPossibleDuplicate(
	canvasElement: HTMLElement
): Promise<ReturnType<typeof within>> {
	const dt = new DataTransfer();
	dt.items.add(new File([new Uint8Array([0xff, 0xfb])], FILENAME, { type: 'audio/mpeg' }));
	if (!Array.from(dt.types).includes('Files')) {
		Object.defineProperty(dt, 'types', { value: ['Files'], configurable: true });
	}
	const view = canvasElement.ownerDocument.defaultView ?? window;
	view.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));

	const canvas = within(canvasElement);
	await canvas.findByTestId('ingest-modal');
	await userEvent.click(canvas.getByTestId('ingest-run'));
	await waitFor(() => expect(canvas.getByTestId('ingest-dup-accept')).toBeEnabled());
	return canvas;
}

function findErrorHeadline(
	doc: Document,
	prefix: 'accept failed:' | 'reject failed:'
): HTMLElement | undefined {
	const hit = [...doc.querySelectorAll('.toast-stack .toast.error .toast-headline')].find(
		(el) => el.textContent?.includes(prefix) && el.textContent?.includes('already staged')
	);
	return hit instanceof HTMLElement ? hit : undefined;
}

async function assertDupRowStillActionable(canvas: ReturnType<typeof within>): Promise<void> {
	await expect(canvas.getByText(/possible dup:/)).toBeVisible();
	await expect(canvas.getByTestId('ingest-dup-accept')).toBeEnabled();
	await expect(canvas.getByTestId('ingest-dup-reject')).toBeEnabled();
}

async function assertBusyCleared(canvas: ReturnType<typeof within>): Promise<void> {
	await expect(canvas.getByRole('button', { name: 'Close' })).toBeEnabled();
	await expect(canvas.queryByTestId('ingest-run')).toBeNull();
}

export const contracts = {
	AcceptFails: {
		play: async ({ canvasElement }: { canvasElement: HTMLElement }) => {
			const canvas = await openModalWithPossibleDuplicate(canvasElement);
			const doc = canvasElement.ownerDocument;

			await userEvent.click(canvas.getByTestId('ingest-dup-accept'));
			await waitFor(() => {
				expect(findErrorHeadline(doc, 'accept failed:')).toBeDefined();
			});

			await assertDupRowStillActionable(canvas);
			await assertBusyCleared(canvas);

			await userEvent.click(canvas.getByTestId('ingest-dup-accept'));
			await waitFor(() => expect(canvas.getByTestId('ingest-dup-accept')).toBeEnabled());
		}
	},
	RejectFails: {
		play: async ({ canvasElement }: { canvasElement: HTMLElement }) => {
			const canvas = await openModalWithPossibleDuplicate(canvasElement);
			const doc = canvasElement.ownerDocument;

			await userEvent.click(canvas.getByTestId('ingest-dup-reject'));
			await waitFor(() => {
				expect(findErrorHeadline(doc, 'reject failed:')).toBeDefined();
			});

			await assertDupRowStillActionable(canvas);
			await assertBusyCleared(canvas);

			await userEvent.click(canvas.getByTestId('ingest-dup-reject'));
			await waitFor(() => expect(canvas.getByTestId('ingest-dup-reject')).toBeEnabled());
		}
	}
};
