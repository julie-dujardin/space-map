/** What the drawer is currently focused on. Body/feature variants anchor on
 *  a host `PositionedBody`; the group variant has no body — it only filters
 *  what renders. */

import { classNameFromSlug, FLAG_SLUG_PREFIX, orbitClassLabel } from '#lib/charts/orbit-zones.ts';
import {
	FEATURE_TYPE_SLUG_PREFIX,
	figureKey,
	isFamilySlug,
	SKY_CULTURE_SLUG_PREFIX
} from '#lib/fetch/groups/registry.ts';
import { categoryLabel, familyLabel } from '#lib/format/group.ts';
import { localName } from '#lib/format/name.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import type { NomenclatureFeature } from '#lib/fetch/nomenclature/fetch.ts';
import type { PlanetAnchor, PositionedBody } from '#lib/types/objects.ts';
import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { recordName } from '#lib/format/star.ts';
import { pageOf, type DrawerTab, type MapViewState } from './view';
import * as m from '#lib/paraglide/messages.js';

export type Focusable =
	| { kind: 'body'; body: PositionedBody }
	| { kind: 'feature'; body: PositionedBody; feature: NomenclatureFeature }
	/** `figure` is the page of a figure of the culture `slug`. */
	| { kind: 'group'; slug: string; figure?: string | null }
	/** An object of the extrasolar catalogue; its records come with it. */
	| { kind: 'star'; body: PositionedBody; record: ExtrasolarRecord }
	/** A planet of the extrasolar catalogue, with its system file's records. */
	| { kind: 'planet'; body: PositionedBody; anchor: PlanetAnchor };

/** Full in-session object navigation: coverage snap + URL focus + camera
 *  fly-to. Provided by MapPage via setContext('focusObject') — a bare
 *  `appState.setFocus` only rewrites the URL and never reaches the renderer,
 *  so the drawer (driven by the renderer's focus) would not follow.
 *
 *  `moveCamera: false` selects the body (drawer follows) without the zoom
 *  fly-in — used for comet fragments/parents, whose tiny meshes aren't worth
 *  flying to. */
export type FocusObject = (
	id: string,
	name: string,
	opts?: {
		moveCamera?: boolean;
		/** Open the page over the view: the camera and the object it is on
		 *  stay. For an object that holds what is in view, such as its galaxy. */
		keepView?: boolean;
		tab?: Exclude<DrawerTab, 'overview'>;
		/** Narrow the Surface tab to one feature type on arrival. */
		featureType?: string;
	}
) => void;

/** Open a surface feature on its host body, streaming the body in if the
 *  camera isn't already in that system (a feature-type page lists features
 *  across every body). `group` is the page that stands in for the feature's,
 *  read from the export when left out. Provided by MapPage on the
 *  `focusFeature` context. */
export type FocusFeature = (
	bodyId: string,
	featureId: FeatureId,
	name: string,
	group?: string
) => void;

/** Stable identity for cache/dedupe keys (detail-fetch effects, log dedupe). */
export function focusableKey(f: Focusable): string {
	if (f.kind === 'feature') return `feature-${f.feature.featureId}`;
	if (f.kind === 'group') return `group-${f.figure ? figureKey(f.slug, f.figure) : f.slug}`;
	return f.body.data.id;
}

/** `focusableKey` of the page a view names, known before its focusable is. */
export function viewPageKey(view: MapViewState): string {
	const page = pageOf(view);
	if (page.kind === 'feature') return `feature-${page.featureId}`;
	if (page.kind === 'group') {
		return `group-${page.figure ? figureKey(page.slug, page.figure) : page.slug}`;
	}
	return page.id;
}

/** Header fallback while the detail bundle is loading. A body with no name
 *  shows its id, as its page does, and a place of the extrasolar catalogue its
 *  class. Orbit-class and flag group labels are
 *  bundled, so those resolve without the detail fetch. */
export function focusableFallbackName(f: Focusable): string {
	if (f.kind === 'feature') return f.feature.name;
	if (f.kind === 'group') return f.figure ? m.loading() : groupSlugLabel(f.slug);
	if (f.kind === 'star') return recordName(f.record);
	if (f.kind === 'planet') return localName(f.anchor.planet);
	return f.body.data.name ?? f.body.data.id;
}

/** Bundled label for a group slug: orbit classes and NEO/PHA flags resolve
 *  locally; other group types fall back to the slug itself. */
export function groupSlugLabel(slug: string): string {
	const className = classNameFromSlug(slug);
	if (className != null) return orbitClassLabel(className);
	if (slug === `${FLAG_SLUG_PREFIX}neo`) return m.neo();
	if (slug === `${FLAG_SLUG_PREFIX}pha`) return m.pha();
	// These carry their English name in the slug — a readable stand-in until the
	// localized bundle lands.
	const prefix = [FEATURE_TYPE_SLUG_PREFIX, SKY_CULTURE_SLUG_PREFIX].find((p) =>
		slug.startsWith(p)
	);
	if (prefix) {
		const name = slug.slice(prefix.length).replace(/[-_]/g, ' ');
		return name.charAt(0).toUpperCase() + name.slice(1);
	}
	if (isFamilySlug(slug)) return familyLabel(slug);
	return categoryLabel(slug);
}
