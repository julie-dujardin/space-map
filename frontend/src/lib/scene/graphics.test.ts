import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	ALL_POINTS,
	currentAtmosphereConfig,
	currentGraphics,
	currentPreset,
	GRAPHICS_PRESETS
} from './graphics';
import { ATMOSPHERE_QUALITY_PRESETS } from './objects/surface/atmosphere-quality';
import { cloudVolumePlan, dustPlan, glowPlan, pointBudget, reliefWanted } from './render-tier';
import { defaultSceneSettings, setSceneSettings, type SceneSettings } from './settings.svelte';

const calibrated = (tier: 'low' | 'medium' | 'high' | 'ultra') => ({ key: '', tier, worstMs: {} });

function use(patch: Partial<SceneSettings>): void {
	setSceneSettings({ ...defaultSceneSettings(), ...patch });
}

afterEach(() => vi.unstubAllGlobals());

describe('the graphics options', () => {
	it('come from the benchmark under auto', () => {
		use({ atmosphereCalibration: calibrated('medium') });
		expect(currentGraphics()).toEqual(GRAPHICS_PRESETS.medium);
		expect(currentGraphics()).toBe(currentGraphics());
	});

	it('come from a preset picked over the benchmark', () => {
		use({ graphicsQuality: 'low', atmosphereCalibration: calibrated('ultra') });
		expect(currentGraphics()).toEqual(GRAPHICS_PRESETS.low);
	});

	it('lower the atmosphere alone when the governor steps down', () => {
		use({ atmosphereCalibration: calibrated('ultra'), atmosphereAutoTier: 'low' });
		expect(currentPreset()).toBe('ultra');
		expect(currentGraphics().stars).toBe(GRAPHICS_PRESETS.ultra.stars);
		expect(currentAtmosphereConfig()).toEqual(ATMOSPHERE_QUALITY_PRESETS.low);
	});

	it("keep a host's own atmosphere tier", () => {
		use({ atmosphereCalibration: calibrated('medium'), atmosphereQuality: 'ultra' });
		expect(currentAtmosphereConfig()).toEqual(ATMOSPHERE_QUALITY_PRESETS.ultra);
		expect(currentGraphics().stars).toBe(GRAPHICS_PRESETS.medium.stars);
	});

	it('give the volume Milky Way the dust map it marches', () => {
		use({ graphicsQuality: 'custom', graphicsCustom: { milkyWay: 'high', dust: 'low' } });
		expect(glowPlan()).not.toBeNull();
		expect(dustPlan().mode).toBe('map');
	});

	it('lift the point limit at the end of its range', () => {
		use({ graphicsQuality: 'custom', graphicsCustom: { points: ALL_POINTS } });
		expect(pointBudget()).toBe(Infinity);
	});

	it('follow a custom set edited in place', () => {
		const graphicsCustom = { stars: 1_000_000 };
		use({ graphicsQuality: 'custom', graphicsCustom });
		expect(currentGraphics().stars).toBe(1_000_000);
		graphicsCustom.stars = 3_000_000;
		expect(currentGraphics().stars).toBe(3_000_000);
		expect(currentGraphics()).toBe(currentGraphics());
	});

	it('take the medium preset on a desktop short on memory with no benchmark', () => {
		vi.stubGlobal('navigator', { deviceMemory: 4 });
		use({});
		expect(currentPreset()).toBe('medium');
	});

	it('turn the volumetric clouds on from the high preset up', () => {
		for (const graphicsQuality of ['low', 'medium'] as const) {
			use({ graphicsQuality });
			expect(cloudVolumePlan()).toBeNull();
		}
		use({ graphicsQuality: 'high' });
		expect(cloudVolumePlan()).toMatchObject({ divisor: 4, steps: 48 });
		use({ graphicsQuality: 'ultra' });
		expect(cloudVolumePlan()).toMatchObject({ divisor: 2, steps: 64 });
		use({ graphicsQuality: 'custom', graphicsCustom: { cloudVolume: 'medium' } });
		expect(cloudVolumePlan()).toMatchObject({ divisor: 4, steps: 48 });
	});

	it("take the clouds' reach from the atmosphere", () => {
		const reach = (['low', 'medium', 'high', 'ultra'] as const).map((tier) => {
			const { atmosphereSteps } = GRAPHICS_PRESETS[tier];
			use({
				graphicsQuality: 'custom',
				graphicsCustom: { cloudVolume: 'high', atmosphereSteps }
			});
			return cloudVolumePlan()?.reach;
		});
		expect(reach).toEqual([1, 1, 1.12, 1.25]);
	});

	it('hold a preset back where memory is short, but not a custom set', () => {
		vi.stubGlobal('navigator', { deviceMemory: 2 });
		use({ graphicsQuality: 'ultra' });
		expect(currentGraphics()).toMatchObject({
			textures: 'low',
			surfaceWindows: 0,
			skyboxFace: 2048,
			cloudVolume: 'off'
		});
		expect(reliefWanted()).toBe(false);
		use({
			graphicsQuality: 'custom',
			graphicsCustom: { ...GRAPHICS_PRESETS.ultra, cloudVolume: 'high' }
		});
		expect(currentGraphics()).toEqual({ ...GRAPHICS_PRESETS.ultra, cloudVolume: 'high' });
		expect(reliefWanted()).toBe(true);
	});
});
