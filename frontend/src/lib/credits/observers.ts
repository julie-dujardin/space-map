/**
 * The spacecraft behind a credited work, as the credit lists show them.
 */
import { bodyHref, groupHref } from '#lib/state/page-href.ts';
import type { Credits, ObserverRef } from './credits-payload';

/** The page of a spacecraft or of a constellation. */
export function observerHref(observer: ObserverRef, name: string): string {
	return observer.primary_type === 'group'
		? groupHref(observer.primary_id, name)
		: bodyHref(observer.primary_id, name);
}

/**
 * The spacecraft behind each catalogue and data set, by its source page. Those
 * credits come from other files than `credits.json`, so its reverse list is
 * what links them. Maps carry their own `observers`.
 */
export function observersBySource(credits: Credits): Map<string, ObserverRef[]> {
	const out = new Map<string, ObserverRef[]>();
	for (const { works, ...craft } of credits.spacecraft ?? [])
		for (const work of works) {
			if (work.kind === 'map') continue;
			const observer = { ...craft, instrument: work.instrument, partial: work.partial };
			out.set(work.url, [...(out.get(work.url) ?? []), observer]);
		}
	return out;
}
