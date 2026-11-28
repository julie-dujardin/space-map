/**
 * The look of the Galaxy from outside its disc, shared by the volume glow and
 * the light Galaxy so the two tiers draw one picture.
 *
 * Face-on the disc's surface brightness is a tenth of the band's, and the
 * centre's is hundreds of times the Sun's radius's. So outside the disc the
 * look lifts the exposure and bends the glow's curve to hold the centre.
 *
 * It is one curve that bends by place, not a second one faded in: two curves
 * draw the centre in two hues and two brightnesses, and the Galaxy changes
 * between them as the camera moves. At the Sun the bend is none, so the join
 * with the skybox holds. Like `placeGain`, it follows the camera's place alone.
 */

import type { Vec3 } from '#lib/scene/dust/octahedral.ts';

/** The Galactic centre on nest axes (pc), as the model has it. */
export const CENTRE: Vec3 = [8277, 0, -21];

const OUTSIDE_HEIGHT_PC: [number, number] = [500, 2_500];
const OUTSIDE_RADIUS_PC: [number, number] = [15_000, 25_000];
/** Gain (mag) of the look over the exposure by place, fully outside. */
export const LOOK_GAIN_MAG = 1.6;
/** The curve's bend, fully outside: higher holds a brighter centre. */
export const LOOK_SOFTEN = 3;

function smooth(x: number, [a, b]: [number, number]): number {
	const t = Math.min(Math.max((x - a) / (b - a), 0), 1);
	return t * t * (3 - 2 * t);
}

function radiusFromCentre(at: Vec3): number {
	return Math.hypot(at[0] - CENTRE[0], at[1] - CENTRE[1]);
}

/** As `outsideness`, by height above the plane alone: seen edge-on, the
 *  young layer lies inside the dust lane, and lifting it would draw a bright
 *  line where the lane is dark. */
export function aboveness(at: Vec3): number {
	return smooth(Math.abs(at[2] - CENTRE[2]), OUTSIDE_HEIGHT_PC);
}

/** How far outside the disc the camera is (nest axes, pc), 0 to 1: by height
 *  above the plane, or by distance from the Galactic centre past the disc's
 *  edge. */
export function outsideness(at: Vec3): number {
	return Math.max(aboveness(at), smooth(radiusFromCentre(at), OUTSIDE_RADIUS_PC));
}

export function lookGain(at: Vec3): number {
	return 10 ** (0.4 * LOOK_GAIN_MAG * outsideness(at));
}

/** The young arms and H II regions lifted outside, where they draw the
 *  spiral; inside, their thin layer would draw a line along the band. */
export const LOOK_YOUNG_GAIN = 4;
export const LOOK_HII_GAIN = 10;

export function lookYoungGain(at: Vec3): [number, number] {
	const o = aboveness(at);
	return [1 + (LOOK_YOUNG_GAIN - 1) * o, 1 + (LOOK_HII_GAIN - 1) * o];
}

/**
 * GLSL of `lookShown(g)`, the screen value of an exposed glow `g`: the glow's
 * `1 - e^-x`, of the light lifted by `uLift` and compressed by its mean
 * (Lupton et al. 2004), so the disc keeps its colour and the centre goes white
 * as it does inside. `uCurve` is the share of the bend, 0 inside the disc.
 */
export const LOOK_GLSL = /* glsl */ `
uniform float uCurve;
uniform float uLift;
uniform float uSoften;

vec3 lookShown(vec3 g) {
	if (uCurve <= 0.0) return 1.0 - exp(-g);
	g *= uLift;
	float k = uSoften * uCurve * (g.r + g.g + g.b) / 3.0 + 1e-6;
	return 1.0 - exp(-g * asinh(k) / k);
}
`;
