/**
 * Per-feature detail loader: hash-bucketed JSON bundles, mirroring the
 * objects-pipeline shape. Fetched on drawer open, not eagerly with the
 * marker positions — those only carry lean per-body marker metadata.
 * Bucket key `${bodyId}:${featureId}` must match `feature_bucket_key` in
 * `data/src/space_map_data/export/nomenclature/writer.py`.
 */

import { getLocale } from '#lib/host.ts';
import {
	fetchBundlePair,
	FEATURE_BUNDLES,
	prefetchBundlePair,
	type BundlePair
} from '#lib/fetch/bundle-pair.ts';
import { isIauFeature, type FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import type {
	CitedWork,
	CurrencyQuantity,
	EntityRef,
	ObjectImage,
	QuantityWithUnit
} from '#lib/fetch/objects/object-data.ts';

/** Who lists a feature: the IAU's gazetteer, GCAT for launch sites, or our own
 *  list of observatories, ground stations and telescopes. */
export type FeatureSource = 'iau' | 'gcat' | 'telescopes';

/** What a telescope detects, or for `solar` and `radar` what it is for. */
export type TelescopeKind =
	| 'optical'
	| 'radio'
	| 'solar'
	| 'radar'
	| 'gamma-ray'
	| 'cosmic-ray'
	| 'neutrino'
	| 'gravitational-wave';

/** Global per-feature payload. Mirrors `_build_detail_global` on the writer. */
export interface FeatureGlobalData {
	source?: FeatureSource;
	/** The group page that stands in for a feature with no page of its own. */
	group?: string;
	/** IAU approval date (ISO yyyy-mm-dd). */
	approval_date?: string;
	/** IAU name-origin / etymology blurb (English; trailing period stripped). */
	origin?: string;
	/** Wikidata QID of the feature itself (drives the "view on Wikidata" link). */
	wikidata_qid?: string;
	/** Photo (P18) and locator (P242) image manifest. `kind` distinguishes. */
	images?: ObjectImage[];
	kind?: TelescopeKind;
	/** Diameter of the main mirror, lens or dish; of an array, that of one of
	 *  its largest elements. */
	aperture_m?: number;
	/** Partial ISO date: "1973", "1973-02" or "1973-02-27". */
	first_light?: string;
	/** Partial ISO date of the last observation. */
	ended?: string;
	/** It does not observe yet. */
	under_construction?: true;
	/** Observatory code of the Minor Planet Center. */
	mpc_code?: string;
	/** Who the position of an observatory or a telescope is from, if not the
	 *  Wikidata item. Absent for one set by hand. */
	position_source?: 'openstreetmap' | 'mpc-observatories';
	/** What the entry is from. */
	works?: CitedWork[];
	/** What the feature belongs to: "Abel" for the IAU's "Abel A", a launch
	 *  site for a pad, an observatory for a telescope. */
	parent_feature?: EntityRef;
	/** Inverse of `parent_feature`, of the features that have a page: telescopes
	 *  by aperture, largest first, the others by name. */
	satellite_features?: EntityRef[];
	/** Spatial children — features physically inside this one
	 *  (Wikidata P706 + bbox/radius derivation, minus SF children). */
	contains?: EntityRef[];
	// The three lists above name each feature by the global name of its page;
	// `feature_names` of the localized entry has the other languages.
	wikidata?: {
		length?: QuantityWithUnit;
		width?: QuantityWithUnit;
		height?: QuantityWithUnit;
		area?: QuantityWithUnit;
		elevation?: QuantityWithUnit;
		vertical_depth?: QuantityWithUnit;
		/** Forward-compat: writer schema may surface currencies as a unit; not
		 *  expected for features but keeps the type aligned with objects. */
		[other: string]: QuantityWithUnit | CurrencyQuantity | number | string | undefined;
	};
}

/** Per-language overlay. Mirrors `_build_detail_localized` on the writer. */
export interface FeatureLocalizedData {
	description?: string;
	aliases?: string[];
	/** Who runs an observatory, a ground station or a telescope. */
	operators?: EntityRef[];
	instance_of?: EntityRef[];
	named_after?: EntityRef[];
	/** Spatial parents — features/bodies this one is inside (Wikidata P706 +
	 *  P361 + bbox/radius derivation, minus its IAU SF parent), by the names
	 *  of their pages in this language, sorted by them. */
	inside_of?: EntityRef[];
	/** Feature id → the name in this language of a feature that the global
	 *  `parent_feature`, `satellite_features` or `contains` names, where it
	 *  differs from the global name. Read with `localizeFeatures`. */
	feature_names?: Record<string, string>;
	/** IAU quadrangle this feature sits in. ``wikipedia`` is the sitelink
	 *  for the loaded language when its QID is in
	 *  ``constants/quadrangle_refs.py`` and the entity has been downloaded. */
	quadrangle?: EntityRef;
	wikipedia?: {
		extract?: string;
		description?: string;
		url?: string;
	};
	/** Commons filename → localized picture title, for the feature's gallery. */
	image_titles?: Record<string, string>;
}

export type FeatureDetailData = BundlePair<FeatureGlobalData, FeatureLocalizedData>;

/** The features of a global list, by their names in the language of
 *  `localized`. */
export function localizeFeatures(
	refs: readonly EntityRef[],
	localized: FeatureLocalizedData | null | undefined
): EntityRef[] {
	return refs.map((ref) => {
		const name = ref.secondary_id && localized?.feature_names?.[ref.secondary_id];
		return name ? { ...ref, name } : ref;
	});
}

/** Bucket id = key under which the writer stored the per-feature entry. */
export function featureBucketKey(bodyId: string, featureId: FeatureId): string {
	return `${bodyId}:${featureId}`;
}

/** Fetch the global + localized detail bundles for one feature. */
export function fetchFeatureDetail(
	bodyId: string,
	featureId: FeatureId,
	lang = getLocale()
): Promise<FeatureDetailData> {
	return fetchBundlePair<FeatureGlobalData, FeatureLocalizedData>(
		FEATURE_BUNDLES,
		featureBucketKey(bodyId, featureId),
		lang
	);
}

/** Warm a feature's detail bundle ahead of the drawer that will read it. */
export function prefetchFeatureDetail(bodyId: string, featureId: FeatureId): Promise<void> {
	return prefetchBundlePair(FEATURE_BUNDLES, featureBucketKey(bodyId, featureId));
}

/** The group page that stands in for the page of a feature. Undefined for a
 *  feature with its own, as every one of the IAU has, and where the export does
 *  not load. */
export async function fetchFeatureGroup(
	bodyId: string,
	featureId: FeatureId
): Promise<string | undefined> {
	if (isIauFeature(featureId)) return undefined;
	const key = featureBucketKey(bodyId, featureId);
	try {
		const { global } = await fetchBundlePair<FeatureGlobalData, never>(
			FEATURE_BUNDLES,
			key,
			getLocale(),
			false
		);
		return global?.group;
	} catch (e) {
		console.warn(`[nomenclature] no detail for ${key}:`, e);
		return undefined;
	}
}
