import type { ProviderKey } from './providers.ts';
import type { ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
import type { FeatureGlobalData, FeatureSource } from '#lib/fetch/nomenclature/details.ts';

/** Who a list of features from each source credits. */
export const FEATURE_LIST_CREDITS: Record<FeatureSource, readonly ProviderKey[]> = {
	iau: ['iau-naming'],
	gcat: ['jonathan'],
	telescopes: ['wikidata', 'openstreetmap', 'mpc-observatories']
};

/** The IAU names nothing on Earth. */
export const EARTH_FEATURE_CREDITS: readonly ProviderKey[] = [
	...FEATURE_LIST_CREDITS.gcat,
	...FEATURE_LIST_CREDITS.telescopes
];

/** Who the counts of what observatories found credit. */
export const FINDS_CREDITS: readonly ProviderKey[] = ['mpc', 'nasa-exoplanet-archive'];

/** Who the page of one feature credits. An observatory or a telescope has only
 *  what its own entry names: many have no Wikidata item. `observatory` is its
 *  entry in the index of what they found. */
export function featureCredits(
	feature: FeatureGlobalData,
	observatory?: ObservatoryPlace
): ProviderKey[] {
	const credits: ProviderKey[] = [];
	if (feature.source && feature.source !== 'telescopes')
		credits.push(...FEATURE_LIST_CREDITS[feature.source]);
	if (feature.wikidata_qid) credits.push('wikidata');
	if (feature.position_source) credits.push(feature.position_source);
	if (observatory) credits.push(...observatoryCredits(observatory));
	return credits;
}

function observatoryCredits(place: ObservatoryPlace): ProviderKey[] {
	return [
		...(place.asteroids || place.comets ? (['mpc'] as const) : []),
		...(place.exoplanets ? (['nasa-exoplanet-archive'] as const) : []),
		...(place.moons ? (['johnston'] as const) : []),
		...(place.signals ? (['nasa-dsn', 'pydsn'] as const) : [])
	];
}
