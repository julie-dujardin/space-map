/**
 * Finding the pictures a body has. Everything drawable about a surface —
 * the map itself, the cloud snapshots over it, the lights on its night side —
 * is exported as a separate equirectangular bundle; this reads which ones
 * exist and turns them into URLs and credits.
 */

import { dataBase, versionedUrl } from '#lib/fetch/data-base.ts';
import {
	fetchObjectDetail,
	groundColour,
	type GlobalObjectData
} from '#lib/fetch/objects/object-data.ts';
import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import type { CreditWork } from '#lib/credits/credit-works.ts';
import type { TextureDistribution } from '#lib/host.ts';
import {
	pickSurface,
	type PickFields,
	type SurfaceChoice
} from '#lib/scene/objects/body/surface-choice.ts';
import { isNumeric } from '#lib/scene/objects/surface/colour-ramp.ts';
import type { DisplacementMeta } from '#lib/scene/objects/surface/displacement.ts';
import {
	type CloudMeta,
	type CloudStackMeta,
	cloudFrameForJd,
	cloudLayer
} from '#lib/scene/objects/surface/clouds.ts';
import { textureFrameForJd } from '#lib/scene/objects/body/textures.ts';
import type { TilesBlock } from '#lib/scene/types.ts';
import type { ReliefColours } from './relief-picture';

/** What every texture bundle in the export says about itself. */
export interface BundleMeta {
	id: string;
	tiers: string[];
	/** Snapshot ids for a bundle that changes with time; absent for a still one.
	 *  Each is the start of the span it covers. */
	frames?: string[];
	/** Runs of real coverage, `[firstSlot, lastSlot]`; between them there is no data. */
	coverage?: [string, string][];
	source: string;
	organisation: string;
	license?: string;
	/** Who may serve it; absent where anyone may. */
	distribution?: TextureDistribution;
	type: string;
	attribution?: string;
	credits?: CreditWork[];
	description?: string;
	/** The tile pyramid of the same picture, where it has one. */
	tiles?: TilesBlock;
}

/** Resolution tiers, coarsest first. */
const TIER_ORDER = ['low', 'medium', 'high'];

/** The kinds of picture a body's surface is exported as, each its own bundle. */
export type BundleKind = 'surface' | 'clouds' | 'night';

/** The bundles behind one body's flat map. `monthlyFrames` and the fields of a
 *  picked map only ever arrive on a surface, and `stack` on clouds, but the kinds
 *  are otherwise one shape. */
export type BodySources = {
	[K in BundleKind]?: BundleMeta &
		PickFields & {
			monthlyFrames?: number;
			/** The snapshots of the clouds that have heights, in the stacked set. */
			stack?: CloudStackMeta;
			/** The colours of a surface that is drawn from its heights. */
			relief?: ReliefColours;
		};
} & {
	/** The measured colour of the ground. */
	color?: string;
	/** Mean radius in kilometres, where the export states the body's figure.
	 *  Lets a distance along the surface be turned into an angle. */
	radiusKm?: number;
};

/**
 * Barycenter whose system file describes a body, or null when it has none.
 *
 * A planet or moon's NAIF code is its barycenter's followed by two more
 * digits, so the file is named by the first. Everything else — the Sun, and
 * the small bodies orbiting on their own — is read from its own bundle.
 */
export function systemIdFor(bodyId: string): string | null {
	const match = /^naif-(\d)\d\d$/.exec(bodyId);
	return match ? `naif-${match[1]}` : null;
}

/** A map as the export states it: its frames are counted. */
type MapBlock = Omit<BundleMeta, 'tiers' | 'frames'> & { tiers?: string[]; frames?: number };

/** One body as the export's system file writes it, which is not quite how the
 *  flat map wants it: the surface bundle is called `texture` and counts its
 *  frames rather than naming them, so that one is mapped across by hand. */
interface SystemEntry {
	tiers?: string[];
	/** Triaxial radii in kilometres, along the body-fixed axes. */
	radii?: { a: number; b: number; c: number };
	color?: string;
	texture?: Omit<MapBlock, 'id'>;
	/** Maps ranked below `texture`, best first, each its own bundle. */
	alternates?: (MapBlock & { fallback_only?: boolean })[];
	/** Maps that instruments made. */
	layers?: (MapBlock & LayerFields)[];
	displacement?: DisplacementMeta;
	clouds?: BundleMeta & CloudMeta;
	night?: BundleMeta;
}

async function fetchJson<T>(url: string): Promise<T | null> {
	try {
		const response = await fetch(url);
		if (!response.ok) return null;
		return (await response.json()) as T;
	} catch {
		return null;
	}
}

/** What a body's own record says of its map: the same blocks a system file
 *  carries, less the tiers. */
export type StandaloneRecord = Pick<
	GlobalObjectData,
	| 'map_texture_available'
	| 'texture'
	| 'alternates'
	| 'layers'
	| 'displacement'
	| 'radii'
	| 'color'
	| 'sbdb'
>;

/** The tiers a bundle was written at, coarsest first. Nothing published says,
 *  so each file is asked after. */
async function tiersOf(bundleId: string): Promise<string[]> {
	const found = await Promise.all(
		TIER_ORDER.map((tier) =>
			fetch(versionedUrl(`/v1/textures/${bundleId}/${tier}.webp`, 'textures'), { method: 'HEAD' })
				.then((response) => response.ok)
				.catch(() => false)
		)
	);
	return TIER_ORDER.filter((_, i) => found[i]);
}

/**
 * The surface to draw of the maps a body has: the one of `choice`, or the best
 * one this viewer may serve. A relief layer is the heights of the body, with the
 * colours of its scale.
 */
function surfaceBundle(
	bodyId: string,
	maps: Pick<SystemEntry, 'texture' | 'tiers' | 'alternates' | 'layers' | 'displacement'>,
	choice: SurfaceChoice
) {
	const best = maps.texture && { ...maps.texture, id: bodyId, tiers: maps.tiers };
	const picked = pickSurface<MapBlock>(
		bodyId,
		[best, ...(maps.alternates ?? [])],
		maps.layers,
		choice
	);
	if (!picked?.from) return picked;
	const heights = maps.displacement;
	if (!heights || !isNumeric(picked.scale)) return undefined;
	const { scale_km, bias_km, null_km, tiers, tiles } = heights;
	const { scale, datum } = picked;
	return { ...picked, tiers, tiles, relief: { scale, scale_km, bias_km, null_km, datum } };
}

/**
 * The map of a body that appears in no system file — Ceres, Vesta, the small
 * bodies a probe has mapped — read off its own record. `tiers` answers for a
 * bundle the record does not list them for, which is the body's own.
 */
export async function fromRecord(
	bodyId: string,
	record: StandaloneRecord | null | undefined,
	tiers: (bundleId: string) => Promise<string[]> = tiersOf,
	choice?: SurfaceChoice
): Promise<BodySources> {
	if (!record?.map_texture_available || !record.texture) return {};
	const surface = surfaceBundle(bodyId, record, choice);
	if (!surface) return {};
	const written = surface.tiers ?? (await tiers(surface.id));
	if (written.length === 0) return {};
	const { frames, ...bundle } = surface;
	const radii = record.radii;
	return {
		surface: { ...bundle, tiers: written, monthlyFrames: frames },
		color: groundColour(record),
		radiusKm: radii ? (radii.a + radii.b + radii.c) / 3 : undefined
	};
}

async function fromBundle(bodyId: string, choice: SurfaceChoice): Promise<BodySources> {
	const detail = await fetchObjectDetail(bodyId, false).catch(() => null);
	return fromRecord(bodyId, detail?.global, tiersOf, choice);
}

/** Every picture the export has of this body's surface. Empty when it has no
 *  map at all, which is most of the catalogue. */
export async function loadBodySources(
	bodyId: string,
	choice?: SurfaceChoice
): Promise<BodySources> {
	const systemId = systemIdFor(bodyId);
	if (!systemId) return fromBundle(bodyId, choice);
	const system = await fetchJson<Record<string, SystemEntry>>(
		`${dataBase()}/v1/systems/${systemId}.json`
	);
	const entry = system?.[bodyId];
	if (!entry?.texture || !entry.tiers?.length) return fromBundle(bodyId, choice);
	const surface = surfaceBundle(bodyId, entry, choice);
	if (!surface?.tiers) return fromBundle(bodyId, choice);
	const { frames, tiers, ...bundle } = surface;
	const radii = entry.radii;
	return {
		surface: { ...bundle, tiers, monthlyFrames: frames },
		// Clouds and lights go with the default map alone.
		...(!surface.chosen && {
			// Its tiles are opacity alone, for the globe's shader.
			clouds: entry.clouds && { ...entry.clouds, tiles: undefined },
			night: entry.night
		}),
		color: entry.color,
		radiusKm: radii ? (radii.a + radii.b + radii.c) / 3 : undefined
	};
}

/** The maximum width of each tier. The export makes a picture smaller when it
 *  does not compress to the file size limit. No file is wider than its tier. */
export const TIER_WIDTH: Record<string, number> = { low: 2048, medium: 8192, high: 16383 };

/** The smallest tier with `width` pixels across the world, or the largest
 *  tier. A larger tier than the view can draw only costs memory. */
export function tierForWidth(width: number): string {
	return TIER_ORDER.find((tier) => TIER_WIDTH[tier] >= width) ?? TIER_ORDER[TIER_ORDER.length - 1];
}

/** The lesser of two tiers. */
export function lowerTier(a: string, b: string): string {
	return TIER_ORDER.indexOf(a) <= TIER_ORDER.indexOf(b) ? a : b;
}

/** The best tier a bundle ships at or below `wanted`, so a request never asks
 *  for a file that was never written. */
export function bestTier(tiers: readonly string[], wanted: string): string {
	const cap = TIER_ORDER.indexOf(wanted);
	for (let i = cap < 0 ? TIER_ORDER.length - 1 : cap; i >= 0; i--) {
		if (tiers.includes(TIER_ORDER[i])) return TIER_ORDER[i];
	}
	return tiers[0] ?? 'low';
}

/** The set of a cloud bundle that draws its snapshot at `jd`, and that snapshot. */
function snapshotAt(bundle: BundleMeta & { stack?: CloudStackMeta }, jd: number) {
	const frame = bundle.frames?.length && cloudFrameForJd(jd, bundle.frames, bundle.coverage);
	if (!frame) return undefined;
	return {
		frame,
		layer: cloudLayer({ id: bundle.id, tiers: bundle.tiers, stack: bundle.stack }, frame)
	};
}

/** Whether the picture of `bundle` at `jd` is a stacked cloud tier: grey, the
 *  opacity over the height of the cloud tops. */
export function stackedAt(bundle: BundleMeta & { stack?: CloudStackMeta }, jd: number): boolean {
	return !!snapshotAt(bundle, jd)?.layer.heightKm;
}

/**
 * URL of one picture out of a bundle, at a tier and a moment.
 *
 * Which file that is depends on what changes with time: nothing for most
 * bodies, the month for Earth's seasonal surface, and a dated snapshot for the
 * cloud overlays, of the set that has it.
 */
export function bundleUrl(
	bundle: BundleMeta & { monthlyFrames?: number; stack?: CloudStackMeta },
	tier: string,
	jd: number
): string {
	const id = bundle.id;
	const snapshot = snapshotAt(bundle, jd);
	if (snapshot) {
		const { frame, layer } = snapshot;
		const file = `${bestTier(layer.tiers, tier)}_${frame}`;
		return versionedUrl(`/v1/textures/${layer.id}/${file}.webp`, 'textures');
	}
	const month = textureFrameForJd(jd, bundle.monthlyFrames);
	if (month !== undefined) {
		const nn = String(month).padStart(2, '0');
		return versionedUrl(`/v1/textures/${id}/${tier}_${nn}.webp`, 'textures');
	}
	return versionedUrl(`/v1/textures/${id}/${tier}.webp`, 'textures');
}
