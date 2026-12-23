import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	ALL_POINTS,
	currentAtmosphereConfig,
	currentGraphics,
	currentPreset,
	GRAPHICS_PRESETS
} from './graphics';
import { ATMOSPHERE_QUALITY_PRESETS } from './objects/surface/atmosphere-quality';
import { dustPlan, glowPlan, pointBudget, reliefWanted } from './render-tier';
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

	it('hold a preset back where memory is short, but not a custom set', () => {
		vi.stubGlobal('navigator', { deviceMemory: 2 });
		use({ graphicsQuality: 'ultra' });
		expect(currentGraphics()).toMatchObject({ textures: 'low', surfaceWindows: 0 });
		expect(reliefWanted()).toBe(false);
		use({ graphicsQuality: 'custom', graphicsCustom: GRAPHICS_PRESETS.ultra });
		expect(currentGraphics()).toEqual(GRAPHICS_PRESETS.ultra);
		expect(reliefWanted()).toBe(true);
	});
});
