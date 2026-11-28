import { error } from '@sveltejs/kit';
import { browser } from '$app/env';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { catalogueSeo, loadFigureSeo } from '#lib/seo/meta.ts';
import { groupHref } from '#lib/state/page-href.ts';
import { figureOfRoute } from '#lib/state/view.ts';
import type { PageLoad } from './$types';

// A route of its own: the feature route's segment is a number, and a body's.
export const load: PageLoad = async ({ params, url }) => {
	// The culture files live in the extrasolar export.
	if (!tilesBase()) error(404, 'No extrasolar catalogue');
	const figure = figureOfRoute(params.id, params.figure);
	if (figure === null) error(404, `Unknown figure "${params.id}/f/${params.figure}"`);

	// Meta matters only for the server-rendered document; client navigations let
	// MapPage own the head, so skip the fetch there.
	if (browser) return { seo: null };

	return {
		seo: await catalogueSeo(
			loadFigureSeo(params.id, figure, url),
			url,
			groupHref(params.id, '', figure)
		)
	};
};
