import { isLowEndDevice } from '#lib/device.ts';
import type { StarfieldBudget } from '#lib/scene/starfield/starfield.ts';
import type { DustPlan } from '#lib/scene/dust/star-dust.ts';
import type { GlowPlan } from '#lib/scene/glow/glow-sky.ts';
import type { LiteSkyPlan } from '#lib/scene/galaxy-lite/lite-sky.ts';
import type { CloudVolumePlan } from '#lib/scene/objects/surface/cloud-volume.ts';
import { ALL_POINTS, currentGraphics, type GraphicsOptions } from '#lib/scene/graphics.ts';

/** What the renderer reads of the graphics options, each knob in its own unit. */

const MB = 1024 * 1024;

export interface MilkyWayPlan {
	/** How the light of the stars not drawn reaches the sky; none on `low`. */
	glow: GlowPlan | null;
	/** The light Milky Way: the size of its maps, the steps of its march and
	 *  its target's divisor. It draws alone on `low`, else past the join. */
	lite: LiteSkyPlan;
}

export const MILKY_WAY_PLANS: Record<GraphicsOptions['milkyWay'], MilkyWayPlan> = {
	low: {
		glow: null,
		lite: { size: 1024, disc: 24, bulge: 12, volume: 24, divisor: 4 }
	},
	medium: {
		glow: { tier: 'low', divisor: 4, steps: 32, passes: 4, sunSize: 256, shapes: 16_000 },
		lite: { size: 1024, disc: 40, bulge: 20, volume: 32, divisor: 3 }
	},
	high: {
		glow: { tier: 'high', divisor: 3, steps: 96, passes: 6, sunSize: 512, shapes: 32_000 },
		lite: { size: 2048, disc: 48, bulge: 24, volume: 40, divisor: 3 }
	},
	ultra: {
		glow: { tier: 'high', divisor: 2, steps: 192, passes: 8, sunSize: 512, shapes: 64_000 },
		lite: { size: 2048, disc: 64, bulge: 32, volume: 48, divisor: 2 }
	}
};

export const DUST_PLANS: Record<GraphicsOptions['dust'], DustPlan> = {
	low: { mode: 'node', nest: 'low', passes: 1 },
	medium: { mode: 'map', nest: 'low', passes: 4 },
	high: { mode: 'map', nest: 'high', passes: 8 }
};

/** Whether the ground takes its relief. The height maps are the heaviest asset
 *  of a body, so they go where memory is too short for the tiles. */
export function reliefWanted(): boolean {
	return !isLowEndDevice() || currentGraphics().surfaceWindows > 0;
}

/** Height tile windows drawn for one body, and one more held: 32 MB each, 64 MB
 *  near a patch. */
export function maxReliefWindows(): number {
	return Math.round((currentGraphics().surfaceWindows * 2) / 3);
}

/** Night-light or glow tile windows drawn for one body, and one more held:
 *  64 MB each. Past them the ground takes the emissive map's low tier. */
export function maxEmissiveWindows(): number {
	return Math.round(currentGraphics().surfaceWindows / 2);
}

const STRUCTURE_TRIANGLES: Record<GraphicsOptions['structures'], number> = {
	off: 0,
	low: 120_000,
	medium: 300_000,
	high: 1_200_000
};

/** Triangles of the buildings and trees that stand on the ground. */
export function structureTriangles(): number {
	return STRUCTURE_TRIANGLES[currentGraphics().structures];
}

const STRUCTURE_SHADOW_SIZE: Record<GraphicsOptions['structures'], number> = {
	off: 0,
	low: 0,
	medium: 1024,
	high: 2048
};

/** Edge of each of the four maps of the buildings' shadows: 20 MB in all at
 *  1024, 80 MB at 2048. None: no shadows. */
export function structureShadowSize(): number {
	return STRUCTURE_SHADOW_SIZE[currentGraphics().structures];
}

/** `window.devicePixelRatio` clamped to the option's cap. The calibration bench
 *  keeps the fixed device cap instead, so its measurement never depends on
 *  its own result. */
export function renderPixelRatio(): number {
	if (typeof window === 'undefined') return 1;
	return Math.min(window.devicePixelRatio, currentGraphics().pixelRatio);
}

/** Cloud points drawn at once over every visible group. */
export function pointBudget(): number {
	const { points } = currentGraphics();
	return points >= ALL_POINTS ? Infinity : points;
}

/** The stars that a whole sky and some margin need. */
const BASE_STARS = 1_200_000;

export function starBudget(): StarfieldBudget {
	const { stars } = currentGraphics();
	const low = isLowEndDevice();
	const over = stars / BASE_STARS;
	// The more that draw, the more nodes out of view are worth keeping.
	const bytes = Math.min(Math.max(80 * over ** 2.2, 64), 600) * MB;
	return {
		points: stars,
		bytes: low && over <= 1 ? 64 * MB : bytes,
		fetches: Math.min(Math.max(Math.round(over * 3), 3), 6),
		preload: !low
	};
}

export function dustPlan(): DustPlan {
	return DUST_PLANS[currentGraphics().dust];
}

export function litePlan(): LiteSkyPlan {
	return MILKY_WAY_PLANS[currentGraphics().milkyWay].lite;
}

export function glowPlan(): GlowPlan | null {
	return MILKY_WAY_PLANS[currentGraphics().milkyWay].glow;
}

/** The volumetric clouds' marches, without the reach. */
const CLOUD_VOLUME_PLANS: Record<
	Exclude<GraphicsOptions['cloudVolume'], 'off'>,
	Omit<CloudVolumePlan, 'reach'>
> = {
	medium: { divisor: 4, steps: 48, lightSteps: 4, weather: 1024, model: 1024, passes: 16 },
	high: { divisor: 2, steps: 64, lightSteps: 6, weather: 2048, model: 2048, passes: 16 }
};

/** How much finer the clouds' march grows from altitude, by the steps of the
 *  air's own march, which the perf governor lowers. Over deep convection, 1.25
 *  holds the high plan's march to about 2 ms on an RTX 5080 at 1280 × 720;
 *  elsewhere 1.5 would. */
function cloudReach(atmosphereSteps: number): number {
	if (atmosphereSteps >= 32) return 1.25;
	return atmosphereSteps >= 16 ? 1.12 : 1;
}

/** The volumetric clouds' plan; none where they are off. */
export function cloudVolumePlan(): CloudVolumePlan | null {
	const { cloudVolume, atmosphereSteps } = currentGraphics();
	if (cloudVolume === 'off') return null;
	return { ...CLOUD_VOLUME_PLANS[cloudVolume], reach: cloudReach(atmosphereSteps) };
}
