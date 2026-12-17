/**
 * The scatter plot files of the kind pages (`groups/__*_plot__.json.gz`,
 * docs/export-format/groups.md, "Kind scatter plots"). Each file is fetched
 * once, the first time a page in view shows one of its plots.
 */

import { dataBase } from '#lib/fetch/data-base.ts';
import { memoizedGzJson } from '#lib/fetch/gz.ts';

/** Columns of one row per point. A file written before the kind pages has no
 *  `id`, `name` or `family_set`. */
export interface KindPlotBlock {
	/** The extrasolar ID, or the object id itself (the planet plot). */
	id?: (number | string)[];
	name?: (string | null)[];
	/** An index into `family_sets`; null for no family page. */
	family_set?: (number | null)[];
	[column: string]: unknown;
}

export interface KindPlotFile extends KindPlotBlock {
	/** The family pages that light a point: catalogued, or by an estimate. */
	family_sets?: { published: string[]; estimated: string[] }[];
	/** Points that only a family page draws, the ones it lights. */
	extra?: KindPlotBlock;
	/** The star plot: the Sun and the stars that the Stars page lists. */
	named?: { id: string; bp_rp: number; abs_g: number }[];
	/** The star plot: the families that `stage` indexes, without `star-`. */
	stages?: string[];
	/** The planet plot: the object ids of its first rows, the Solar System's planets. */
	solar?: string[];
	/** The galaxy plot: the galaxies it names on every page, the Milky Way and M 31. */
	landmarks?: KindPlotBlock;
}

const fetchers = new Map<string, () => Promise<KindPlotFile>>();

export function fetchKindPlot(file: string): Promise<KindPlotFile> {
	let fetcher = fetchers.get(file);
	if (!fetcher) {
		fetcher = memoizedGzJson<KindPlotFile>(() => `${dataBase()}/v1/groups/${file}`, {
			error: (res) => `Failed to fetch ${file}: ${res.status}`
		});
		fetchers.set(file, fetcher);
	}
	return fetcher();
}
