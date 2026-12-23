import * as m from '#lib/paraglide/messages.js';
import type { GraphicsPreset } from '#lib/scene/graphics.ts';

export const PRESET_LABELS: Record<GraphicsPreset, () => string> = {
	low: () => m.settings_quality_low(),
	medium: () => m.settings_quality_medium(),
	high: () => m.settings_quality_high(),
	ultra: () => m.settings_quality_ultra()
};
