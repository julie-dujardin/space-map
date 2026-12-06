/** The two colour modes of the nebulae's light. Narrowband is the default, so it leads. */

import PaletteIcon from '@lucide/svelte/icons/palette';
import EyeIcon from '@lucide/svelte/icons/eye';
import * as m from '#lib/paraglide/messages.js';
import type { NebulaColour } from '#lib/scene/nebulae/colour.ts';
import type { PillOption } from '../map-pill/pill-option';

export function nebulaColourOptions(): PillOption<NebulaColour>[] {
	return [
		{
			value: 'narrowband',
			label: m.nebula_colour_narrowband(),
			description: m.nebula_colour_narrowband_desc(),
			Icon: PaletteIcon
		},
		{
			value: 'true',
			label: m.nebula_colour_true(),
			description: m.nebula_colour_true_desc(),
			Icon: EyeIcon
		}
	];
}
