/**
 * What the starfield asks of the Milky Way's glow. Two renderers answer it:
 * the volume march (`glow-sky.ts`) and the light one (`galaxy-lite/`), which
 * needs 2D textures only and so draws on phones.
 */

import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { GlowFrame } from './glow-sky';

export interface MilkyWayGlow {
	update(frame: GlowFrame): void;
	/** The gain by place for the dots, or null where no glow can draw. */
	dotsGain(at: Vec3): number | null;
	/** Model light holds a visible share of the glow that shows. */
	readonly modelInView: boolean;
	/** The glow draws the sky from the Sun, so the UI credits the skybox. */
	readonly skyFromSun: boolean;
	/** The glow that draws, for the lens of a black hole, or null while none
	 *  does. Asked in each frame that the lens draws, after `update`. `past`:
	 *  how far (rad) the lens reaches past the view's edge for the sky
	 *  (`skyPastView`). */
	lensed(past: number): DrawnSky | null;
	/** True while a frame would change what draws. */
	busy(): boolean;
	dispose(): void;
}
