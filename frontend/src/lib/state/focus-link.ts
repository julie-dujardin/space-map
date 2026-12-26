/**
 * Shared link behaviour for in-app navigation.
 *
 * Anything that moves the app to another view renders an `<a href>` (so
 * middle-click / ⌘-click open a real URL, and the status bar shows where it
 * goes) whose left-click is intercepted to navigate in-session instead. This
 * bundles the repeated pieces: the href for each kind of target, the
 * modified-click test, and the click handler that focuses + flies the camera.
 */
import type { ShelfPicture } from '#lib/fetch/objects/galleries.ts';
import type { RouteOption, TripState } from '#lib/travel/trip.ts';
import { isModifiedClick } from '#lib/modified-click.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import {
	CAT_GALAXIES,
	CAT_NEBULAE,
	CAT_PLANETARY_SYSTEMS,
	CAT_STAR_SYSTEMS,
	CAT_STARS,
	isFamilySlug,
	MISSION_SLUG_PREFIX
} from '#lib/fetch/groups/registry.ts';
import type { AppState } from './app-state.svelte';
import type { FocusFeature, FocusObject } from './focusable';
import { UrlType, type DrawerTab } from './view';
import {
	applyFeature,
	applyFocus,
	applyGallery,
	applyGroup,
	applyImage,
	applyNav,
	applyQuad,
	applyTab,
	isSkyPage,
	serializeUrl,
	urlTypeFromId,
	type GroupOpen,
	type NavEnd
} from './url';

/** The focus URL for a body; `undefined` until appState is available. Pass
 *  `tab` to land on a non-overview drawer tab (e.g. a planet's Moons tab), and
 *  `featureType` to arrive with the Surface list already narrowed to one type. */
export function focusHref(
	appState: AppState | undefined,
	id: string,
	name: string,
	tab?: Exclude<DrawerTab, 'overview'>,
	featureType?: string
): string | undefined {
	if (!appState) return undefined;
	return serializeUrl(
		applyFocus(appState.view, { type: urlTypeFromId(id), id, name, tab, featureType })
	);
}

/** The URL for another drawer tab on the object already in view. */
export function tabHref(appState: AppState | undefined, tab: DrawerTab): string | undefined {
	return appState ? serializeUrl(applyTab(appState.view, tab)) : undefined;
}

/** The categories that a member outside the Solar System can lead. */
const FAR_CATEGORIES = [
	CAT_STARS,
	CAT_STAR_SYSTEMS,
	CAT_PLANETARY_SYSTEMS,
	CAT_NEBULAE,
	CAT_GALAXIES
];

/** Whether opening a group can fly from the body in view to the group's lead
 *  member: its page tells for sure, and a link is written before that loads. */
function mayFlyToLead(slug: string, viewId: string): boolean {
	if (slug.startsWith(MISSION_SLUG_PREFIX)) return urlTypeFromId(viewId) !== UrlType.Probe;
	return !isExtrasolarObjectId(viewId) && (isFamilySlug(slug) || FAR_CATEGORIES.includes(slug));
}

/** The URL for a `/g/<slug>` collection page. It holds the camera in view, as a
 *  click does, unless the click can move it: the page then finds its own.
 *  `framed` for a link whose click frames the group, as from search. */
export function groupHref(
	appState: AppState | undefined,
	slug: string,
	name: string,
	{ framed = false, ...open }: GroupOpen & { framed?: boolean } = {}
): string | undefined {
	if (!appState) return undefined;
	const moves = framed || mayFlyToLead(slug, appState.view.id);
	return serializeUrl(applyGroup(appState.view, slug, name, open), {
		camera: isSkyPage(slug) || !moves
	});
}

/** The URL for the `/nav` trip planner; either end may be null. `terms` sets
 *  the trip fields the link is about — the orbit an end is met in, say. */
export function navHref(
	appState: AppState | undefined,
	from: string | NavEnd | null,
	to: string | NavEnd | null = null,
	terms?: Partial<TripState>
): string | undefined {
	return appState ? serializeUrl(applyNav(appState.view, from, to, terms)) : undefined;
}

/** The current view with the trip reading one named trajectory — where a
 *  route row in the planner leads. */
export function tripRouteHref(
	appState: AppState | undefined,
	trip: TripState,
	profile: RouteOption
): string | undefined {
	return appState ? serializeUrl({ ...appState.view, trip: { ...trip, profile } }) : undefined;
}

/** The URL for the image viewer opened on one picture. Pass the gallery key when
 *  the link also has to switch shelves — the index counts into that gallery. */
export function imageHref(
	appState: AppState | undefined,
	index: ShelfPicture,
	gallery?: string
): string | undefined {
	if (!appState) return undefined;
	const base = gallery === undefined ? appState.view : applyGallery(appState.view, gallery);
	return serializeUrl(applyImage(base, index));
}

/** The URL for one image gallery under the Images tab, or its shelf index. */
export function galleryHref(
	appState: AppState | undefined,
	key: string | null
): string | undefined {
	return appState ? serializeUrl(applyGallery(appState.view, key)) : undefined;
}

/** The URL for the Surface tab narrowed to one quadrangle, or all of them. */
export function quadHref(appState: AppState | undefined, code: string | null): string | undefined {
	return appState ? serializeUrl(applyQuad(appState.view, code)) : undefined;
}

/** Click handler that focuses a body in-app (suppressing the href nav), unless
 *  the click is modified. Flies the camera to it by default. */
export function focusClick(
	focusObject: FocusObject | undefined,
	id: string,
	name: string,
	opts?: {
		moveCamera?: boolean;
		tab?: Exclude<DrawerTab, 'overview'>;
		featureType?: string;
	}
): (e: MouseEvent) => void {
	return (e) => {
		if (isModifiedClick(e) || !focusObject) return;
		e.preventDefault();
		focusObject(id, name, {
			moveCamera: opts?.moveCamera ?? true,
			tab: opts?.tab,
			featureType: opts?.featureType
		});
	};
}

/** Click handler that opens a `/g/<slug>` collection page in-app, unless the
 *  click is modified. */
export function groupClick(
	appState: AppState | undefined,
	slug: string,
	name: string,
	open?: GroupOpen
): (e: MouseEvent) => void {
	return (e) => {
		if (isModifiedClick(e) || !appState) return;
		e.preventDefault();
		appState.setGroup(slug, name, open);
	};
}

/** The three kinds of thing a link in the drawer can point at. Member rows and
 *  the entity chips both carry all three, so routing takes the smallest shape
 *  that tells them apart rather than either side's exported entry. */
export interface LinkTarget {
	/** Object id, or the host body of a feature row. */
	id?: string;
	/** Group slug; set → the link opens `/g/<slug>` instead of focusing. */
	group?: string;
	/** With `group`: the link opens this figure of a culture. */
	figure?: string;
	/** IAU feature id; set → the link opens that feature on `id`. */
	feature_id?: number;
}

/** What a link needs from context to open in-session. */
export interface LinkNav {
	appState: AppState | undefined;
	focusObject: FocusObject | undefined;
	focusFeature: FocusFeature | undefined;
	/** Fragment lists pass false: select the piece without flying to its mesh. */
	moveCamera?: boolean;
}

export function targetHref(
	appState: AppState | undefined,
	target: LinkTarget,
	name: string
): string | undefined {
	if (target.group) return groupHref(appState, target.group, name, { figure: target.figure });
	if (!target.id) return undefined;
	if (target.feature_id != null && appState) {
		return serializeUrl(
			applyFeature(appState.view, {
				bodyId: target.id,
				featureId: target.feature_id,
				featureName: name
			})
		);
	}
	return focusHref(appState, target.id, name);
}

/** Plain left-click opens the target in-session; anything else is the browser's,
 *  and so is a click with nothing in context to open it with. */
export function targetClick(
	nav: LinkNav,
	target: LinkTarget,
	name: string
): (e: MouseEvent) => void {
	if (target.group) return groupClick(nav.appState, target.group, name, { figure: target.figure });
	const id = target.id;
	if (!id) return () => {};
	const featureId = target.feature_id;
	// A feature is streamed in and framed on its host body.
	if (featureId != null) {
		return (e) => {
			if (isModifiedClick(e) || !nav.focusFeature) return;
			e.preventDefault();
			nav.focusFeature(id, featureId, name);
		};
	}
	return focusClick(nav.focusObject, id, name, { moveCamera: nav.moveCamera });
}
