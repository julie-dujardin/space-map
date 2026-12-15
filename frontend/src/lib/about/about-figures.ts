/** The figures the /about page quotes, from the payload of /about/data and
 *  the panorama index. */

import type { AboutData, ObjectKind, WorldMap } from './data-payload';
import type { PanoramaBodySummary } from '#lib/fetch/panoramas.ts';

export interface AboutFigures {
	generatedAt: string;
	/** Every object but the surface features and barycentres. */
	objects: number;
	galaxyGroups: number;
	galaxies: number;
	starClusters: number;
	stars: number;
	starSystems: number;
	/** Also counted among the stars and the star systems. */
	whiteDwarfs: number;
	neutronStars: number;
	blackHoles: number;
	/** Dark clouds included. */
	nebulae: number;
	/** Objects of the solar system, without the surface features. */
	solarObjects: number;
	/** The solar system's and the exoplanets. */
	planets: number;
	dwarfPlanets: number;
	/** Moons of planets, dwarf planets and small bodies. */
	moons: number;
	asteroids: number;
	comets: number;
	spacecraft: number;
	debris: number;
	surfaceFeatures: number;
	ringedWorlds: number;
	/** The finest pixels of the colour and height patches over landing sites. */
	siteColourM?: number;
	siteHeightM?: number;
	/** The pixels of the detail source of Mars's colour pyramid. */
	marsDetailM?: number;
	texturedMoons: number;
	texturedMinorBodies: number;
	/** Bodies with a shape model, from a mission or from light curves. */
	shapedBodies: number;
	craftModels: number;
	colouredBodies: number;
	images: number;
	descriptions: number;
	panoramas: number;
}

/** The planets are the 8 of the planet kind that SPICE positions; the others
 *  are exoplanets. */
const NAIF = 'orbit:naif';

/** Kinds that are not objects of their own. */
const NOT_OBJECTS = new Set(['surface_feature', 'barycenter']);

const SOLAR = ['dwarf_planet', 'moon', 'asteroid', 'comet', 'satellite', 'probe', 'debris'];

const PLANET_ID = /^naif-[1-8]99$/;
const MOON_ID = /^naif-[1-9]\d\d$/;

function kindOf(data: AboutData, id: string): ObjectKind | undefined {
	return data.objects.find((kind) => kind.id === id);
}

function count(data: AboutData, id: string): number {
	return kindOf(data, id)?.count ?? 0;
}

function fromSource(kind: ObjectKind | undefined, key: string): number {
	return kind?.sources.find((source) => source.key === key)?.objects ?? 0;
}

function finestPatch(maps: WorldMap[]): number | undefined {
	const sizes = maps.flatMap((map) => map.tiles?.patches ?? []).flatMap((p) => p.m_per_px ?? []);
	return sizes.length ? Math.min(...sizes) : undefined;
}

function fromSourceInAll(data: AboutData, key: string): number {
	return data.objects.reduce((sum, kind) => sum + fromSource(kind, key), 0);
}

export function aboutFigures(data: AboutData, panoramas: PanoramaBodySummary[]): AboutFigures {
	const allWorlds = data.systems.flatMap((system) => system.worlds);
	const maps = allWorlds.flatMap((world) => world.maps);
	const worlds = allWorlds.map((world) => world.id);
	const marsColour = allWorlds
		.find((world) => world.id === 'naif-499')
		?.maps.find((map) => map.layer === 'surface');
	const texturedMoons = worlds.filter((id) => MOON_ID.test(id) && !id.endsWith('99')).length;
	const texturedPlanets = worlds.filter((id) => PLANET_ID.test(id)).length;
	return {
		generatedAt: data.generated_at,
		objects: data.objects
			.filter((kind) => !NOT_OBJECTS.has(kind.id) && !kind.part_of)
			.reduce((sum, kind) => sum + kind.count, 0),
		galaxyGroups: count(data, 'galaxy_group'),
		galaxies: count(data, 'galaxy'),
		starClusters: count(data, 'star_cluster'),
		stars: count(data, 'star'),
		starSystems: count(data, 'star_system'),
		whiteDwarfs: count(data, 'white_dwarf'),
		neutronStars: count(data, 'neutron_star'),
		blackHoles: count(data, 'black_hole'),
		nebulae: count(data, 'nebula'),
		solarObjects:
			fromSource(kindOf(data, 'planet'), NAIF) +
			SOLAR.reduce((sum, id) => sum + count(data, id), 0),
		planets: count(data, 'planet'),
		dwarfPlanets: count(data, 'dwarf_planet'),
		moons: count(data, 'moon'),
		asteroids: count(data, 'asteroid'),
		comets: count(data, 'comet'),
		spacecraft: count(data, 'satellite') + count(data, 'probe'),
		debris: count(data, 'debris'),
		surfaceFeatures: count(data, 'surface_feature'),
		ringedWorlds: data.rings.length,
		siteColourM: finestPatch(maps.filter((map) => map.layer === 'surface')),
		siteHeightM: finestPatch(maps.filter((map) => map.layer === 'topography')),
		marsDetailM: marsColour?.tiles?.sources.find((source) => source.role === 'detail')?.m_per_px,
		texturedMoons,
		texturedMinorBodies: worlds.length - texturedMoons - texturedPlanets,
		shapedBodies: data.models.worlds.length + (data.models.lightcurve?.worlds ?? 0),
		// The comparables are the reference objects of the compare page.
		craftModels: data.models.craft
			.filter((group) => group.kind !== 'comparable')
			.reduce((sum, group) => sum + group.models.length, 0),
		colouredBodies: fromSourceInAll(data, 'truecolortools'),
		images: fromSourceInAll(data, 'commons'),
		descriptions: fromSourceInAll(data, 'wikipedia'),
		panoramas: panoramas
			.flatMap((body) => body.missions)
			.reduce((sum, mission) => sum + mission.count, 0)
	};
}

/** The README's style: 987, 4k, 16k, 1.6m. Rounded down, so a figure is never
 *  more than the data holds. */
export function shortCount(n: number): string {
	if (n < 1000) return String(n);
	const [unit, suffix] = n >= 1e6 ? [1e6, 'm'] : [1e3, 'k'];
	const value = n / unit;
	return `${value < 10 ? Math.floor(value * 10) / 10 : Math.floor(value)}${suffix}`;
}

/** For "over N": rounded down to the tens. */
export function roundCount(n: number): number {
	return n < 10 ? n : Math.floor(n / 10) * 10;
}
