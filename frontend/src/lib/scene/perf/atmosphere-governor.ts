import { currentAtmosphereConfig, currentPreset } from '#lib/scene/graphics.ts';
import {
	atmosphereConfigKey,
	type ResolvedAtmosphereTier
} from '#lib/scene/objects/surface/atmosphere-quality.ts';
import { frameThreshold } from '#lib/scene/perf/frame-limit.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';

/** Step-down ladder, worst → best. */
const TIER_ORDER: ResolvedAtmosphereTier[] = ['low', 'medium', 'high', 'ultra'];

// FPS is an EMA (~0.5s) so one dropped frame can't trip
// it; the low-FPS clock only runs while a shell is prominent, so unrelated
// jank isn't blamed on the atmosphere.
const LOW_FPS = 30;
const OK_FPS = 45;
const SUSTAIN_MS = 3000;
const GRACE_MS = 2500;
const HITCH_MS = 250;

let fpsEma = 60;
let lowMs = 0;
let graceMs = GRACE_MS;
let lastConfigKey = '';

/**
 * Feed one frame to the perf governor. In auto mode, ≥{@link SUSTAIN_MS} of
 * sustained sub-{@link LOW_FPS} frames with a shell prominent steps the tier
 * down one and persists it. Down only — recovering is a manual tier pick.
 * Any config change re-arms a grace period so compile hitches don't count.
 */
export function recordAtmospherePerf(dtMs: number, shellProminent: boolean): void {
	const s = sceneSettings();
	const auto =
		(s.graphicsQuality ?? 'auto') === 'auto' && (s.atmosphereQuality ?? 'auto') === 'auto';
	if (!auto || dtMs <= 0 || dtMs > HITCH_MS) return;
	// Under a frame limit the rate says nothing past the limit itself.
	const lowFps = 1000 / frameThreshold(1000 / LOW_FPS, 1.3);
	const okFps = 1000 / frameThreshold(1000 / OK_FPS, 1.1);
	const key = atmosphereConfigKey(currentAtmosphereConfig());
	if (key !== lastConfigKey) {
		lastConfigKey = key;
		graceMs = GRACE_MS;
		lowMs = 0;
		fpsEma = 60;
	}
	fpsEma += (1000 / dtMs - fpsEma) * Math.min(1, dtMs / 500);
	if (graceMs > 0) {
		graceMs -= dtMs;
		return;
	}
	if (!shellProminent || fpsEma > okFps) {
		lowMs = Math.max(0, lowMs - dtMs);
		return;
	}
	if (fpsEma >= lowFps) return; // between the thresholds: hold, don't decide
	lowMs += dtMs;
	if (lowMs < SUSTAIN_MS) return;
	lowMs = 0;
	const tier = s.atmosphereAutoTier ?? currentPreset();
	const below = TIER_ORDER[TIER_ORDER.indexOf(tier) - 1];
	if (below) s.setAtmosphereAutoTier(below);
}
