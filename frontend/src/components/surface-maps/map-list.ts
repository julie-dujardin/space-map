/** The worlds that have a choice of maps, and the maps of one, as the lists show them. */

import type { MapObserver, MappedWorld, SurfaceMapEntry } from '#lib/fetch/surface-maps.ts';
import { chosenMap } from '#lib/fetch/surface-maps.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { foldForSearch } from '#lib/format/fold.ts';
import { formatNumber } from '#lib/format/quantities.ts';
import { layerMapName, MAP_KINDS } from '#lib/format/surface-map.ts';
import * as m from '#lib/paraglide/messages.js';

/** Gives the name of a body or of a constellation, empty until it is in. */
export type NameOf = (subject: string) => string;

/** What the reader put on each body: body id → map id. */
export type ChosenMaps = Readonly<Record<string, string>>;

function baseName(map: SurfaceMapEntry): string {
	if (map.name) return layerMapName({ name: map.name });
	return map.artist_impression ? m.artist_impression_title() : m.surface_maps_alternative();
}

/** The name of a map of `world`, with a number where several have one name. */
export function mapName(world: MappedWorld, map: SurfaceMapEntry): string {
	if (map === world.standard) return m.surface_maps_default();
	const name = baseName(map);
	const alike = world.choices.filter((other) => baseName(other) === name);
	return alike.length > 1 ? `${name} ${formatNumber(alike.indexOf(map) + 1)}` : name;
}

/** The subject of an observer, as {@link NameOf} takes it. */
export function observerSubject({ id, group }: MapObserver): string {
	return id ?? `group:${group}`;
}

/** Who observed a map: "craft · instrument", the ones of the whole map first. */
export function observerLine(map: SurfaceMapEntry, nameOf: NameOf): string {
	return [...(map.observers ?? [])]
		.sort((a, b) => Number(!!a.partial) - Number(!!b.partial))
		.map((observer) => [nameOf(observerSubject(observer)), observer.instrument])
		.filter(([craft]) => craft)
		.map((parts) => parts.filter(Boolean).join(' · '))
		.join(', ');
}

export interface MapGroup {
	/** Empty for the default map and the ones that can stand in for it. */
	label: string;
	maps: SurfaceMapEntry[];
}

/** The maps of `world`: the default and its alternates, then the layers by kind. */
export function mapsByKind({ standard, choices }: MappedWorld): MapGroup[] {
	const known = new Set(MAP_KINDS.map(([kind]) => kind));
	const plain = choices.filter((map) => !map.kind || !known.has(map.kind));
	return [
		{ label: '', maps: [...(standard ? [standard] : []), ...plain] },
		...MAP_KINDS.map(([kind, label]) => ({
			label: label(),
			maps: choices.filter((map) => map.kind === kind)
		}))
	].filter((group) => group.maps.length > 0);
}

/** The number of the planetary system of a body, and of the body in it. */
function placeOf(bodyId: string): { system: number; body: number } | null {
	const match = /^naif-(\d)(\d\d)$/.exec(bodyId);
	return match && { system: Number(match[1]), body: Number(match[2]) };
}

/** The planet of the system that a world is in, where its system names a group. */
export function groupPlanet(bodyId: string): string | undefined {
	const place = placeOf(bodyId);
	return place && place.system > 4 ? `naif-${place.system}99` : undefined;
}

/** The world of `worlds` that `bodyId` is, or that it is in the space of. */
export function worldInView(
	worlds: readonly MappedWorld[],
	bodyId: string,
	parentOf: (bodyId: string) => string | undefined
): MappedWorld | undefined {
	const seen = new Set<string>();
	for (let at: string | undefined = bodyId; at && !seen.has(at); at = parentOf(at)) {
		seen.add(at);
		// A probe can hang on the barycentre of a system.
		const planet = /^naif-\d$/.test(at) ? `${at}99` : at;
		const world = worlds.find((entry) => entry.bodyId === planet);
		if (world) return world;
	}
	return undefined;
}

export interface WorldGroup {
	key: string;
	label: string;
	worlds: MappedWorld[];
}

/** The worlds by system from the Sun out, then the others by name. A world is
 *  left out until its name is in. */
export function groupWorlds(
	worlds: readonly MappedWorld[],
	nameOf: NameOf,
	locale: string
): WorldGroup[] {
	const collator = new Intl.Collator(locale, { numeric: true });
	const byPlace = (a: MappedWorld, b: MappedWorld) => {
		const [p, q] = [placeOf(a.bodyId)!, placeOf(b.bodyId)!];
		// The planet, `99`, is before its moons.
		return p.system - q.system || (p.body === 99 ? -1 : q.body === 99 ? 1 : p.body - q.body);
	};
	const byName = (a: MappedWorld, b: MappedWorld) =>
		collator.compare(nameOf(a.bodyId), nameOf(b.bodyId));
	const named = worlds.filter((world) => nameOf(world.bodyId));
	const planetary = named.filter((world) => placeOf(world.bodyId)).sort(byPlace);
	const others = named.filter((world) => !placeOf(world.bodyId)).sort(byName);
	const planets = [...new Set(planetary.map((world) => groupPlanet(world.bodyId)))];
	return [
		...planets.map((planet) => ({
			key: planet ?? 'inner',
			label: planet ? nameOf(planet) : m.surface_maps_inner_planets(),
			worlds: planetary.filter((world) => groupPlanet(world.bodyId) === planet)
		})),
		{
			key: 'small',
			label: m.surface_maps_small_worlds(),
			worlds: others.filter((world) => !isExtrasolarObjectId(world.bodyId))
		},
		{
			key: 'exoplanets',
			label: m.tab_exoplanets(),
			worlds: others.filter((world) => isExtrasolarObjectId(world.bodyId))
		}
	].filter((group) => group.worlds.length > 0);
}

/** Whether `query` is in the name of a world or of one of its maps. */
export function matchWorld(world: MappedWorld, query: string, nameOf: NameOf): boolean {
	const needle = foldForSearch(query);
	return [nameOf(world.bodyId), ...world.choices.map((map) => mapName(world, map))].some((text) =>
		foldForSearch(text).includes(needle)
	);
}

/** The line under "Surface maps": the changed map in view, else how many the
 *  reader changed, else how many worlds have a choice. */
export function mapsLine(
	worlds: readonly MappedWorld[],
	inView: MappedWorld | undefined,
	chosen: ChosenMaps,
	nameOf: NameOf
): string {
	const shown = inView && chosenMap(inView, chosen);
	if (inView && shown) return `${nameOf(inView.bodyId)} · ${mapName(inView, shown)}`;
	const changed = worlds.filter((world) => chosenMap(world, chosen)).length;
	return changed
		? m.surface_maps_changed({ count: changed })
		: m.surface_maps_worlds({ count: worlds.length });
}
