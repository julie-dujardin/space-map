import { sceneSettings } from '#lib/scene/settings.svelte.ts';

/** `ms`, or `slack` times the frame of the reader's frame limit where that is
 *  longer: a frame as long as the limit makes it is no sign of a slow device. */
export function frameThreshold(ms: number, slack: number): number {
	const { frameLimit } = sceneSettings();
	return frameLimit ? Math.max(ms, (slack * 1000) / frameLimit) : ms;
}
