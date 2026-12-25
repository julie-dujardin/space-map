import { toast, type ExternalToast } from 'svelte-sonner';

/** Lifetime of a toast for one event, when it carries a sentence the reader did
 *  not ask for. Long enough to read, and to outlive a load that keeps the main
 *  thread busy. */
export const READ_MS = 15_000;

/** What each lasting toast is about, by id, for as long as its state lasts.
 *  `closed`: the reader took the toast away. */
const live = new Map<string, { about: Set<string>; closed: boolean }>();

/**
 * Shows a state for as long as it lasts: until {@link endLastingToast}, or until
 * the reader closes it. A repeat updates the toast in place, and brings back a
 * closed one. For a state that repeats itself as it goes on, `about` says what it
 * holds: a closed toast then waits for something new, or for the state to end and
 * start again.
 */
export function showLastingToast(
	type: 'info' | 'warning' | 'error',
	id: string,
	message: string,
	options: Pick<ExternalToast, 'description' | 'action'> & { about?: string[] } = {}
): void {
	const { about, ...rest } = options;
	const before = live.get(id);
	const closed = before?.closed === true && about?.every((s) => before.about.has(s)) === true;
	const state = { about: new Set(about), closed };
	live.set(id, state);
	if (closed) return;
	toast[type](message, {
		...rest,
		id,
		duration: Number.POSITIVE_INFINITY,
		// Sonner calls this for an ended toast too, whose state is gone by then.
		onDismiss: () => {
			if (live.get(id) === state) state.closed = true;
		}
	});
}

/** Lets the next report bring the toast back, if the reader closed it. */
export function forgetClosedToast(id: string): void {
	if (live.get(id)?.closed) live.delete(id);
}

export function endLastingToast(id: string): void {
	live.delete(id);
	toast.dismiss(id);
}
