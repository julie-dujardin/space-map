/**
 * `/nav` — the Δv subway map: what it costs to get from one body to the
 * others, as stops on a line. `?from=<id>` moves the origin off Earth,
 * `?hide=<id,id,…>` is what the reader has switched off, `?to=<id,…>`
 * adds destinations beyond the default set, and `?craft=<id>` greys out
 * everything that craft's own Δv cannot pay for.
 *
 * Client-rendered: the loader fetches `/data`, which collides with the
 * `[type]/[id]` route under SSR (same reason as the credits page). The planner
 * for one trip lives under `/nav/<from>/<to>`; a bare `/nav` is this page.
 */

import { error } from '@sveltejs/kit';
import { EARTH_ID } from '#lib/constants.ts';
import { buildSubwayMap, type SubwayMap } from '#lib/math/travel/subway.ts';
import { isBodyId } from '#lib/state/nav-end.ts';
import {
	defaultSubwayTargets,
	fetchSubwayCatalogue,
	groupBySystem,
	sortByDistance,
	type SubwaySystem
} from '#lib/travel/subway-bodies.ts';
import type { PageLoad } from './$types';

export const ssr = false;

export interface SubwayPageData {
	map: SubwayMap;
	/** Display names and map tints, keyed by body id, for every body a stop can belong to. */
	names: Record<string, string>;
	colors: Record<string, string>;
	/** Every body the drawer offers, grouped by satellite system, in distance
	 *  order and without the origin. */
	systems: SubwaySystem[];
	/** The bodies drawn, in distance order. */
	visible: string[];
	/** The bodies the reader switched off. Distinct from what is not drawn: the
	 *  origin is never drawn as a destination but was not switched off. */
	hidden: string[];
	/** Destinations a link asked for beyond the default set. */
	extra: string[];
	/** Catalogue id of the craft the map is read against; null for none. The
	 *  catalogue itself is fetched by the page, which the map does not wait on. */
	craft: string | null;
	/** Why there is nothing to draw: the catalogue did not load, or it has no
	 *  orbit for the origin. Null for a map. */
	blank: 'failed' | 'no-orbit' | null;
}

/** Ids out of the query, dropping anything that is not one. */
function bodyIds(raw: string | null): string[] | null {
	if (raw === null) return null;
	return raw.split(',').filter(isBodyId);
}

// The query is read here so a bad origin is still a 404, and the map itself is
// handed over unresolved: the page draws its frame the moment the row is
// clicked and fills in when the catalogue lands.
export const load: PageLoad = ({ url }) => {
	const from = url.searchParams.get('from') ?? EARTH_ID;
	if (!isBodyId(from)) error(404, `Unknown body id "${from}"`);
	return { subway: subway(url, from) };
};

async function subway(url: URL, from: string): Promise<SubwayPageData> {
	const extra = bodyIds(url.searchParams.get('to')) ?? [];
	const hidden = bodyIds(url.searchParams.get('hide')) ?? [];
	const craft = url.searchParams.get('craft');
	const offered = await defaultSubwayTargets();
	// The drawer offers the default set whatever is drawn, and anything a link
	// asked for on top; the origin is never a destination.
	const universe = [...new Set([...offered, ...extra])].filter((id) => id !== from);
	const visible = universe.filter((id) => !hidden.includes(id));

	const catalogue = await fetchSubwayCatalogue([from, ...universe]).catch(() => null);
	if (!catalogue) {
		return {
			map: { originId: from, trunk: [], stations: [], edges: [], routes: [] },
			names: {},
			colors: {},
			systems: [],
			visible,
			hidden,
			extra,
			craft,
			blank: 'failed'
		};
	}
	const ordered = sortByDistance(catalogue.bodies, visible);
	const map = buildSubwayMap(catalogue.bodies, from, ordered);
	// An origin the catalogue has no orbit for routes nowhere, and so does one
	// whose primary it could not place: the map then has no trunk to draw.
	const drawn = catalogue.bodies.has(from) && map.trunk.length > 0;
	return {
		map,
		names: Object.fromEntries(catalogue.names),
		colors: Object.fromEntries(catalogue.colors),
		systems: groupBySystem(catalogue.bodies, universe),
		visible: ordered,
		hidden,
		extra,
		craft,
		blank: drawn ? null : catalogue.partial ? 'failed' : 'no-orbit'
	};
}
