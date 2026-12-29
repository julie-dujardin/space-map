import { DAYS_PER_YEAR } from '#lib/time/jd.ts';
import type { OrbitalElements } from '#lib/types/objects.ts';
import type { GlobalObjectData } from './object-data';

const MINUTES_PER_DAY = 1440;

/** The body's mean radius (km): the mean of `radii`, else half the SBDB
 *  diameter. The export writes `radii` only where it outranks SBDB. */
export function meanRadiusKm(global: GlobalObjectData | null): number | null {
	const radii = global?.radii;
	if (radii) return (radii.a + radii.b + radii.c) / 3;
	const diameter = global?.sbdb?.diameter;
	return diameter ? diameter / 2 : null;
}

/** Sidereal spin from the IAU pole model where one is ingested, else SBDB's
 *  hours. */
export function rotationPeriodDays(global: GlobalObjectData | null): number | null {
	const w1 = global?.orientation?.w1;
	if (w1) return 360 / Math.abs(w1);
	const hours = global?.sbdb?.rot_per;
	return hours ? hours / 24 : null;
}

/** The body's orbital period: the published figure, else the mean motion of
 *  `elements`, or of the exported orbit without them. Null on an open orbit. */
export function orbitalPeriodDays(
	global: GlobalObjectData | null,
	elements?: OrbitalElements
): number | null {
	if (global?.orbital_period_days) return global.orbital_period_days;
	if (global?.sbdb?.per_y) return global.sbdb.per_y * DAYS_PER_YEAR;
	if (global?.celestrak?.period) return global.celestrak.period / MINUTES_PER_DAY;
	const { n, e } = elements ?? global?.orbit ?? {};
	return n && n > 0 && e != null && e < 1 ? 360 / n : null;
}
