/** The Model button's words (OJ backlog B8). Pure: no fetch, so the panel's stories can use it. */
import type { ModelState } from './assistant-api';

/** The chosen model's label, or its id when it is not listed; "Model" before the route answers. */
export function modelButtonLabel(state: Pick<ModelState, 'model' | 'choices'> | null): string {
	if (state === null) return 'Model';
	return state.choices.find((choice) => choice.id === state.model)?.label ?? state.model;
}
