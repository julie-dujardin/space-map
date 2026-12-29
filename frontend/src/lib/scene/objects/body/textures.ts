import { MeshStandardMaterial, type Scene, type Texture, type TextureLoader } from 'three';
import { kmToScene } from '#lib/math/units.ts';
import {
	effectiveRadiusKm,
	isExoplanet,
	isExtrasolar,
	type PositionedBody
} from '#lib/types/objects.ts';
import { versionedUrl } from '#lib/fetch/data-base.ts';
import { getLocale, host } from '#lib/host.ts';
import { starPageName } from '#lib/fetch/extrasolar/star-name.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { getLabelVariant, hasLargeLabel, setLabelName } from '../../label/factory';
import { syncAtmosphereEllipsoid } from '../surface/atmosphere';
import { attachRingBundles } from '../surface/ring-attach';
import { syncSunTransmittanceUniforms } from '../surface/sun-transmittance';
import { syncReliefRamp } from '../surface/relief-ramp';
import { disposeChain, reviveChain } from '../surface/tile-chain';
import { setShapeModelMap, setSurfaceMap } from './model-texture';
import { untexturedSurfaceColour } from './surface-albedo';
import { isModelBearing } from './model';
import type { BodyObjects } from '../../types';
import { applyBodyOrientation } from './orientation-apply';
import { loadSiblingLayer, unloadSiblingLayer } from './sibling-layers';
import { type PickFields, showsTerrain } from './surface-choice';
import { type PickedSurface, surfaceOf } from './system';
import { jdToDate } from '#lib/time/jd.ts';

/** Ordered tier names: lower → higher resolution. Index = rank. */
export const TIER_NAMES = ['low', 'medium', 'high'] as const;
export type TierName = (typeof TIER_NAMES)[number];

/** Numeric rank for `tier` (0=low … 2=high), or -1 if unrecognised. */
export function tierRank(tier: string | undefined): number {
	if (tier === undefined) return -1;
	return TIER_NAMES.indexOf(tier as TierName);
}

/**
 * Highest tier in `available` whose rank is ≤ `maxRank`, or undefined if none
 * qualify. Shared by the LOD pass: surface stepping up to the screen-size
 * target, or cloud clamping down to whatever tiers its bundle ships.
 */
export function highestAvailableTier(maxRank: number, available: string[]): TierName | undefined {
	for (let r = maxRank; r >= 0; r--) {
		const name = TIER_NAMES[r];
		if (available.includes(name)) return name;
	}
	return undefined;
}

/**
 * Tier to load after `current` on the way to `desiredRank`. A map starts from
 * its low tier: a body whose tiers are not listed can lack the higher ones.
 */
export function nextTier(
	current: string | undefined,
	desiredRank: number,
	available: string[]
): TierName | undefined {
	const first = current ? undefined : highestAvailableTier(tierRank('low'), available);
	return first ?? highestAvailableTier(desiredRank, available);
}

/**
 * URL for a body's texture at a given tier/frame: `{tier}.webp`, or
 * `{tier}_NN.webp` for monthly bodies (see docs/export-format/textures.md).
 */
export function textureUrlFor(id: string, tier: string, frame: number | undefined): string {
	if (frame === undefined) return versionedUrl(`/v1/textures/${id}/${tier}.webp`, 'textures');
	return versionedUrl(
		`/v1/textures/${id}/${tier}_${String(frame).padStart(2, '0')}.webp`,
		'textures'
	);
}

/**
 * Which frame of a multi-frame texture to show for `jd`, from 1. The frames
 * divide the year into equal parts from January: 12 are months, 4 quarters.
 */
export function textureFrameForJd(jd: number, frames: number | undefined): number | undefined {
	if (!frames || frames < 2) return undefined;
	return Math.floor((jdToDate(jd).getUTCMonth() * frames) / 12) + 1;
}

/** Load a texture tier/frame and swap it onto the body's material, disposing the prior map. */
async function swapBodyTexture(
	bo: BodyObjects,
	tier: string,
	frame: number | undefined,
	textureLoader: TextureLoader
): Promise<void> {
	if (!bo.mesh) return;
	// A host has said what this body looks like: fetching a tier of the map's
	// own would only download a picture to be taken straight back off.
	if (bo.appearance?.surfaceOwned) return;
	const fileId = bo.textureBundleId ?? bo.body.data.id;
	const gen = (bo.textureLoadGen ??= 0);
	bo.textureLoading = true;
	try {
		const texture = await new Promise<Texture>((resolve, reject) => {
			textureLoader.load(textureUrlFor(fileId, tier, frame), resolve, undefined, reject);
		});
		// Unloaded (debug toggle off / refocus) while in flight — don't re-attach.
		if (!bo.mesh || bo.textureLoadGen !== gen) {
			texture.dispose();
			return;
		}
		const material = bo.mesh.material as MeshStandardMaterial;
		const data = bo.body.data;
		setSurfaceMap(material, texture, data.color);
		// A loaded shape model samples the same map (equirect-projected).
		if (bo.model) setShapeModelMap(bo.model, texture, untexturedSurfaceColour(data), data.color);
		bo.pictureMap = bo.surfaceMap;
		bo.textureTier = tier;
		bo.textureFrame = frame;
	} catch (err) {
		console.warn(`Failed to load ${tier} texture for ${fileId}:`, err);
	} finally {
		if (bo.textureLoadGen === gen) bo.textureLoading = false;
	}
}

/** Drop the load in flight, and let the next one start. */
function forgetPicture(bo: BodyObjects): void {
	bo.textureLoadGen = (bo.textureLoadGen ?? 0) + 1;
	bo.textureLoading = false;
	bo.textureTier = undefined;
}

/**
 * Give the sphere and the shape model of a body with no surface map the
 * colour of its measured albedo. Call it when the colour, the albedo or the
 * law of the ground arrives. A map keeps the brightness it is published at.
 */
export function applySurfaceColour(bo: BodyObjects): void {
	// A star has no ground. A craft keeps the colours of its own model.
	if (!bo.mesh || !bo.photometry || isModelBearing(bo.body) || bo.appearance?.surfaceOwned) return;
	const material = bo.mesh.material as MeshStandardMaterial;
	if (material.map) return;
	untexturedSurfaceColour(bo.body.data, material.color);
	if (bo.model) setShapeModelMap(bo.model, null, material.color);
}

/**
 * Scale the mesh's uniform sphere into an ellipsoid with semi-axes (a, b, c)
 * km. The applyOrientation basis maps SPICE (X, Y, Z) to mesh local (X, Z, Y),
 * so X→a, Y→c, Z→b. `radiusScene` is bumped to the largest extent so
 * halo/label/LOD/occlusion checks match what's rendered. Marks
 * `bo.radiiApplied` so callers don't re-scale the same mesh.
 */
export function applyRadiiToMesh(
	bo: BodyObjects,
	radii: { a: number; b: number; c: number }
): void {
	if (!bo.mesh) return;
	const { a, b, c } = radii;
	const s = kmToScene(1) / bo.radiusScene;
	bo.mesh.scale.set(a * s, c * s, b * s);
	bo.radiusScene = kmToScene(Math.max(a, b, c));
	// Mesh-local x/y/z semi-axes (matches the scale order) for ellipsoid occlusion.
	bo.semiAxesScene = [kmToScene(a), kmToScene(c), kmToScene(b)];
	bo.body.drawnRadii = { a, b, c };
	// Reshape the scattering shell to match, and re-normalise sun-transmittance —
	// their baked mean-radius heights would put the equator off the datum otherwise.
	if (bo.atmosphere) {
		const eqKm = Math.max(a, b);
		syncAtmosphereEllipsoid(bo.atmosphere, eqKm, c, kmToScene(eqKm));
		for (const u of bo.sunTint ?? []) {
			syncSunTransmittanceUniforms(u, bo.atmosphere.params, kmToScene(eqKm), eqKm);
		}
	}
	bo.radiiApplied = true;
}

/**
 * Give `bo` the shape under its relief: the ellipsoid of `radii`, or the plain
 * sphere where a height map of whole radii (Vesta, Ceres) carries the shape
 * and `surface` shows it.
 */
export function syncShape(
	bo: BodyObjects,
	radii: { a: number; b: number; c: number } | undefined,
	heights: { absolute_radius: boolean } | undefined,
	surface: PickFields | undefined
): void {
	if (!bo.mesh || !(bo.radiusScene > 0)) return;
	if (!heights?.absolute_radius || !showsTerrain(surface)) {
		if (radii && !bo.radiiApplied) applyRadiiToMesh(bo, radii);
		return;
	}
	const radiusScene = kmToScene(effectiveRadiusKm(bo.body.data));
	if (bo.radiusScene === radiusScene && !bo.radiiApplied) return;
	bo.mesh.scale.setScalar(1);
	bo.radiusScene = radiusScene;
	bo.semiAxesScene = undefined;
	bo.body.drawnRadii = undefined;
	bo.radiiApplied = false;
	// Makes the sphere LOD build the geometry again, at this radius.
	bo.currentSegments = undefined;
}

/**
 * Make `surface` the map that `bo` draws. A new one is loaded from its low
 * tier up, by the caller or by the LOD pass; the old picture stays until then,
 * but not under a relief layer, which has no picture.
 */
export function adoptSurface(bo: BodyObjects, surface: PickedSurface | undefined): void {
	const changed = surface?.id !== bo.surfaceMap?.id;
	// An object bundle does not list the tiers that a system file does.
	if (!changed && !surface?.tiers) return;
	bo.surfaceMap = surface;
	bo.textureBundleId = surface?.id === bo.body.data.id ? undefined : surface?.id;
	bo.surfaceTiles = surface?.tiles;
	bo.artistImpression = surface?.artist_impression;
	bo.availableTiers = !surface || surface.from ? undefined : (surface.tiers ?? [...TIER_NAMES]);
	bo.availableFrames = surface?.frames;
	if (!changed) return;
	forgetPicture(bo);
	if (bo.tileOverlay) reviveChain(bo.tileOverlay.chain);
	if (!surface || surface.from) clearSurfaceMap(bo);
	syncReliefRamp(bo);
}

/** Take the surface map off the sphere and the shape model of `bo`. */
function clearSurfaceMap(bo: BodyObjects): void {
	const material = bo.mesh?.material as MeshStandardMaterial | undefined;
	// The picture of a host is not the map's own to take off.
	if (!material?.map || material.map === bo.appearance?.surfaceMap) return;
	material.map.dispose();
	material.map = null;
	untexturedSurfaceColour(bo.body.data, material.color);
	material.needsUpdate = true;
	// Don't leave the model sampling the disposed texture.
	if (bo.model) setShapeModelMap(bo.model, null, material.color);
}

/**
 * Initial low-tier texture load for standalone bodies (not part of a
 * pre-declared system — loadSystemData covers those). Also applies
 * orientation, triaxial radii, and ring bundles from the global JSON, and
 * forwards texture attribution to `ctx` so standalones (Bennu, Ceres) get
 * credited the same as system bodies.
 */
export async function loadBodyTexture(
	bo: BodyObjects,
	textureLoader: TextureLoader,
	currentJd: number,
	scene: Scene,
	maxTextureSize: number,
	ctx?: ContextManager
): Promise<void> {
	bo.mapsWanted = true;
	if (bo.textureTier || bo.textureLoading) return;
	// Its system file gives a planet of another star its maps (`loadPlanetMaps`).
	if (isExoplanet(bo.body)) return;
	// Texture/orientation/radii live in `detail.global`; the localized bundle
	// only carries the display name.
	const detail = await fetchObjectDetail(bo.body.data.id, false);
	ctx?.bodies.orientationRead.add(bo.body.data.id);
	if (!detail.global) return;

	// Runs before the map-texture early-return so bodies without a surface
	// map (most asteroids) still get their ellipsoid shape and spin axis.
	if (detail.global.orientation && !bo.body.orientation) {
		applyBodyOrientation(bo.body, detail.global.orientation, detail.global.nut_prec, ctx);
	}
	const { texture, alternates, layers, displacement, radii } = detail.global;
	const ownMaps = { texture, alternates, layers, displacement };
	syncShape(bo, radii, displacement, surfaceOf(bo.body.data.id, ownMaps));

	// Ring annuli for the ringed small bodies — before the texture early-return,
	// since none of the four has a surface map.
	if (detail.global.rings?.length) {
		await Promise.allSettled(
			attachRingBundles(
				bo.body.data.id,
				bo.body.data.id,
				detail.global.rings,
				detail.global.radii,
				bo,
				scene,
				maxTextureSize,
				ctx
			)
		);
	}

	// Small bodies carry their measured colour and albedo under `sbdb`.
	const data = bo.body.data;
	data.color = detail.global.sbdb?.color ?? detail.global.color;
	data.geometricAlbedo = detail.global.sbdb?.geometric_albedo ?? detail.global.geometric_albedo;
	data.lunarWeightScale = detail.global.lunar_weight_scale;
	if (bo.photometry) bo.photometry.uLunarWeightScale.value = data.lunarWeightScale ?? 1;
	applySurfaceColour(bo);

	if (!detail.global.map_texture_available) return;
	const bodyId = bo.body.data.id;
	const { systemId, maps } = (bo.surfaceMaps ??= {
		// A planet or a moon can get here before its system file does.
		systemId: ctx?.visibility.resolveSystemId(bo.body) ?? bodyId,
		maps: ownMaps,
		radii
	});
	const surface = surfaceOf(bodyId, maps);
	ctx?.credits.setSurface(bodyId, systemId, surface);
	adoptSurface(bo, surface);
	// DEM sibling — standalones load it here since they skip the per-system path.
	await loadSiblingLayer('topography', bodyId, systemId, detail.global, bo, {
		textureLoader,
		currentJd,
		ctx
	});

	if (bo.textureTier || bo.textureLoading) return;
	// Debug: surface texture off → the sphere shows its flat base tint only.
	if (!sceneSettings().showSurfaceTexture) return;
	// No map within reach leaves the sphere on its base tint, and a relief layer has no picture.
	if (!bo.availableTiers) return;
	await swapBodyTexture(bo, 'low', textureFrameForJd(currentJd, bo.availableFrames), textureLoader);
}

/**
 * Give a promoted body's label the name from its detail bundle, after the body
 * shows. A body with no name yet gets the name of its page, also in its link.
 * A star replaces its Metadata name with its name in the reader's language:
 * the Metadata table has only the global one. An object whose only name is its
 * id gets no label. No-op for a label with `variant: 'none'` (debris, etc.).
 */
export async function loadBodyLabel(bo: BodyObjects): Promise<void> {
	if (!bo.label) return;
	const data = bo.body.data;
	const unnamed = !data.name;
	const star = isExtrasolar(bo.body);
	if (!unnamed && !star) return;
	// Its English name is its global name, which its label has already.
	if (!unnamed && getLocale() === 'en') return;
	const resolved = await nameOf(bo.body).catch(() => '');
	if (!resolved || resolved === data.id) return;
	// The Metadata name gives way. Another body keeps a name that another path
	// wrote while the bundle was in flight.
	if (star) data.name = resolved;
	else data.name ??= resolved;
	setLabelName(bo, resolved, getLabelVariant(bo.body), hasLargeLabel(bo.body));
	const href = unnamed && host().bodyHref(data.id, resolved);
	if (href) (bo.label.element as HTMLAnchorElement).href = href;
}

/** The name of a star's page, or the name in a body's detail bundle. */
async function nameOf({ data, extrasolar }: PositionedBody): Promise<string | undefined> {
	if (extrasolar) return starPageName(extrasolar.record);
	const detail = await fetchObjectDetail(data.id, data.hasLocalized);
	return detail?.localized?.name ?? detail?.global?.name;
}

/** Drop a body's loaded texture, reverting its material to base tint. No-op if nothing is loaded. */
export function unloadBodyTexture(bo: BodyObjects): void {
	if (!bo.mesh) return;
	forgetPicture(bo);
	bo.mapsWanted = false;
	unloadSiblingLayer('topography', bo);
	// The emissive map stays, and its windows with it.
	if (bo.tileOverlay) disposeChain(bo.tileOverlay.chain);
	clearSurfaceMap(bo);
}

/** Load a specific texture tier/frame onto a body's material. No-op if already
 *  loaded, the tier is unavailable, or another load is in flight. */
export async function loadBodyTextureTier(
	bo: BodyObjects,
	tier: string,
	frame: number | undefined,
	textureLoader: TextureLoader
): Promise<void> {
	if (bo.textureLoading) return;
	if (!bo.availableTiers?.includes(tier)) return;
	if (bo.textureTier === tier && bo.textureFrame === frame) return;
	await swapBodyTexture(bo, tier, frame, textureLoader);
}
