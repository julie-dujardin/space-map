import { isLowEndDevice } from '#lib/device.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import {
	ATMOSPHERE_QUALITY_PRESETS,
	heuristicAtmosphereTier,
	type AtmosphereQualityConfig,
	type ResolvedAtmosphereTier
} from '#lib/scene/objects/surface/atmosphere-quality.ts';

/** The presets, worst to best. The boot benchmark picks one of them. */
export type GraphicsPreset = ResolvedAtmosphereTier;
export type GraphicsQuality = 'auto' | GraphicsPreset | 'custom';
export type GraphicsLevel = 'low' | 'medium' | 'high';

/**
 * Every graphics option the reader can set. `render-tier.ts` turns the options
 * into the numbers that the renderer reads.
 */
export interface GraphicsOptions {
	/** Device pixel ratio cap for the 3D canvas. Labels are DOM and stay sharp. */
	pixelRatio: number;
	/** Samples for each pixel of the scene's render target, to smooth the
	 *  edges. Four cost 2 to 3 ms a frame on a GPU of the low tier. */
	msaaSamples: 0 | 2 | 4 | 8;
	/** Bloom render-target size relative to the canvas. */
	bloomScale: number;
	/** Texture anisotropy on globes and rings; 1 is none. */
	anisotropy: 1 | 2 | 4 | 8 | 16;
	/** View-ray march samples through an atmosphere. */
	atmosphereSteps: number;
	/** Sun-ray samples for each view sample. */
	atmosphereLightSteps: number;
	/** Sunset light on the ground, the disc's chroma and the corona. */
	sunsetTints: boolean;
	/** Haze in layers, as on Venus and Titan. */
	layeredHaze: boolean;
	/** Eclipse and ring shadows through the air. */
	airShadows: boolean;
	/** March of the volumetric clouds near the ground; `off` is the flat layer
	 *  alone, which also draws where the served clouds have no heights. */
	cloudVolume: 'off' | 'medium' | 'high';
	/** Highest surface texture tier to decode; the 16k tier is 512 MB of RGBA. */
	textures: GraphicsLevel;
	/** Surface tile windows drawn for one body, 64 MB of RGBA each. The relief
	 *  and the night lights take a share of this count beside it. None: the
	 *  whole-globe maps alone. */
	surfaceWindows: number;
	/** Cells from one band of the terrain grid to the next. At ground level the
	 *  grid has about (125 + 14 × this)² vertices. */
	terrainCells: number;
	/** Samples of the ray that finds the ground's own shadow in the height
	 *  tiles. None: the whole-globe map casts the shadows there too. */
	terrainShadowSteps: number;
	/** Detail of the buildings and trees that stand on the ground. */
	structures: 'off' | GraphicsLevel;
	/** Shadow map edge for the focused model's contact and self shadows. */
	modelShadowSize: 1024 | 2048 | 4096;
	/** `low` is the light Milky Way, from 2D maps; the rest march a volume. */
	milkyWay: GraphicsLevel | 'ultra';
	/** How stars read the dust. `low`: node by node, with no map. `high`: 26 MB
	 *  on the wire and 64 MiB on the GPU, against 3.6 MB and 8 MiB. */
	dust: GraphicsLevel;
	/** Stars drawn at once. Seen from the solar system, about 1.1 M must be in
	 *  for the sky to be whole. */
	stars: number;
	/** Cloud points drawn at once over every visible group. At
	 *  {@link ALL_POINTS} there is no limit. */
	points: number;
	/** Largest skybox face edge, in pixels. */
	skyboxFace: 2048 | 4096;
	/** The images of light that went around a black hole: of the stars, and of
	 *  its disk. */
	blackHoleImages: boolean;
}

/** The value of {@link GraphicsOptions.points} that lifts the limit. */
export const ALL_POINTS = 2_000_000;

function shellOptions(tier: ResolvedAtmosphereTier) {
	const shell = ATMOSPHERE_QUALITY_PRESETS[tier];
	return {
		atmosphereSteps: shell.primarySteps,
		atmosphereLightSteps: shell.lightSteps,
		sunsetTints: shell.sunTint,
		layeredHaze: shell.layeredDensity,
		airShadows: shell.eclipseShadows && shell.ringShadows
	};
}

export const GRAPHICS_PRESETS: Record<GraphicsPreset, GraphicsOptions> = {
	low: {
		...shellOptions('low'),
		cloudVolume: 'off',
		pixelRatio: 1.25,
		msaaSamples: 0,
		bloomScale: 0.5,
		anisotropy: 16,
		textures: 'medium',
		surfaceWindows: 3,
		terrainCells: 16,
		terrainShadowSteps: 12,
		structures: 'low',
		modelShadowSize: 1024,
		milkyWay: 'low',
		dust: 'low',
		stars: 1_200_000,
		points: 400_000,
		skyboxFace: 2048,
		blackHoleImages: false
	},
	medium: {
		...shellOptions('medium'),
		cloudVolume: 'off',
		pixelRatio: 1.5,
		msaaSamples: 4,
		bloomScale: 0.75,
		anisotropy: 16,
		textures: 'medium',
		surfaceWindows: 4,
		terrainCells: 24,
		terrainShadowSteps: 16,
		structures: 'medium',
		modelShadowSize: 2048,
		milkyWay: 'medium',
		dust: 'medium',
		stars: 1_600_000,
		points: 900_000,
		skyboxFace: 2048,
		blackHoleImages: true
	},
	high: {
		...shellOptions('high'),
		cloudVolume: 'medium',
		pixelRatio: 1.75,
		msaaSamples: 4,
		bloomScale: 1,
		anisotropy: 16,
		textures: 'high',
		surfaceWindows: 5,
		terrainCells: 28,
		terrainShadowSteps: 24,
		structures: 'high',
		modelShadowSize: 2048,
		milkyWay: 'high',
		dust: 'high',
		stars: 2_000_000,
		points: 1_500_000,
		skyboxFace: 4096,
		blackHoleImages: true
	},
	ultra: {
		...shellOptions('ultra'),
		cloudVolume: 'high',
		pixelRatio: 2,
		msaaSamples: 4,
		bloomScale: 1,
		anisotropy: 16,
		textures: 'high',
		surfaceWindows: 6,
		terrainCells: 32,
		terrainShadowSteps: 32,
		structures: 'high',
		modelShadowSize: 4096,
		milkyWay: 'ultra',
		dust: 'high',
		stars: 2_500_000,
		points: ALL_POINTS,
		skyboxFace: 4096,
		blackHoleImages: true
	}
};

/** What a preset gives up where memory is short. */
const LOW_MEMORY: Partial<GraphicsOptions> = {
	textures: 'low',
	surfaceWindows: 0,
	structures: 'low',
	milkyWay: 'low',
	dust: 'low',
	stars: 1_200_000,
	skyboxFace: 2048,
	cloudVolume: 'off'
};

/** The preset in effect; under `custom`, the one that `auto` would take. */
export function currentPreset(): GraphicsPreset {
	const s = sceneSettings();
	const quality = s.graphicsQuality ?? 'auto';
	if (quality !== 'auto' && quality !== 'custom') return quality;
	if (s.atmosphereCalibration) return s.atmosphereCalibration.tier;
	const guess = heuristicAtmosphereTier();
	// The guess is of the GPU's speed; the preset also takes memory.
	return guess === 'high' && isLowEndDevice() ? 'medium' : guess;
}

/** The tier of the shells under a preset. Under `auto` a host's own choice
 *  comes first, then the one that the governor stepped down to. */
function shellTier(preset: GraphicsPreset): GraphicsPreset {
	const s = sceneSettings();
	if ((s.graphicsQuality ?? 'auto') !== 'auto') return preset;
	const asked = s.atmosphereQuality ?? 'auto';
	return asked !== 'auto' ? asked : (s.atmosphereAutoTier ?? preset);
}

/** The volume Milky Way marches the dust's map, so it needs one. */
function fitted(options: GraphicsOptions): GraphicsOptions {
	if (options.milkyWay === 'low' || options.dust !== 'low') return options;
	return { ...options, dust: 'medium' };
}

const presetOptions = new Map<string, GraphicsOptions>();
let custom: { from: Partial<GraphicsOptions>; options: GraphicsOptions } | null = null;
const OPTION_KEYS = Object.keys(GRAPHICS_PRESETS.medium) as (keyof GraphicsOptions)[];

/**
 * The options in effect. The same object comes back until they change: the
 * scene reads this many times a frame.
 */
export function currentGraphics(): GraphicsOptions {
	const s = sceneSettings();
	if (s.graphicsQuality === 'custom' && s.graphicsCustom) {
		const from = s.graphicsCustom;
		// By value: a host can edit its object in place.
		const held = custom?.from;
		if (!custom || OPTION_KEYS.some((key) => held?.[key] !== from[key])) {
			custom = { from: { ...from }, options: fitted({ ...GRAPHICS_PRESETS.medium, ...from }) };
		}
		return custom.options;
	}
	const preset = currentPreset();
	const shell = shellTier(preset);
	const low = isLowEndDevice();
	const key = `${preset}|${shell}|${low}`;
	let options = presetOptions.get(key);
	if (!options) {
		options = {
			...GRAPHICS_PRESETS[preset],
			...shellOptions(shell),
			...(low ? LOW_MEMORY : {})
		};
		presetOptions.set(key, options);
	}
	return options;
}

/** The shells' config: the options, under the session's debug overrides. */
export function currentAtmosphereConfig(): AtmosphereQualityConfig {
	const g = currentGraphics();
	return {
		primarySteps: g.atmosphereSteps,
		lightSteps: g.atmosphereLightSteps,
		eclipseShadows: g.airShadows,
		ringShadows: g.airShadows,
		insideView: true,
		sunTint: g.sunsetTints,
		layeredDensity: g.layeredHaze,
		groundAlbedo: true,
		seasonal: true,
		refraction: true,
		...sceneSettings().atmoQualityOverrides
	};
}
