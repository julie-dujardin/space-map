/**
 * What makes an object of the extrasolar catalogue a black hole for the scene:
 * its Metadata class. Its mass gives the size of the hole. A hole draws no
 * sphere, no point and no light; one with no mass draws nothing at all.
 */
import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
import { homeRow, type ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { positiveNumber } from '#lib/scene/starfield/record.ts';

const BLACK_HOLE_CLASS = 'black hole';
/** Schwarzschild radius of one solar mass, km: 2GM☉/c². */
export const RS_KM_PER_SOLAR_MASS = 2.95325;
/** Closest the camera comes to a hole's centre, Schwarzschild radii. */
export const CAMERA_LIMIT_RS = 1.01;
/** Camera distance that frames a hole, Schwarzschild radii: its shadow is
 *  5.9° across, a tenth of the height of a 60° view. */
export const HOLE_VIEW_RS = 50;

/** The Schwarzschild radius (km) of a record classed a black hole, null where
 *  it has no mass. Undefined for any other object. A held star has its mass
 *  on its System row, a hole with a row of its own in `mass_literature`. */
export function holeRsKm(record: ExtrasolarRecord): number | null | undefined {
	if (record.metadata.class !== BLACK_HOLE_CLASS) return undefined;
	const home = homeRow(record);
	const mass = systemNode(record)?.star?.mass ?? (home && positiveNumber(home, 'mass_literature'));
	return mass ? mass * RS_KM_PER_SOLAR_MASS : null;
}
