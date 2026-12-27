/**
 * The Images tab's shelves, in display order. A page's pictures come from
 * several selections, one per subject: the object's own (`images`), its ring
 * system (`ring_images`), the items its tabs are about (`tab_galleries`), and
 * the pooled galleries the exporter attaches (`galleries`). Assembles them
 * into the ordered list the panel renders and the `&gal=` URL indexes into.
 */

import type { Snippet } from 'svelte';
import type { LoadedChart } from '#lib/fetch/extrasolar/figures.ts';
import { imageLabel } from './images';
import type { ImageGalleryData, ObjectImage } from './object-data';

/** URL token for the subject's own pictures — the shelf that always leads. */
export const MAIN_GALLERY = 'main';
/** URL token for the ring-system shelf, linked from the Rings tab. */
export const RINGS_GALLERY = 'rings';
/** URL token for the atmosphere shelf, linked from the Structure tab. */
export const ATMOSPHERE_GALLERY = 'atmosphere';
/** URL token for the shelf pooled from the body's moons, linked from Members. */
export const MOONS_GALLERY = 'moons';
/** URL token for the shelf pooled from its named surface features. */
export const FEATURES_GALLERY = 'features';
/** URL token for the Planets page's shelf of exoplanet pictures, linked from
 *  its Exoplanets tab. */
export const EXOPLANETS_GALLERY = 'exoplanets';

/** What `&img=` holds for the chart of a shelf. The chart has no index, so
 *  the indexes of the images do not depend on it. */
export const CHART_PICTURE = 'chart';

/** A picture of a shelf: the index of an image, or the chart. */
export type ShelfPicture = number | typeof CHART_PICTURE;

/** The chart of a figure of a sky culture: a picture that the browser draws. */
export interface StarChartPicture {
	/** The group slug of the culture. */
	slug: string;
	/** The figure's segment in its URL. */
	figure: string;
	/** What the chart draws, from the files that the page holds. */
	load: () => Promise<LoadedChart>;
}

export interface Gallery {
	/** Stable URL token: a fixed name, or a member's Object.id. */
	key: string;
	title: string;
	images: ObjectImage[];
	/** Leads the shelf. An image index counts `images` alone. */
	chart?: StarChartPicture;
	/** Object.id the whole shelf is about, linked under its title. */
	subjectId?: string;
	/** The shelf is the hero of its tab, so a link to the tab shows its first
	 *  picture rather than the page's. */
	tabHero?: boolean;
}

/**
 * Where a shelf, or a picture inside one, leads: the object it is about, or
 * the tab on this page covering the same subject. Resolved by the drawer —
 * only it knows the host body, tabs and localized names — keeping the
 * gallery components unaware of routing.
 */
export interface ShelfLink {
	/** Where it lands — what the jump changes. */
	label: string;
	/** What the jump keeps: the tab reached on another object's shelf, the
	 *  object itself on a shelf leading to another of its tabs. */
	kind: string;
	/** Absent only when there is no appState to serialize against. */
	href?: string;
	open: () => void;
	/** The destination's own picture, for the tile in the panel. Awaited there;
	 *  the viewer's caption renders the link as text and ignores it. */
	hero?: string | Promise<string | undefined>;
	/** Backdrop drawn instead of any photograph — for a subject whose pictures
	 *  are the shelf itself, where a portrait would only repeat it. */
	background?: Snippet;
}

/** How many pictures the page holds, across every shelf. Deduped by
 *  filename — the ring selection can repeat one of the object's own. */
export function imageCount(galleries: Gallery[]): number {
	const files = new Set<string>();
	let charts = 0;
	for (const gallery of galleries) {
		for (const image of gallery.images) files.add(image.file);
		if (gallery.chart) charts++;
	}
	return files.size + charts;
}

/** How many pictures one shelf holds. */
export function shelfCount(gallery: Gallery): number {
	return gallery.images.length + (gallery.chart ? 1 : 0);
}

type Shelf = Pick<Gallery, 'images' | 'chart'>;

/** The place of a picture among the slides of the viewer, where the chart
 *  leads. Null when the shelf holds no such picture. */
export function pictureSlide(shelf: Shelf, picture: ShelfPicture): number | null {
	const lead = shelf.chart ? 1 : 0;
	if (picture === CHART_PICTURE) return lead ? 0 : null;
	return picture >= 0 && picture < shelf.images.length ? picture + lead : null;
}

/** The picture at a slide of the viewer. */
export function slidePicture(shelf: Shelf, slide: number): ShelfPicture {
	if (!shelf.chart) return slide;
	return slide === 0 ? CHART_PICTURE : slide - 1;
}

/** The bundle fields a gallery list is assembled from — object or group. */
export interface GallerySource {
	images?: ObjectImage[];
	ring_images?: ObjectImage[];
	tab_galleries?: ImageGalleryData[];
	galleries?: ImageGalleryData[];
	star_chart?: StarChartPicture;
}

/**
 * The one picture that stands for a page — its own first, else the leading
 * shelf's. A collection owns no pictures of its subject: its members are the
 * subject, so the first member shelf is what it looks like.
 */
export function heroImage<I = ObjectImage>(
	source: { images?: I[]; galleries?: { images?: I[] }[] } | null | undefined
): I | undefined {
	return source?.images?.[0] ?? source?.galleries?.[0]?.images?.[0];
}

/**
 * A galaxy's own pictures with its survey picture `hero`: after the
 * photographs, before the survey cutouts. So it leads the page unless a
 * photograph exists.
 */
export function withGalaxyHero<I extends Pick<ObjectImage, 'survey'>>(
	images: I[] | undefined,
	hero: I | null | undefined
): I[] | undefined {
	if (!hero) return images;
	const own = images ?? [];
	return [...own.filter((i) => !i.survey), hero, ...own.filter((i) => i.survey)];
}

/** Shelf order mirroring the drawer's tab bar: the object's own pictures
 *  lead, then one shelf per aspect. A shelf naming a subject rather than an
 *  aspect (a collection's members) has no tab to follow and trails behind. */
const SHELF_ORDER = [
	MAIN_GALLERY,
	EXOPLANETS_GALLERY,
	FEATURES_GALLERY,
	ATMOSPHERE_GALLERY,
	'interior',
	RINGS_GALLERY,
	MOONS_GALLERY
];

function shelfRank(key: string): number {
	const rank = SHELF_ORDER.indexOf(key);
	return rank === -1 ? SHELF_ORDER.length : rank;
}

/**
 * Assemble the shelves for one page. The caller owns the words: `subjectName`
 * resolves a pooled entry's subject (an Object.id, or an IAU feature id) to
 * its localized name, `shelfTitle` names the shelves the exporter keys by
 * kind (rings, atmosphere, …); a shelf neither knows falls back to its key.
 */
export function buildGalleries(
	source: GallerySource | undefined,
	displayName: string,
	subjectName?: (subject: string) => string | undefined,
	shelfTitle?: (key: string) => string | undefined
): Gallery[] {
	if (!source) return [];
	const out: Gallery[] = [];
	const chart = source.star_chart;
	if (source.images?.length || chart) {
		out.push({ key: MAIN_GALLERY, title: displayName, images: source.images ?? [], chart });
	}
	if (source.ring_images?.length) {
		out.push({
			key: RINGS_GALLERY,
			title: shelfTitle?.(RINGS_GALLERY) ?? RINGS_GALLERY,
			images: source.ring_images
		});
	}
	for (const gallery of source.tab_galleries ?? []) {
		if (!gallery.images?.length) continue;
		out.push({
			key: gallery.key,
			title: shelfTitle?.(gallery.key) ?? gallery.key,
			images: gallery.images,
			tabHero: true
		});
	}
	for (const gallery of source.galleries ?? []) {
		if (!gallery.images?.length) continue;
		const named = gallery.subject ? subjectName?.(gallery.subject) : undefined;
		out.push({
			key: gallery.key,
			title: shelfTitle?.(gallery.key) ?? named ?? gallery.key,
			images: gallery.images,
			subjectId: gallery.subject
		});
	}
	// Stable: the member shelves all rank the same and keep the order they came in.
	return out.sort((a, b) => shelfRank(a.key) - shelfRank(b.key));
}

/**
 * What a tile is captioned with, best first: the reading-language title, the
 * exporter's base-language one, the subject it's a picture of (a pooled
 * shelf's subject often says more than the picture's own name), then the
 * Commons filename.
 */
export function imageTitle(
	image: ObjectImage,
	localized?: Record<string, string>,
	subjectName?: (subject: string) => string | undefined
): string {
	const subject = image.subject === undefined ? undefined : subjectName?.(String(image.subject));
	return localized?.[image.file] ?? image.title ?? subject ?? imageLabel(image.file);
}

/** The shelf a `&gal=` token names, or undefined when it names none. */
export function findGallery(galleries: Gallery[], key: string | null): Gallery | undefined {
	if (key === null) return undefined;
	return galleries.find((gallery) => gallery.key === key);
}
