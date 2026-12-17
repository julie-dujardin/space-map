/**
 * What makes an object of the extrasolar catalogue a black hole for the scene:
 * its Metadata class. Its mass gives the size of the hole. A hole draws no
 * sphere, no point and no light; one with no mass draws nothing at all.
 */
import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
import {
	BLACK_HOLE_MASS_SLUG,
	homeRow,
	type ExtrasolarRecord
} from '#lib/fetch/extrasolar/lookup.ts';
import { EDGE_SHIFT_PX } from '#lib/scene/starfield/lens.ts';
import { positiveNumber } from '#lib/scene/starfield/record.ts';
import { surfaceImpact } from './surface.ts';

const BLACK_HOLE_CLASS = 'black hole';
/** Schwarzschild radius of one solar mass, km: 2GM☉/c². */
export const RS_KM_PER_SOLAR_MASS = 2.95325;
/** Closest the camera comes to the centre of a lens body, in the radius
 *  that the camera keeps off: a hole's horizon, a neutron star's surface. */
export const CAMERA_LIMIT_RADII = 1.01;
/** Camera distance that frames a hole, Schwarzschild radii: its shadow is
 *  5.9° across, a tenth of the height of a 60° view. */
export const HOLE_VIEW_RS = 50;
/** Camera distance that frames a hole's disk, in its outer radii: the disk
 *  spans two thirds of the height of a 60° view. */
export const HOLE_DISK_VIEW_RADII = 3;

/** Radius (in the unit of `rs`) of the sphere that looks as wide from
 *  `distance` as the shadow of a hole of Schwarzschild radius `rs`, or as the
 *  lensed surface of radius `surface` about it: `distance` times the sine of
 *  the edge's angle. Inside the photon sphere the shadow covers half the sky
 *  or more, and it is `distance`. */
export function shadowRadius(rs: number, distance: number, surface = 0): number {
	if (distance <= 1.5 * rs) return distance;
	return surfaceImpact(surface / rs) * rs * Math.sqrt(1 - rs / distance);
}

/** The Schwarzschild radius (km) of a record classed a black hole, null where
 *  it has no mass. Undefined for any other object. A held star has its mass
 *  on its System row, a hole with a Point source row in `mass_literature`,
 *  and the central hole of a galaxy in `mass` of its Black-hole mass row. */
export function holeRsKm(record: ExtrasolarRecord): number | null | undefined {
	if (record.metadata.class !== BLACK_HOLE_CLASS) return undefined;
	const home = homeRow(record);
	const column = record.home === BLACK_HOLE_MASS_SLUG ? 'mass' : 'mass_literature';
	const mass = systemNode(record)?.star?.mass ?? (home && positiveNumber(home, column));
	return mass ? mass * RS_KM_PER_SOLAR_MASS : null;
}

/** The farthest (scene units) that the lens of a hole of `rsScene` shows on a
 *  view of `pixel` rad a device pixel: its Einstein angle `√(2 r_s / D)` is
 *  `EDGE_SHIFT_PX` pixels. */
export function lensRange(rsScene: number, pixel: number): number {
	return (2 * rsScene) / (EDGE_SHIFT_PX * pixel) ** 2;
}
