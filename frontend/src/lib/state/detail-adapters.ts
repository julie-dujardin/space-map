/** Adapt feature and group detail bundles into the shared ObjectDetailData
 *  shape, so the drawer's header/description/links sections consume one type
 *  regardless of what's focused. */

import type { ObjectDetailData } from '#lib/fetch/objects/object-data.ts';
import { isIauFeature, type FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import type { FeatureDetailData } from '#lib/fetch/nomenclature/details.ts';
import type { GroupDetailData } from '#lib/fetch/groups/details.ts';
import { groupPageName } from '#lib/state/page-name.ts';

export function featureDetailToObjectData(
	detail: FeatureDetailData,
	feature: { featureId: FeatureId; name: string }
): ObjectDetailData {
	return {
		global: {
			id: `feature-${feature.featureId}`,
			type: 'feature',
			name: feature.name,
			images: detail.global?.images,
			cross_refs: {
				iau_feature_id: isIauFeature(feature.featureId) ? feature.featureId : undefined,
				wikidata_qid: detail.global?.wikidata_qid
			}
		},
		localized: detail.localized
			? {
					description: detail.localized.description,
					aliases: detail.localized.aliases,
					instance_of: detail.localized.instance_of,
					named_after: detail.localized.named_after,
					wikipedia: detail.localized.wikipedia,
					image_titles: detail.localized.image_titles
				}
			: null
	};
}

export function groupDetailToObjectData(detail: GroupDetailData, slug: string): ObjectDetailData {
	const websites = [detail.global?.website, detail.global?.url].filter((u): u is string => !!u);
	const name = groupPageName(slug, detail.localized?.name);
	return {
		global: {
			id: `group-${slug}`,
			type: 'group',
			name,
			// A collection has no pictures of its own once its members hold them.
			images: detail.global?.images ?? detail.global?.galleries?.[0]?.images,
			cross_refs: detail.global?.wikidata_qid
				? { wikidata_qid: detail.global.wikidata_qid }
				: undefined,
			wikidata: websites.length > 0 ? { website: websites } : undefined
		},
		localized: detail.localized
			? { name, description: detail.localized.description, wikipedia: detail.localized.wikipedia }
			: null
	};
}
