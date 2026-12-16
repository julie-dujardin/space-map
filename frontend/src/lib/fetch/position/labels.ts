/**
 * Per-language names. The keys of the `solar` set are the auto-promote set;
 * values carry the name of each body's page and per-body flags. The `x` set
 * holds the extrasolar names of a language.
 *
 * Line format: `{id}\x1f{name}\x1f{flags}`. Flags is a single-character
 * set; `m` marks a body as *minor* (collapsed halo by default). The `x` set
 * has no flags.
 */

import { getLocale } from '#lib/host.ts';
import { labelsUrl, type LabelSet } from '#lib/fetch/position/format.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';

/** ASCII Unit Separator — delimiter between fields in label files. */
const US = '\x1f';

export interface LabelEntry {
	name: string;
	/** True for a moon with no IAU name and a minor probe: a collapsed halo by
	 *  default. */
	isMinor: boolean;
}

export type LabelMap = ReadonlyMap<string, LabelEntry>;

export function parseLabels(text: string): Map<string, LabelEntry> {
	const out = new Map<string, LabelEntry>();
	if (!text) return out;
	for (const line of text.split('\n')) {
		const sep1 = line.indexOf(US);
		if (sep1 === -1) continue; // malformed/blank line
		const id = line.slice(0, sep1);
		const rest = line.slice(sep1 + 1);
		// An empty name (`{id}\x1f\x1f{flags}`) is an object whose only name is
		// its id, which gets no label. It stays a key: the renderer keys
		// auto-promote on the map. Callers that read `name` coalesce `''`.
		const sep2 = rest.indexOf(US);
		const name = sep2 === -1 ? rest : rest.slice(0, sep2);
		const flags = sep2 === -1 ? '' : rest.slice(sep2 + 1);
		out.set(id, { name, isMinor: flags.includes('m') });
	}
	return out;
}

/** Locale switching reloads the page (paraglide default), so a single
 *  in-memory promise per set and lang is enough. */
const labelsByLang = new Map<string, Promise<LabelMap>>();

/** The names of a set in a language. A language with no extrasolar names
 *  has no `x` file: its map is empty. */
export async function fetchLabels(
	set: LabelSet = 'solar',
	lang: string = getLocale()
): Promise<LabelMap> {
	const key = `${set}/${lang}`;
	let p = labelsByLang.get(key);
	if (!p) {
		p = (async () => {
			const url = labelsUrl(lang, set);
			// Phase 1 of boot waits on the solar file; it must not queue behind
			// the chunk fetches in flight.
			const res = await fetchWithTimeout(url, { priority: set === 'solar' ? 'high' : 'low' });
			if (set === 'x' && res.status === 404) return new Map();
			if (!res.ok) throw new Error(`Failed to fetch ${url}: ${res.status}`);
			const ds = new DecompressionStream('gzip');
			const text = await new Response(res.body!.pipeThrough(ds)).text();
			return parseLabels(text);
		})();
		labelsByLang.set(key, p);
		// Evict on rejection: labels are on the scene critical path, and a
		// poisoned memo would block every later chunk's name/flag resolution.
		p.catch(() => {
			if (labelsByLang.get(key) === p) labelsByLang.delete(key);
		});
	}
	return p;
}
