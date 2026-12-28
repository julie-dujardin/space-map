/**
 * The observatory index: what each observatory, ground station and telescope
 * is and found (docs/export-format/nomenclature.md, "Observatory index").
 */

import { fetchGzipBundle } from '#lib/fetch/bundle-cache.ts';
import { versionedUrl } from '#lib/fetch/data-base.ts';
import type { TelescopeKind } from '#lib/fetch/nomenclature/details.ts';
import type { PickedThumbnail } from '#lib/fetch/objects/images.ts';
import { getLocale } from '#lib/host.ts';

/** The bands of light a telescope can see, from the shortest waves. */
export type LightBand = 'gamma-ray' | 'visible' | 'infrared' | 'millimetre' | 'radio';

export interface FoundMoon {
	id: string;
	/** The asteroid it orbits. */
	parent: string;
	/** Partial ISO date. */
	date: string | null;
	/** Telescopes at other places found it too. */
	shared?: true;
}

export interface DishSignals {
	/** `YYYY-MM` → signals received. */
	by_month: Record<string, number>;
	/** ISO date of the last one. */
	last: string;
	/** Days on which the dish heard each spacecraft, most first. */
	spacecraft: { id: string; days: number }[];
}

export interface ObservatoryPlace {
	name: string;
	type: 'observatory' | 'ground-station' | 'telescope';
	/** Feature id of the site of a telescope. */
	parent?: string;
	/** ISO 3166 code of the state it stands in. */
	country?: string;
	/** Years. */
	opened?: number;
	closed?: number;
	kind?: TelescopeKind;
	light?: LightBand[];
	aperture_m?: number;
	/** Partial ISO dates. */
	first_light?: string;
	ended?: string;
	under_construction?: true;
	thumbnail?: PickedThumbnail;
	/** Numbered asteroids. */
	asteroids?: {
		n: number;
		by_year: Record<string, number>;
		/** The ten who found the most. */
		found_by: { name: string; n: number }[];
	};
	/** Only the comets that carry the name of a survey, in `names`. */
	comets?: { n: number; names: string[] };
	exoplanets?: { id: string; year: number | null }[];
	moons?: FoundMoon[];
	signals?: DishSignals;
}

export interface ObservatoryIndex {
	places: Record<string, ObservatoryPlace>;
	/** Names of the planets, asteroids and spacecraft that `places` lists. */
	objects: Record<string, string>;
	/** ISO dates between which the signals were recorded. */
	signals?: { since: string; until: string };
}

type IndexNames = { places: Record<string, string>; objects: Record<string, string> };

/** The index with its names in `lang`, or null for an export without one. */
export async function fetchObservatories(lang = getLocale()): Promise<ObservatoryIndex | null> {
	const file = (name: string) =>
		fetchGzipBundle<unknown>(
			versionedUrl(`/v1/nomenclature/observatories/${name}.json.gz`, 'nomenclature')
		);
	const [index, names] = await Promise.all([
		file('__global__') as Promise<Partial<ObservatoryIndex>>,
		// English is the language of the global file.
		(lang === 'en' ? Promise.resolve({}) : file(lang)) as Promise<Partial<IndexNames>>
	]);
	if (!index.places) return null;
	const places = Object.entries(index.places).map(([id, place]) => [
		id,
		{ ...place, name: names.places?.[id] ?? place.name }
	]);
	return {
		places: Object.fromEntries(places),
		objects: { ...index.objects, ...names.objects },
		signals: index.signals
	};
}

/** The telescopes of site `id`, by aperture, largest first, then by name.
 *  Dishes come last: they would outsize every mirror. */
export function telescopesOf(index: ObservatoryIndex, id: string): [string, ObservatoryPlace][] {
	return Object.entries(index.places)
		.filter(([, place]) => place.parent === id)
		.sort(
			([, a], [, b]) =>
				Number(isDish(a)) - Number(isDish(b)) ||
				(b.aperture_m ?? 0) - (a.aperture_m ?? 0) ||
				a.name.localeCompare(b.name, getLocale())
		);
}

const DISH_KINDS = new Set<TelescopeKind | undefined>(['radio', 'radar']);

/** Whether a dish gathers its light. */
export function isDish({ kind, light }: Pick<ObservatoryPlace, 'kind' | 'light'>): boolean {
	const radio = light?.some((band) => band === 'radio' || band === 'millimetre') ?? false;
	return DISH_KINDS.has(kind) || (kind === 'solar' && radio);
}
