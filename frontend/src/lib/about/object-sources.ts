/**
 * Names and links for the source keys of `/about/data`'s objects. Mirror of
 * `entry_sources` in `data/src/space_map_data/export/about_objects.py`, which
 * uses the keys of the object panel's source list, and of `source_key` in
 * `export/extrasolar/census.py`, which uses the catalogue keys of the star
 * panels.
 */
import * as m from '#lib/paraglide/messages.js';
import { archiveLabel, archiveUrl } from '#lib/credits/archive-labels.ts';
import { orientationCredits } from '#lib/credits/orientation-sources.ts';
import { censusCredits, starSourceName } from '#lib/credits/star-sources.ts';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
import { PROVIDERS, type ProviderKey } from '#lib/credits/providers.ts';
import { TAXONOMY_SOURCES } from '#lib/credits/taxonomy-sources.ts';
import { PAPER_SOURCES, type ObjectKind, type ObjectSource } from './data-payload';

export interface SourceLink {
	label: string;
	/** Absent for a source with no page of its own: /credits has its parts. */
	url?: string;
}

const TAXONOMY_PREFIX = 'taxonomy:';
const ORBIT_PREFIX = 'orbit:';

// The panel credits these two outside its list.
const WIKIMEDIA_LINKS: Record<string, { label: () => string; url: string }> = {
	wikipedia: { label: m.source_wikipedia_name, url: 'https://www.wikipedia.org/' },
	commons: { label: m.source_wikimedia_commons_name, url: 'https://commons.wikimedia.org/' }
};

/** The links of a source key. A kernel pole credits two bodies. A catalogue
 *  of the star panels has its page in `credits`, those of the extrasolar
 *  export. An unknown key shows as it is. */
export function sourceLinks(key: string, credits: readonly ExtrasolarCredit[] = []): SourceLink[] {
	if (key === 'pck' || key === 'damit') {
		return orientationCredits(key === 'pck' ? 'pck' : 'lightcurve').map((credit) => ({
			label: credit.short,
			url: credit.url
		}));
	}
	if (key.startsWith(TAXONOMY_PREFIX)) {
		const source = TAXONOMY_SOURCES[key.slice(TAXONOMY_PREFIX.length)];
		if (source) return [{ label: source.label(), url: source.url }];
	}
	if (key.startsWith(ORBIT_PREFIX)) {
		const id = key.slice(ORBIT_PREFIX.length);
		const source = archiveLabel(id) ?? id;
		return [{ label: m.about_data_orbit_source({ source }), url: archiveUrl(id) ?? undefined }];
	}
	const archive = archiveLabel(key);
	if (archive) return [{ label: archive, url: archiveUrl(key) ?? undefined }];
	if (key in PROVIDERS) {
		const provider = PROVIDERS[key as ProviderKey];
		return [{ label: provider.name(), url: provider.url }];
	}
	const wikimedia = WIKIMEDIA_LINKS[key];
	if (wikimedia) return [{ label: wikimedia.label(), url: wikimedia.url }];
	return [{ label: starSourceName(key), url: censusCredits(key, credits)[0]?.source }];
}

/** Whether papers feed a kind that its `works` does not count. */
export function hasUncountedWorks(kind: ObjectKind): boolean {
	return kind.sources.some((source) => PAPER_SOURCES.has(source.key));
}

/** The sources of a kind that a reader can tell apart, without the papers. Of
 *  the keys of one name the first stands, which feeds the most objects. */
export function namedSources(
	sources: readonly ObjectSource[],
	credits: readonly ExtrasolarCredit[] = []
): { source: ObjectSource; links: SourceLink[] }[] {
	const seen = new Set<string>();
	return sources.flatMap((source) => {
		if (PAPER_SOURCES.has(source.key)) return [];
		const links = sourceLinks(source.key, credits);
		const name = links.map((link) => link.label).join('\n');
		if (seen.has(name)) return [];
		seen.add(name);
		return [{ source, links }];
	});
}

/** The objects that these source keys feed, null where none does. A kind
 *  counts each object once, and one that is `part_of` others is in their
 *  counts already; within a kind two keys may feed the same objects, so the
 *  larger stands. */
export function objectCount(kinds: readonly ObjectKind[], keys: readonly string[]): number | null {
	let total: number | null = null;
	for (const kind of kinds) {
		if (kind.part_of) continue;
		const fed = kind.sources.filter((source) => keys.includes(source.key));
		if (fed.length > 0) total = (total ?? 0) + Math.max(...fed.map((source) => source.objects));
	}
	return total;
}
