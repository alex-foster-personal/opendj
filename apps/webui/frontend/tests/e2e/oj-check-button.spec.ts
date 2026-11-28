/**
 * requirement: OJ-17088
 * Coverage uses real temporary watch-only duties and the real engine conversation writer.
 * The restored set_run records are synthesized setup, not evidence of a model starting work.
 * No assistant, press, duty, mirror or command endpoint is intercepted; no paid model runs.
 *
 * [if] Check cannot repeat through mouse and agent [then] fail, [else stop].
 * [if] replacing or cancelling a duty leaves Check without reload [then] fail, [else stop].
 * [if] reload changes a live Check id or its scoped mirror target [then] fail, [else stop].
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const DATA_DIR = fileURLToPath(new URL('./fixtures/root-playwright-data', import.meta.url));
const CHAT = '[data-testid="oj-chat"]';

interface Duty {
	id: string;
	line: string;
	state: 'live' | 'ended' | 'cancelled';
}

interface SnapshotButton {
	id: string;
	label: string;
	target: { tool: string; arguments: { duty_id: string } };
	status: string;
	message: string | null;
}

function seedSyntheticStart(duty: Duty, callId: string, title: string): void {
	const records = [
		{ kind: 'user', text: `Watch ${title}.` },
		{
			kind: 'event',
			event: {
				type: 'tool_call',
				gate: 'confirm',
				call: {
					id: callId,
					name: 'set_run',
					arguments: { playlist_id: 'coverage', watch_only: true }
				}
			}
		},
		{
			kind: 'event',
			event: {
				type: 'tool_result',
				call_id: callId,
				ok: true,
				error: null,
				result: { running: false, duty: { id: duty.id, line: duty.line, watch_only: true } }
			}
		},
		{ kind: 'event', event: { type: 'text', delta: `I am watching ${title}.` } },
		{ kind: 'event', event: { type: 'done', reason: 'stop' } }
	];
	// Write only the disposable root Playwright library. Never rewrite canonical fixtures.
	execFileSync(
		'uv',
		[
			'run',
			'--locked',
			'python',
			'-c',
			'from pathlib import Path; import json, sys; from apps.engine_core.assistant.conversation import append; ' +
				'data = Path(sys.argv[1]); assert data.name == "root-playwright-data" and (data / "state" / "state.db").is_file(); ' +
				'[append(data, record) for record in json.loads(sys.argv[2])]',
			DATA_DIR,
			JSON.stringify(records)
		],
		{ cwd: REPOSITORY_ROOT, stdio: 'pipe' }
	);
}

async function startDuty(
	request: APIRequestContext,
	trackId: string,
	title: string
): Promise<Duty> {
	const response = await request.post('/api/v1/assistant/duties', {
		data: { title, track_ids: [trackId], watch_only: true }
	});
	expect(response.status(), await response.text()).toBe(201);
	const duty = (await response.json()) as Duty;
	expect(duty.state).toBe('live');
	return duty;
}

async function openOj(page: Page): Promise<void> {
	await page.getByRole('button', { name: 'Open OJ', exact: true }).click();
	await expect(page.locator(CHAT)).toBeVisible();
}

async function buttons(page: Page): Promise<SnapshotButton[]> {
	const response = await page.request.get('/api/v1/state/ui-mirror');
	if (response.status() === 409) return [];
	expect(response.ok(), await response.text()).toBe(true);
	const state = (await response.json()) as {
		oj?: { conversation?: { buttons: SnapshotButton[] } };
	};
	return state.oj?.conversation?.buttons ?? [];
}

async function checkTarget(page: Page, dutyId: string): Promise<SnapshotButton> {
	await expect
		.poll(async () =>
			(await buttons(page)).filter(
				(button) => button.label === 'Check' && button.target.arguments?.duty_id === dutyId
			)
		)
		.toHaveLength(1);
	const button = (await buttons(page)).find(
		(button) => button.target.arguments?.duty_id === dutyId
	);
	expect(button).toBeDefined();
	return button!;
}

async function assertScopedAnswer(page: Page, dutyId: string, expected: string): Promise<void> {
	await expect
		.poll(async () => {
			const button = (await buttons(page)).find(
				(candidate) => candidate.target.arguments?.duty_id === dutyId
			);
			return button?.status === 'idle' && button.message === expected;
		})
		.toBe(true);
	const button = await checkTarget(page, dutyId);
	expect(button.target).toEqual({ tool: 'duty_list', arguments: { duty_id: dutyId } });
	expect(button.message!.split('\n').length).toBeLessThanOrEqual(2);
	expect(button.message!.length).toBeLessThanOrEqual(360);
	expect(button.message).toContain('Check coverage first');
	expect(button.message).not.toContain('Check coverage replacement');
	// Match the same inline answer shown under the owning reply, rather than the duty rail.
	await expect(
		page.locator(`${CHAT} [data-testid="oj-check-answer"]`).filter({ hasText: button.message! })
	).toHaveText(button.message!);
	await expect(
		page.getByRole('button', { name: `Check duty ${dutyId}`, exact: true })
	).toBeEnabled();
}

test('OJ-17088: restored Check repeats, survives reload and follows real duty replacement/cancellation', async ({
	page,
	request
}) => {
	test.setTimeout(90_000);
	const cleared = await request.delete('/api/v1/assistant/conversation');
	expect(cleared.ok(), await cleared.text()).toBe(true);
	const created: string[] = [];
	try {
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/performance?muted=1');
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		const track = page.locator('[data-testid="track-row"][data-stable-id]').first();
		await expect(track).toBeVisible();
		const trackId = await track.getAttribute('data-stable-id');
		expect(trackId).toBeTruthy();
		const first = await startDuty(request, trackId!, 'Check coverage first');
		created.push(first.id);
		seedSyntheticStart(first, 'check-coverage-first', 'Check coverage first');
		await page.reload();
		await openOj(page);
		const original = await checkTarget(page, first.id);
		const check = page.getByRole('button', { name: `Check duty ${first.id}`, exact: true });
		await expect(check).toHaveText('Check');
		const press = page.waitForResponse(
			(response) =>
				response.url().endsWith('/api/v1/assistant/press') && response.request().method() === 'POST'
		);
		await check.click();
		const response = await press;
		expect(response.ok(), await response.text()).toBe(true);
		expect(response.request().postDataJSON()).toEqual({
			tool: 'duty_list',
			arguments: { duty_id: first.id },
			confirm_delete: false
		});
		await assertScopedAnswer(
			page,
			first.id,
			((await response.json()) as { result: Duty }).result.line
		);
		const agentPress = page.waitForResponse(
			(answer) =>
				answer.url().endsWith('/api/v1/assistant/press') && answer.request().method() === 'POST'
		);
		await page.evaluate(
			(id) => window.musicDjToolsPerformance!.dispatch({ type: 'oj_press', id }),
			original.id
		);
		const agentResponse = await agentPress;
		expect(agentResponse.ok(), await agentResponse.text()).toBe(true);
		expect(agentResponse.request().postDataJSON()).toEqual(response.request().postDataJSON());
		await assertScopedAnswer(
			page,
			first.id,
			((await agentResponse.json()) as { result: Duty }).result.line
		);
		await page.reload();
		await openOj(page);
		expect((await checkTarget(page, first.id)).id).toBe(original.id);
		const replacement = await startDuty(request, trackId!, 'Check coverage replacement');
		created.push(replacement.id);
		await expect(check).toHaveCount(0, { timeout: 8_000 });
		await expect
			.poll(async () => (await buttons(page)).some((button) => button.id === original.id))
			.toBe(false);
		seedSyntheticStart(replacement, 'check-coverage-replacement', 'Check coverage replacement');
		await page.reload();
		await openOj(page);
		await checkTarget(page, replacement.id);
		const cancelled = await request.post(`/api/v1/assistant/duties/${replacement.id}/cancel`, {
			data: { reason: 'coverage complete' }
		});
		expect(cancelled.ok(), await cancelled.text()).toBe(true);
		await expect(
			page.getByRole('button', { name: `Check duty ${replacement.id}`, exact: true })
		).toHaveCount(0, { timeout: 8_000 });
		await expect
			.poll(async () => (await buttons(page)).filter((button) => button.label === 'Check'))
			.toHaveLength(0);
	} finally {
		for (const id of created) {
			const cancelled = await request.post(`/api/v1/assistant/duties/${id}/cancel`, {
				data: { reason: 'test cleanup' }
			});
			expect(cancelled.ok(), await cancelled.text()).toBe(true);
		}
		const removed = await request.delete('/api/v1/assistant/conversation');
		expect(removed.ok(), await removed.text()).toBe(true);
	}
});
