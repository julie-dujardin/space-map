import type { ProviderKey } from './providers.ts';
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

/** Who the page of one feature credits. An observatory or a telescope has only
 *  what its own entry names: many have no Wikidata item. */
export function featureCredits(feature: FeatureGlobalData): ProviderKey[] {
	const credits: ProviderKey[] = [];
	if (feature.source && feature.source !== 'telescopes')
		credits.push(...FEATURE_LIST_CREDITS[feature.source]);
	if (feature.wikidata_qid) credits.push('wikidata');
	if (feature.position_source) credits.push(feature.position_source);
	return credits;
}
