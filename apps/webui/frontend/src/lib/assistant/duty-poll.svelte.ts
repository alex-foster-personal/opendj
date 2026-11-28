import { getPlan, listLiveDuties, type OjDuty, type OjPlan } from './duties-api';

export const DUTY_POLL_MS = 3000;

/** Read duties and plan independently; a failed read retains the last successful value. */
export function createDutyPoll(isOpen: () => boolean) {
	let duties = $state.raw<OjDuty[]>([]);
	let plan = $state.raw<OjPlan | null>(null);
	let dutyError = $state<string | null>(null);
	let planError = $state<string | null>(null);
	let loaded = $state(false);
	let generation = $state(0);
	let now = $state(Date.now());
	let requested = 0;
	let readNow: (() => number) | null = null;

	$effect(() => {
		if (!isOpen()) return;
		let probe: AbortController | null = null;
		let pending = false;
		const read = (): number => {
			probe?.abort();
			const controller = new AbortController();
			probe = controller;
			const request = ++requested;
			pending = true;
			const current = (): boolean => !controller.signal.aborted && request === requested;
			now = Date.now();
			void listLiveDuties(controller.signal)
				.then(
					(liveDuties) => {
						if (!current()) return;
						if (
							!Array.isArray(liveDuties) ||
							liveDuties.some(
								(duty) => !duty || typeof duty.id !== 'string' || duty.state !== 'live'
							)
						) {
							dutyError = 'GET duties returned an invalid live duty list';
							return;
						}
						duties = liveDuties;
						loaded = true;
						generation = request;
						dutyError = null;
					},
					(failure: unknown) => {
						if (current()) dutyError = failure instanceof Error ? failure.message : String(failure);
					}
				)
				.finally(() => {
					if (current()) pending = false;
				});
			void getPlan(controller.signal).then(
				(currentPlan) => {
					if (!current()) return;
					plan = currentPlan;
					planError = null;
				},
				(failure: unknown) => {
					if (current()) planError = failure instanceof Error ? failure.message : String(failure);
				}
			);
			return request;
		};
		readNow = read;
		read();
		const timer = setInterval(() => {
			if (!pending) read();
		}, DUTY_POLL_MS);
		return () => {
			readNow = null;
			clearInterval(timer);
			probe?.abort();
		};
	});

	return {
		get duties() {
			return duties;
		},
		get plan() {
			return plan;
		},
		get error() {
			return dutyError ?? planError;
		},
		get dutyError() {
			return dutyError;
		},
		get loaded() {
			return loaded;
		},
		get generation() {
			return generation;
		},
		get now() {
			return now;
		},
		/** The returned generation lets consumers reject snapshots older than a newly observed duty. */
		refresh(): number {
			return readNow?.() ?? requested + 1;
		}
	};
}
