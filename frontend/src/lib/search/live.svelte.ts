/** The search of a field: it runs as the reader types, and keeps a request that
 *  failed apart from one that found nothing. */

import { untrack } from 'svelte';
import { getLocale } from '#lib/paraglide/runtime.js';
import { endKeyHold } from './client';

/** Long enough that a one-letter keystroke doesn't fan out to the index. */
const MIN_QUERY = 2;
const DEBOUNCE_MS = 180;

export class LiveSearch<H> {
	query = $state('');
	/** The last answer. It stays up while the next one is on its way. */
	hits = $state.raw<H[]>([]);
	searching = $state(false);
	/** The request for the current query got no answer. */
	failed = $state(false);

	trimmed = $derived(this.query.trim());
	/** The query is long enough to run. */
	active = $derived.by(() => this.trimmed.length >= this.#minQuery);

	readonly #run: (query: string, locale: string) => Promise<H[]>;
	readonly #minQuery: number;
	/** Newest query wins: a stale answer is dropped, never shown over a newer one. */
	#token = 0;

	constructor(run: (query: string, locale: string) => Promise<H[]>, minQuery = MIN_QUERY) {
		this.#run = run;
		this.#minQuery = minQuery;

		$effect(() => {
			const query = this.trimmed;
			const locale = getLocale();
			const active = this.active;
			this.#token++;
			this.failed = false;
			this.searching = active;
			if (!active) {
				this.hits = [];
				return;
			}
			const timer = setTimeout(() => void this.#ask(query, locale), DEBOUNCE_MS);
			return () => clearTimeout(timer);
		});
	}

	async #ask(query: string, locale: string): Promise<void> {
		const mine = ++this.#token;
		try {
			const found = await this.#run(query, locale);
			if (mine !== this.#token) return;
			this.hits = found;
		} catch (e) {
			if (mine !== this.#token) return;
			console.warn('[search] query failed:', e);
			this.hits = [];
			this.failed = true;
		}
		this.searching = false;
	}

	/** Runs the query that failed again. */
	retry = (): void => {
		endKeyHold();
		this.failed = false;
		this.searching = true;
		void this.#ask(
			untrack(() => this.trimmed),
			getLocale()
		);
	};
}
