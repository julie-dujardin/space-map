/**
 * The scale of physical brightness. A surface has a luminance in cd/m². A
 * point has an illuminance in lux at the camera. A screen value is a luminance
 * times the exposure, so an exposure is in m²/cd.
 *
 * The Sun anchors both: its illuminance at 1 AU and its G magnitude give the
 * lux of every magnitude. Thus a star drawn as a point and the same star drawn
 * as a disc hold the same light.
 */

import { SUN_ABS_G } from '#lib/constants.ts';
import { AU_KM, KM_PER_PC } from '#lib/math/units.ts';
import { SUN_EXPOSURE } from '#lib/scene/glow/exposure.ts';
import { SUN_LIGHT_INTENSITY } from '#lib/scene/lighting.ts';

/** Sunlight at 1 AU with no air (lux): the solar constant at 98 lm/W. */
export const SUN_ILLUMINANCE_LX = 133_000;

/** Mean luminance of the Sun's disc (cd/m²), with the IAU nominal radius. */
export const SUN_LUMINANCE = SUN_ILLUMINANCE_LX / (Math.PI * (695_700 / AU_KM) ** 2);

/** G magnitude of the Sun from 1 AU. */
const SUN_APPARENT_G = SUN_ABS_G + 5 * Math.log10(AU_KM / (10 * KM_PER_PC));

/** Illuminance (lux) of a point of apparent G magnitude `mag`. */
export function illuminanceOfMagnitude(mag: number): number {
	return SUN_ILLUMINANCE_LX * 10 ** (-0.4 * (mag - SUN_APPARENT_G));
}

/** Apparent G magnitude of a point of illuminance `lux`. */
export function magnitudeOfIlluminance(lux: number): number {
	return SUN_APPARENT_G - 2.5 * Math.log10(lux / SUN_ILLUMINANCE_LX);
}

/** Mean luminance (cd/m²) of the disc of a star of absolute G magnitude
 *  `absMag` and radius `radiusKm`. The disc then sends the light of the star's
 *  point from any distance. */
export function starDiscLuminance(absMag: number, radiusKm: number): number {
	return (illuminanceOfMagnitude(absMag) * ((10 * KM_PER_PC) / radiusKm) ** 2) / Math.PI;
}

/** Exposure at which a sunlit surface at 1 AU draws at the level of the fixed
 *  lights. A light of three is an illuminance, so their ratio is an exposure. */
export const DAY_EXPOSURE = SUN_LIGHT_INTENSITY / SUN_ILLUMINANCE_LX;

/** Exposure of the night sky as the map draws it near the Sun. The glow holds
 *  surface brightness in flux of M = 0 at 10 pc per sr. */
export const NIGHT_EXPOSURE = SUN_EXPOSURE / illuminanceOfMagnitude(0);
