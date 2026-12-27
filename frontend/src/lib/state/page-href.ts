/**
 * Query-less paths of the catalogue's pages.
 *
 * The name segment tells a reader what a link opens, and nothing reads it
 * back: a page takes its subject from the ids. Apart from the URL codec, which
 * reads `$app/state`, so that the server builds a page's canonical link from
 * the same functions.
 */

import { resolve } from '$app/paths';
import { groupHitPage, type SearchHit } from '#lib/search/client.ts';
import { planetOfObjectId } from '#lib/fetch/extrasolar/ids.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { formatNavEnd } from './nav-end';
import { UrlType, urlTypeFromId, urlTypeToIdPrefix } from './view';

/** The marks that give a mixed name its direction, which an address has no
 *  use for. */
const BIDI_MARKS = /[\u200e\u200f]/g;

function nameSegment(name: string): string | undefined {
	return encodeURIComponent(name.replace(BIDI_MARKS, '')) || undefined;
}

/** The type and id segments of a body's routes. */
function bodySegments(id: string): { type: UrlType; id: string } {
	const type = urlTypeFromId(id);
	return { type, id: id.slice(`${urlTypeToIdPrefix(type)}-`.length) };
}

/** A body's page: `/<type>/<id>/<name>`, or a planet's page for a planet id. */
export function bodyHref(id: string, name: string): string {
	const planet = planetOfObjectId(id);
	if (planet) return planetHref(planet.host, planet.n, name);
	return resolve('/[type]/[id]/[[name]]', { ...bodySegments(id), name: nameSegment(name) });
}

/** A planet's page: `/x/<host>/b/<n>/<name>`. */
export function planetHref(host: number, n: number, name: string): string {
	return resolve('/x/[id]/b/[n]/[[name]]', {
		id: String(host),
		n: String(n),
		name: nameSegment(name)
	});
}

/** A group's page: `/g/<slug>/<name>`, opening on the group's anchor, or the
 *  page of a figure of a culture: `/g/culture-<key>/f/<figure>/<name>`. */
export function groupHref(slug: string, name: string, figure?: string | null): string {
	if (figure) {
		return resolve('/g/[id]/f/[figure]/[[name]]', {
			id: slug,
			figure,
			name: nameSegment(name)
		});
	}
	return resolve('/[type]/[id]/[[name]]', {
		type: UrlType.Group,
		id: slug,
		name: nameSegment(name)
	});
}

/** A surface feature's page: `/<type>/<id>/f/<featureId>/<name>`, or the page
 *  of its `group` with the camera on the feature. */
export function featureHref(
	bodyId: string,
	featureId: FeatureId,
	name: string,
	group?: string
): string {
	if (group) return `${groupHref(group, '')}?focus=${formatNavEnd(bodyId, featureId)}`;
	return resolve('/[type]/[id]/f/[featureId]/[[name]]', {
		...bodySegments(bodyId),
		featureId: String(featureId),
		name: nameSegment(name)
	});
}

/** The page a search hit opens. */
export function searchHitHref(hit: SearchHit, name: string): string {
	if (hit.kind === 'feature') return featureHref(hit.body_id, hit.feature_id, name, hit.group);
	if (hit.kind === 'group') {
		const { slug, figure } = groupHitPage(hit);
		return groupHref(slug, name, figure);
	}
	return bodyHref(hit.id, name);
}
