/**
 * What the starfield asks of the Milky Way's glow. Two renderers answer it:
 * the volume march (`glow-sky.ts`) and the light one (`galaxy-lite/`), which
 * needs 2D textures only and so draws on phones.
 */

import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import type { CloudTextures } from './cloud-maps';
import type { GlowFrame } from './glow-sky';
import type { Bands, GaussianSet } from './regions';
import type { ShapeDraw } from '#lib/scene/nebulae/shapes.ts';

/** How a glow draws the nebulae's sprites and shapes: the gain of their light
 *  (its exposure with the look's), the most shape Gaussians at once, and the
 *  dust that dims them. */
export interface NebulaGlow {
	gain: number;
	shapes: number;
	dust: Pick<StarDust, 'columnTo'>;
}

/** The Milky Way's point, as a glow that draws the Milky Way from outside
 *  takes its light (`galaxy-sprite.ts`, `extendedLight`). */
export interface MilkyWayPoint {
	/** Half-light diameter (CSS px). */
	px: number;
	/** Share (0 to 1) of its row in: the point's law takes the image by it. */
	arrival: number;
	/** Light (device px², of 1) of each channel at the glow's whole share;
	 *  0 under the limit or with no row. */
	light: [number, number, number];
	/** Variance (device px²) of the point's dot. */
	blurPx2: number;
}

export interface MilkyWayGlow {
	update(frame: GlowFrame): void;
	/** Share (0 to 1) of the Milky Way from outside that it draws until its
	 *  point takes it over (`MilkyWayPoint`). For the rest, the point takes it
	 *  at `milkyWayPointShare`. */
	readonly outside: number;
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
	/** The nebulae's sprites, on tree axes, and the bands that light them (null
	 *  for the glow's own); null for none. */
	setNebulae(sprites: { set: GaussianSet; bands: Bands | null } | null): void;
	/** The nebulae's 3D shapes to draw from now on. */
	setShapes(draws: readonly ShapeDraw[]): void;
	/** How the last frame drew the nebulae; null where it drew none. */
	nebulaGlow(): NebulaGlow | null;
	/** The Magellanic Clouds' maps, for their stars' dust; null where none draw. */
	readonly cloudDust: CloudTextures | null;
	/** True while a frame would change what draws. */
	busy(): boolean;
	dispose(): void;
}
