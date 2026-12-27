import * as m from '#lib/paraglide/messages.js';
import { ltrIsolate, quantityIsolate } from './bidi.ts';
import { angleParts, fixed, joinParts } from './quantities.ts';

/** About 10 m on the ground: enough to find a building. */
const EARTH_DECIMALS = 4;

/** "28.6084° N, 80.6041° W" — a place on Earth. Longitude in any range. */
export function formatEarthCoordinates(latDeg: number, lonDeg: number): string {
	const lon = ((((lonDeg + 180) % 360) + 360) % 360) - 180;
	const degrees = (value: number) =>
		ltrIsolate(joinParts(angleParts(fixed(Math.abs(value), EARTH_DECIMALS))));
	return [
		(latDeg < 0 ? m.latitude_south : m.latitude_north)({ degrees: degrees(latDeg) }),
		(lon < 0 ? m.longitude_west : m.longitude_east)({ degrees: degrees(lon) })
	]
		.map(quantityIsolate)
		.join(', ');
}
