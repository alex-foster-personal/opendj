import { untrack } from 'svelte';
import { API_BASE } from '$lib/api/base';
import { createDutyPoll, DUTY_POLL_MS } from './duty-poll.svelte';
import { ojWorkKey, readOjWorkResult, type OjWorkRef, type OjWorkState } from './oj-work';

/** Watch only conversation-bound work. Unknown and failed reads never imply completion. */
export function createOjWorkPoll(
	isOpen: () => boolean,
	references: () => OjWorkRef[],
	dutyPoll: ReturnType<typeof createDutyPoll>
) {
	let states = $state.raw<Record<string, OjWorkState>>({});
	const minimumDutyGeneration = new Map<string, number>();
	const referenceSignature = $derived(
		JSON.stringify(
			[...new Map(references().map((ref) => [ojWorkKey(ref), ref])).values()].sort((left, right) =>
				ojWorkKey(left).localeCompare(ojWorkKey(right))
			)
		)
	);
	const refs = $derived(JSON.parse(referenceSignature) as OjWorkRef[]);
	let pollGeneration = 0;

	function reconcile(ref: OjWorkRef, result: unknown): void {
		const key = ojWorkKey(ref);
		if (!refs.some((item) => ojWorkKey(item) === key) || states[key]?.live === false) return;
		states = { ...states, [key]: readOjWorkResult(ref, result) };
	}

	$effect(() => {
		const open = isOpen();
		const currentRefs = refs;
		untrack(() => {
			const keys = new Set(currentRefs.map(ojWorkKey));
			states = Object.fromEntries(Object.entries(states).filter(([key]) => keys.has(key)));
			for (const key of minimumDutyGeneration.keys()) {
				if (!keys.has(key)) minimumDutyGeneration.delete(key);
			}
		});
		if (!open) return;
		const generation = ++pollGeneration;
		const controllers = new Map<string, AbortController>();
		untrack(() => {
			const newDuties = currentRefs.filter(
				(ref) => ref.kind === 'duty' && !minimumDutyGeneration.has(ojWorkKey(ref))
			);
			if (newDuties.length) {
				const minimum = dutyPoll.refresh();
				for (const ref of newDuties) minimumDutyGeneration.set(ojWorkKey(ref), minimum);
			}
		});
		const readJobs = (): void => {
			for (const ref of currentRefs) {
				const key = ojWorkKey(ref);
				if (ref.kind !== 'stems_job' || states[key]?.live === false) continue;
				if (controllers.has(key)) continue;
				const controller = new AbortController();
				controllers.set(key, controller);
				const current = (): boolean => !controller.signal.aborted && generation === pollGeneration;
				void fetch(`${API_BASE}/api/v1/stems/jobs/${encodeURIComponent(ref.id)}`, {
					signal: controller.signal
				})
					.then(async (response) => {
						if (!current()) return;
						if (response.status === 404) {
							states = {
								...states,
								[key]: { live: false, error: 'This job is no longer available.' }
							};
							return;
						}
						if (!response.ok) throw new Error(`GET stems job answered ${response.status}`);
						const result: unknown = await response.json();
						if (current()) reconcile(ref, result);
					})
					.catch((failure: unknown) => {
						if (!current() || states[key]?.live === false) return;
						states = {
							...states,
							[key]: {
								...states[key],
								live: true,
								error: failure instanceof Error ? failure.message : String(failure)
							}
						};
					})
					.finally(() => {
						if (controllers.get(key) === controller) controllers.delete(key);
					});
			}
		};
		untrack(readJobs);
		const timer = currentRefs.some((ref) => ref.kind === 'stems_job')
			? setInterval(readJobs, DUTY_POLL_MS)
			: null;
		return () => {
			pollGeneration++;
			if (timer !== null) clearInterval(timer);
			for (const controller of controllers.values()) controller.abort();
		};
	});

	$effect(() => {
		const currentRefs = refs;
		const loaded = dutyPoll.loaded;
		const generation = dutyPoll.generation;
		const duties = dutyPoll.duties;
		const error = dutyPoll.dutyError;
		if (!isOpen()) return;
		untrack(() => {
			for (const ref of currentRefs) {
				const key = ojWorkKey(ref);
				if (ref.kind !== 'duty' || states[key]?.live === false) continue;
				if (error) {
					states = { ...states, [key]: { ...states[key], live: true, error } };
				} else if (loaded && generation >= (minimumDutyGeneration.get(key) ?? Infinity)) {
					const duty = duties.find((item) => item.id === ref.id);
					if (duty) {
						try {
							reconcile(ref, duty);
						} catch (failure: unknown) {
							states = {
								...states,
								[key]: {
									...states[key],
									live: true,
									error: failure instanceof Error ? failure.message : String(failure)
								}
							};
						}
					} else states = { ...states, [key]: { live: false } };
				}
			}
		});
	});

	return {
		get states() {
			return states;
		},
		reconcile
	};
}
