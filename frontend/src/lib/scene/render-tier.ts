import { isCoarsePointer, isLowEndDevice } from '#lib/device.ts';
import type { StarfieldBudget } from '#lib/scene/starfield/starfield.ts';
import type { DustPlan } from '#lib/scene/dust/star-dust.ts';
import type { GlowPlan } from '#lib/scene/glow/glow-sky.ts';
import type { LiteSkyPlan } from '#lib/scene/galaxy-lite/lite-sky.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';

/**
 * GPU class for the fill-bound render knobs. The boot atmosphere calibration
 * is the one measured GPU signal the app has: the shell tier it settles on
 * says how much fill this device affords. Device hints stand in until it runs.
 */
export type RenderTier = 'low' | 'medium' | 'high';

export interface RenderTierPreset {
	/** Device pixel ratio cap for the 3D canvas. Labels are DOM and stay sharp. */
	maxPixelRatio: number;
	/** Shadow map edge for the focused model's contact and self shadows. */
	shadowMapSize: number;
	softShadows: boolean;
	/** Bloom render-target size relative to the canvas. */
	bloomScale: number;
	/** Samples for each pixel of the scene's render target, to smooth the
	 *  edges. None: an edge has steps of one pixel. Four cost 2 to 3 ms a frame
	 *  on a GPU of the low tier. */
	sceneSamples: number;
	/** Cloud points drawn at once over every visible group. */
	pointBudget: number;
	/** Highest surface texture tier to decode; the 16k tier is 512 MB of RGBA. */
	maxTextureTier: 'low' | 'medium' | 'high';
	/** Surface tile windows drawn for one body, 64 MB of RGBA each. One more
	 *  is held to load a window on before it replaces another. */
	tileWindows: number;
	/** Height tile windows drawn for one body, and one more held: 32 MB each,
	 *  64 MB near a patch. */
	reliefWindows: number;
	/** Night-light or glow tile windows drawn for one body, and one more held:
	 *  64 MB each, beside the surface's own. Past them the ground takes the
	 *  emissive map's low tier. */
	emissiveWindows: number;
	/** Samples of the ray that finds the ground's own shadow in the height
	 *  tiles, for each pixel of lit ground. None: the whole-globe map casts
	 *  the shadows there too. */
	reliefShadowSteps: number;
	/** Cells from one band of the terrain grid to the next. At ground level the
	 *  grid has about (125 + 14 × this)² vertices. */
	terrainBandCells: number;
	/** Largest skybox face edge, in pixels. */
	maxSkyboxFace: number;
	/** Stars drawn at once. Seen from the solar system, about 1.1 M must be in
	 *  for the sky to be whole, whatever the tier. */
	starPoints: number;
	/** Bytes of star nodes kept loaded, drawn or not. */
	starBytes: number;
	/** Star node fetches at once. */
	starFetches: number;
	/** How stars read the dust. `high` nest: 26 MB on the wire, 64 MiB on the
	 *  GPU. `low`: 3.6 MB, 8 MiB. */
	dust: DustPlan;
	/** How the light of the stars not drawn reaches the sky. It needs the GPU
	 *  nest, so a tier with none goes without. */
	glow: GlowPlan | null;
	/** The light Milky Way: the size of its maps, the steps of its march and
	 *  its target's divisor. */
	lite: LiteSkyPlan;
	/** Draw the stars' secondary images about a black hole: a second draw of
	 *  the star nodes within a few Einstein angles of it. */
	blackHoleSecondImages: boolean;
	/** Images of a black hole's disk that draw: the direct one, and with 2 the
	 *  first of the light that went around the hole. */
	blackHoleDiskOrders: 1 | 2;
}

const MB = 1024 * 1024;

export const RENDER_TIER_PRESETS: Record<RenderTier, RenderTierPreset> = {
	low: {
		maxPixelRatio: 1.25,
		shadowMapSize: 1024,
		softShadows: false,
		bloomScale: 0.5,
		sceneSamples: 0,
		pointBudget: 400_000,
		maxTextureTier: 'medium',
		tileWindows: 3,
		reliefWindows: 2,
		emissiveWindows: 2,
		reliefShadowSteps: 12,
		terrainBandCells: 16,
		maxSkyboxFace: 2048,
		starPoints: 1_200_000,
		starBytes: 80 * MB,
		starFetches: 3,
		dust: { mode: 'node', nest: 'low', passes: 1 },
		glow: null,
		lite: { size: 1024, disc: 24, bulge: 12, volume: 24, divisor: 4 },
		blackHoleSecondImages: false,
		blackHoleDiskOrders: 1
	},
	medium: {
		maxPixelRatio: 1.5,
		shadowMapSize: 2048,
		softShadows: true,
		bloomScale: 0.75,
		sceneSamples: 4,
		pointBudget: 900_000,
		maxTextureTier: 'medium',
		tileWindows: 4,
		reliefWindows: 3,
		emissiveWindows: 2,
		reliefShadowSteps: 16,
		terrainBandCells: 24,
		maxSkyboxFace: 2048,
		starPoints: 1_600_000,
		starBytes: 160 * MB,
		starFetches: 4,
		dust: { mode: 'map', nest: 'low', passes: 4 },
		glow: { tier: 'low', divisor: 4, steps: 32, passes: 4, sunSize: 256, shapes: 16_000 },
		lite: { size: 1024, disc: 40, bulge: 20, volume: 32, divisor: 3 },
		blackHoleSecondImages: true,
		blackHoleDiskOrders: 2
	},
	high: {
		maxPixelRatio: 2,
		shadowMapSize: 4096,
		softShadows: true,
		bloomScale: 1,
		sceneSamples: 4,
		pointBudget: Infinity,
		maxTextureTier: 'high',
		tileWindows: 6,
		reliefWindows: 4,
		emissiveWindows: 3,
		reliefShadowSteps: 32,
		terrainBandCells: 32,
		maxSkyboxFace: Infinity,
		starPoints: 2_500_000,
		starBytes: 400 * MB,
		starFetches: 6,
		dust: { mode: 'map', nest: 'high', passes: 8 },
		glow: { tier: 'high', divisor: 2, steps: 192, passes: 8, sunSize: 512, shapes: 64_000 },
		lite: { size: 2048, disc: 64, bulge: 32, volume: 48, divisor: 2 },
		blackHoleSecondImages: true,
		blackHoleDiskOrders: 2
	}
};

/** Surface texture tier cap: the fill tier and the memory hint both apply. */
export function maxTextureTier(): 'low' | 'medium' | 'high' {
	if (isLowEndDevice()) return 'low';
	return currentRenderTier().maxTextureTier;
}

/** Surface tile windows a body may hold; none where memory is short. */
export function maxTileWindows(): number {
	if (isLowEndDevice()) return 0;
	return currentRenderTier().tileWindows;
}

/** Height tile windows a body may hold; none where memory is short. */
export function maxReliefWindows(): number {
	if (isLowEndDevice()) return 0;
	return currentRenderTier().reliefWindows;
}

/** Emissive tile windows a body may hold; none where memory is short. */
export function maxEmissiveWindows(): number {
	if (isLowEndDevice()) return 0;
	return currentRenderTier().emissiveWindows;
}

/** Samples of a shadow ray through the height tiles; see the preset. */
export function reliefShadowSteps(): number {
	return currentRenderTier().reliefShadowSteps;
}

export function resolveRenderTier(): RenderTier {
	const measured = sceneSettings().atmosphereCalibration?.tier;
	if (measured === 'low' || measured === 'medium') return measured;
	if (measured === 'high' || measured === 'ultra') return 'high';
	if (isCoarsePointer()) return isLowEndDevice() ? 'low' : 'medium';
	return isLowEndDevice() ? 'medium' : 'high';
}

export function currentRenderTier(): RenderTierPreset {
	return RENDER_TIER_PRESETS[resolveRenderTier()];
}

/** `window.devicePixelRatio` clamped to the tier's cap. The calibration bench
 *  keeps the fixed device cap instead, so its measurement never depends on
 *  its own result. */
export function renderPixelRatio(): number {
	if (typeof window === 'undefined') return 1;
	return Math.min(window.devicePixelRatio, currentRenderTier().maxPixelRatio);
}

/** What the starfield may hold: the fill tier, and a smaller cache where
 *  memory is short. */
export function starBudget(): StarfieldBudget {
	const tier = currentRenderTier();
	const bytes = isLowEndDevice() ? Math.min(tier.starBytes, 64 * MB) : tier.starBytes;
	return {
		points: tier.starPoints,
		bytes,
		fetches: tier.starFetches,
		preload: !isLowEndDevice()
	};
}

/** How stars read the dust: the fill tier, and no sky map where memory is short. */
export function dustPlan(): DustPlan {
	return isLowEndDevice() ? RENDER_TIER_PRESETS.low.dust : currentRenderTier().dust;
}

/** The light Milky Way's plan: the low tier's where memory is short. */
export function litePlan(): LiteSkyPlan {
	return isLowEndDevice() ? RENDER_TIER_PRESETS.low.lite : currentRenderTier().lite;
}

/** The glow's plan, as the dust's: no glow where memory is short. */
export function glowPlan(): GlowPlan | null {
	return isLowEndDevice() ? RENDER_TIER_PRESETS.low.glow : currentRenderTier().glow;
}
