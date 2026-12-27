import { error, redirect } from '@sveltejs/kit';
import { browser } from '$app/env';
import { featureHref } from '#lib/state/page-href.ts';
import { fetchFeatureGroup } from '#lib/fetch/nomenclature/details.ts';
import { parseFeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { FEATURE_ROUTE_TYPES, objectIdOfRoute } from '#lib/state/view.ts';
import { aliasPage, catalogueSeo, loadFeatureSeo } from '#lib/seo/meta.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ params, url }) => {
	// Features hang off a body: 404 a group, a star or any other type segment.
	const bodyId = FEATURE_ROUTE_TYPES.has(params.type)
		? objectIdOfRoute(params.type, params.id)
		: null;
	if (bodyId === null) error(404, `Unknown body "/${params.type}/${params.id}"`);
	const featureId = parseFeatureId(params.featureId);
	if (featureId === null) error(404, `Unknown feature id "${params.featureId}"`);

	// Meta matters only for the server-rendered document; client navigations let
	// MapPage own the head, so skip the fetch there.
	if (browser) {
		const group = await fetchFeatureGroup(bodyId, featureId);
		if (group) {
			redirect(301, aliasPage(featureHref(bodyId, featureId, '', group), url).location);
		}
		return { seo: null };
	}

	return {
		seo: await catalogueSeo(
			loadFeatureSeo(bodyId, featureId, url),
			url,
			featureHref(bodyId, featureId, '')
		)
	};
};
