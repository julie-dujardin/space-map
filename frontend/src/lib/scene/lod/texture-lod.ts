import { type PerspectiveCamera, type TextureLoader, Vector3, type WebGLRenderer } from 'three';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import {
	loadBodyTextureTier,
	textureFrameForJd,
	tierRank,
	nextTier,
	highestAvailableTier
} from '#lib/scene/objects/body/textures.ts';
import type { PickedSurface } from '#lib/scene/objects/body/system.ts';
import { cloudTilesServe, updateCloudTiles } from '#lib/scene/objects/surface/cloud-tiles.ts';
import {
	cloudFrameForJd,
	cloudLayer,
	loadCloudModel,
	loadCloudTexture
} from '#lib/scene/objects/surface/clouds.ts';
import {
	PYRAMID_TIER,
	pyramidHeightsServe,
	swapDisplacementTier
} from '#lib/scene/objects/surface/displacement.ts';
import { reliefTilesServe, updateReliefTiles } from '#lib/scene/objects/surface/relief-tiles.ts';
import { chainSettled } from '#lib/scene/objects/surface/tile-chain.ts';
import { tilesServe, updateTileOverlay } from '#lib/scene/objects/surface/tile-overlay.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import { volumeWantsHeights } from '#lib/scene/objects/surface/cloud-volume.ts';
import { currentGraphics } from '#lib/scene/graphics.ts';
import { cloudVolumePlan } from '#lib/scene/render-tier.ts';
import type { BodyAppearances } from '#lib/scene/objects/body/appearance.ts';
import { groundInView } from './ground-in-view';
import { terrainSettled } from './terrain-window';

/** DEM tier by altitude (in body radii from the center, like `altitudeRadii`),
 *  with wide hysteresis — a swap is a multi-MB fetch + full CPU decode. */
function desiredDemTier(altitudeRadii: number, current: string): string {
	const up = altitudeRadii < 1.05 ? 'high' : altitudeRadii < 4 ? 'medium' : 'low';
	if (tierRank(up) > tierRank(current)) return up;
	const down = altitudeRadii > 7 ? 'low' : altitudeRadii > 1.15 ? 'medium' : 'high';
	if (tierRank(down) < tierRank(current)) return down;
	return current;
}

/** Part of the shorter side of the view that a body's disc fills, from which on
 *  its surface is the subject of the view. */
const SUBJECT_PART = 0.3;

const _forward = new Vector3();
const _toBody = new Vector3();

/** Whether a part of the body's sphere is in the circle around the view. */
function inFrame(bo: BodyObjects, camera: PerspectiveCamera): boolean {
	const tanY = Math.tan((camera.fov * Math.PI) / 360);
	const corner = Math.atan(tanY * Math.hypot(1, camera.aspect));
	const off = camera
		.getWorldDirection(_forward)
		.angleTo(_toBody.copy(bo.root.position).sub(camera.position));
	return off < corner + Math.asin(Math.min(1, bo.radiusScene / bo.cachedDist));
}

/** Whether a picture, a model, a tile or a terrain grid of the body is still
 *  on its way. */
export function bodyLoading(bo: BodyObjects): boolean {
	if (bo.textureLoading || bo.displacementLoading) return true;
	if (bo.clouds?.textureLoading || bo.clouds?.modelLoading) return true;
	if (bo.appearance?.loading || bo.modelLoadPromise) return true;
	const surface = bo.tileOverlay;
	if (surface && bo.surfaceTiles && !chainSettled(surface.chain, bo.surfaceTiles)) return true;
	const emissive = bo.emissiveTiles;
	if (emissive && bo.emissive?.tiles && !chainSettled(emissive.chain, bo.emissive.tiles)) {
		return true;
	}
	const clouds = bo.clouds;
	if (clouds?.tileChain && clouds.tiles && !chainSettled(clouds.tileChain, clouds.tiles))
		return true;
	const relief = bo.reliefTiles;
	if (relief && !chainSettled(relief.chain, relief.tiles)) return true;
	return !terrainSettled(bo);
}

/** Per-frame texture LOD: upgrade tier by screen-space radius. One-way — prior tier disposed. */
export function updateTextureLOD(
	bodyObjects: Map<string, BodyObjects>,
	camera: PerspectiveCamera,
	renderer: WebGLRenderer,
	ctx: ContextManager,
	textureLoader: TextureLoader,
	focusedId: string | undefined,
	jd: number,
	appearances: BodyAppearances,
	invalidate: () => void
): void {
	// Before the tier work rather than after it: a host's picture is not one of
	// the map's tiers, and the pass below must see that it is already there.
	appearances.apply(bodyObjects, textureLoader);
	const fovRad = (camera.fov * Math.PI) / 180;
	const { clientHeight: screenH, clientWidth: screenW } = renderer.domElement;
	const projScale = screenH / (2 * Math.tan(fovRad / 2));
	const activeSystem = ctx.visibility.activeSystemId;
	const settings = sceneSettings();
	const showClouds = settings.showClouds;
	const volume = cloudVolumePlan();
	const tierCap = tierRank(currentGraphics().textures);

	// The largest body in view that draws a layer with a scale.
	let scaled: PickedSurface | null = null;
	let scaledR = (SUBJECT_PART * Math.min(screenW, screenH)) / 2;

	// The bodies whose weather model this pass asks for; the others' is freed.
	const modelled = new Set<BodyObjects>();

	// Sync cloud-mesh visibility unconditionally — the LOD gate below skips
	// bodies outside the active system, but visibility needs to track every
	// body that has a cloud node so the user toggle covers them all.
	for (const bo of bodyObjects.values()) {
		if (bo.clouds) bo.clouds.mesh.visible = showClouds;
	}

	for (const bo of bodyObjects.values()) {
		if (!bo.mesh || !bo.radiusScene || !bo.group.visible) continue;
		// A relief layer has height tiles, and no picture.
		if (!bo.availableTiers?.length && !bo.surfaceMap?.from) continue;
		if (bo.cachedDist <= 0) continue;
		const id = bo.body.data.id;
		if (activeSystem) {
			if (id !== activeSystem && !ctx.visibility.isInActiveSystem(bo.body.data.parentId)) continue;
		} else if (id !== focusedId) {
			continue;
		}

		const screenR = (bo.radiusScene / bo.cachedDist) * projScale;
		const altitudeRadii = bo.cachedDist / bo.radiusScene;
		if (bo.surfaceMap?.scale && screenR > scaledR && bo.surfaceMap.chosen && inFrame(bo, camera)) {
			scaled = bo.surfaceMap;
			scaledR = screenR;
		}
		let desired: 'low' | 'medium' | 'high';
		if (screenR < 256 && altitudeRadii > 10) desired = 'low';
		else if (screenR < 1024 && altitudeRadii > 2) desired = 'medium';
		else desired = 'high';

		const currentRank = tierRank(bo.textureTier);
		// Where tiles carry the detail, the low tier is all that shows under
		// them, and the rest are fallbacks for a tile host that fails.
		const served = tilesServe(bo);
		const bodyCap = served ? tierRank('low') : tierCap;
		const desiredRank = Math.min(tierRank(desired), bodyCap);
		const desiredFrame = textureFrameForJd(jd, bo.availableFrames);
		const frameChanged = desiredFrame !== bo.textureFrame;
		// A tier goes down only where the option came down under it.
		const overCap = currentRank > tierCap;
		const wantsTier = desiredRank > currentRank || overCap;

		// Cloud nudge sits outside this gate so a direct high-zoom load doesn't
		// strand clouds at low while the surface fetch is in flight.
		// Debug: with surface texture off, don't let LOD re-load what unload cleared.
		if (settings.showSurfaceTexture && !bo.textureLoading && (wantsTier || frameChanged)) {
			const target = wantsTier
				? nextTier(bo.textureTier, desiredRank, bo.availableTiers ?? [])
				: bo.textureTier;
			if (target) loadBodyTextureTier(bo, target, desiredFrame, textureLoader);
		}

		const devicePx = projScale * renderer.getPixelRatio();
		const inView = groundInView(bo, camera);
		updateTileOverlay(
			bo,
			inView,
			camera,
			renderer,
			devicePx,
			// With no tier in, the picture under the tiles is still that of the map before.
			settings.showSurfaceTexture && !bo.appearance?.surfaceOwned && !!bo.textureTier,
			jd,
			invalidate
		);
		updateReliefTiles(bo, inView, renderer, devicePx, invalidate);

		const dispTiers = bo.displacementMeta?.tiers;
		if (bo.displacementMap && !bo.displacementLoading && pyramidHeightsServe(bo, renderer)) {
			// As wide as the low tier at every distance: closer in, the tiles
			// themselves take over the relief.
			if (bo.displacementTier !== PYRAMID_TIER) void swapDisplacementTier(bo, PYRAMID_TIER);
		} else if (bo.displacementMap && dispTiers?.length && !bo.displacementLoading) {
			// Tier rank capped by maxTextureSize: DataTextures aren't resized by three,
			// so a 16k upload on an 8k-limit GPU would error out. Where tiles carry
			// the relief up close, the largest tier is 134 MB of heights for nothing.
			const maxTex = renderer.capabilities.maxTextureSize;
			const capRank = maxTex >= 16383 && !reliefTilesServe(bo) ? 2 : maxTex >= 8192 ? 1 : 0;
			const current = bo.displacementTier ?? 'low';
			const target = highestAvailableTier(
				Math.min(tierRank(desiredDemTier(altitudeRadii, current)), capRank, tierCap),
				dispTiers
			);
			if (target && target !== current) void swapDisplacementTier(bo, target);
		}

		// The surface's tier, as far as the cloud bundle goes; its frame follows
		// sim time. Under cloud tiles the low tier is enough. Without them, under
		// a surface drawn from tiles, clouds take the tier the screen asks for,
		// up to the medium one. Like the surface they go down one only for the
		// option.
		if (bo.clouds && bo.textureTier) {
			const node = bo.clouds;
			const cloudFrame = cloudFrameForJd(jd, node.availableFrames, node.availableCoverage);
			// The set of the snapshot due, which the tier is taken from.
			const due = cloudFrame && node.meta ? cloudLayer(node.meta, cloudFrame) : undefined;
			const tiled = cloudTilesServe(node, cloudFrame, due?.tiles, performance.now(), invalidate);
			let cloudRank = tierRank(bo.textureTier);
			if (tiled) cloudRank = tierRank('low');
			else if (served) cloudRank = Math.min(tierRank(desired), tierRank('medium'));
			const cloudTarget = highestAvailableTier(
				Math.min(Math.max(cloudRank, tierRank(node.textureTier)), tierCap),
				due?.tiers ?? []
			);
			// The volume reads the heights of the cloud tops.
			const heights = !!volume && volumeWantsHeights(bo, projScale, !!bo.clouds.tops);
			if (cloudTarget && cloudFrame) {
				loadCloudTexture(bo.clouds, cloudTarget, cloudFrame, heights && renderer);
			}
			// Only the volume reads the model: without it, the model is freed.
			void loadCloudModel(bo.clouds, heights && renderer, volume?.model ?? 0);
			modelled.add(bo);
			updateCloudTiles(bo, inView, renderer, devicePx, tiled, heights, invalidate);
		}
	}

	if (ctx.scaledMap !== scaled) ctx.scaledMap = scaled;

	for (const bo of bodyObjects.values()) {
		if (bo.clouds && !modelled.has(bo)) void loadCloudModel(bo.clouds, false, 0);
	}
}
