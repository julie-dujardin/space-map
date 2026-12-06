/**
 * The two images of a point lens in the weak field, in closed form: the far
 * range of the black hole lens.
 */

/** Einstein angle (rad) of a hole at `lens` Schwarzschild radii, for a source
 *  at `source` from the observer on the same line. */
export function einsteinAngle(lens: number, source = Infinity): number {
	const reach = source === Infinity ? 1 : (source - lens) / source;
	return Math.sqrt((2 * reach) / lens);
}

export interface PointLensImages {
	/** Angles of the images from the lens, toward the source: the primary, then
	 *  the secondary, which is under 0. */
	theta: [number, number];
	/** Flux of each image over the flux of the source. */
	magnification: [number, number];
}

/** The images of a source at `beta` (rad, over 0) from a lens of Einstein angle `thetaE`. */
export function pointLens(beta: number, thetaE: number): PointLensImages {
	const ring = thetaE * thetaE;
	const root = Math.sqrt(beta * beta + 4 * ring);
	const primary = 0.5 * (beta + root);
	// (beta − root) / 2, without the cancellation at a large beta.
	const secondary = (-2 * ring) / (beta + root);
	// |theta|³ / (beta · (theta² + ring)): the Jacobian 1 − (thetaE / theta)⁴
	// with theta² − ring = beta · theta, which float32 holds at a small beta.
	const p = ring / (primary * primary);
	const q = (secondary * secondary) / ring;
	return {
		theta: [primary, secondary],
		magnification: [primary / (beta * (1 + p)), (-secondary * q) / (beta * (1 + q))]
	};
}
