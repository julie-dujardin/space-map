/**
 * A depth from the surface model of a Magellanic Cloud (`distance_method`
 * `surface`): the distance of the Cloud's surface at the object's position.
 * A star takes a fixed place within the Cloud's thickness there. Its Point
 * source row names the Cloud, the population whose surface places it, whether
 * that thickness is an upper bound, and whether the LMC's warps shape it.
 */

import type { TableRow } from './lookup.ts';

/** The `distance_method` and `adopted_method` of a depth from a surface. */
export const SURFACE_METHOD = 'surface';

export type Cloud = 'lmc' | 'smc';

/** The works of a depth, by their credit pages: the distance of each Cloud,
 *  the surveys of the young (Cepheid) and old (RR Lyrae) surfaces, the gas
 *  layer that gives the LMC disc its thickness, and the two papers of the
 *  LMC's warps. */
export type SurfaceWork =
	| 'lmc'
	| 'smc'
	| 'jacyszynDobrzeniecka2016'
	| 'jacyszynDobrzeniecka2017'
	| 'padoan2001'
	| 'choi2018'
	| 'saroon2022';

export interface CloudDepth {
	cloud: Cloud;
	/** Null where the population is not known: every surface of the Cloud. */
	population: 'young' | 'old' | null;
	floored: boolean;
	warped: boolean;
}

export function cloudDepth(
	row: TableRow,
	method: 'adopted_method' | 'distance_method' = 'distance_method'
): CloudDepth | null {
	if (row.text(method) !== SURFACE_METHOD) return null;
	const cloud = row.text('magellanic_cloud');
	if (cloud !== 'lmc' && cloud !== 'smc') return null;
	const population = row.text('magellanic_population');
	return {
		cloud,
		population: population === 'young' || population === 'old' ? population : null,
		floored: row.flag('magellanic_floored') === true,
		warped: (row.number('magellanic_warp') ?? 0) > 0
	};
}

/** The works of the surface: its survey, then its Cloud's distance. */
export function modelWorks({ cloud, population }: CloudDepth): SurfaceWork[] {
	const surveys: SurfaceWork[] = [];
	if (population !== 'old') surveys.push('jacyszynDobrzeniecka2016');
	if (population !== 'old' && cloud === 'lmc') surveys.push('padoan2001');
	if (population !== 'young') surveys.push('jacyszynDobrzeniecka2017');
	return [...surveys, cloud];
}

/** The papers of the LMC's warps. */
export const WARP_WORKS: SurfaceWork[] = ['choi2018', 'saroon2022'];

/** Every work that a depth rests on. */
export function surfaceWorks(depth: CloudDepth): SurfaceWork[] {
	return [...modelWorks(depth), ...(depth.warped ? WARP_WORKS : [])];
}
