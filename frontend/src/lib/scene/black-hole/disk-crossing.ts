/**
 * Where a view ray meets the plane of a thin disk about a Schwarzschild black
 * hole, and the shift of the disk's light there, in double precision: the
 * reference that the disk shader is checked against. Lengths are in
 * Schwarzschild radii and the observer is static.
 *
 * A ray stays in the plane through the hole that holds it. It meets the
 * disk's plane on one line of that plane, at angles `turn`, `turn + π`, …
 * about the hole from the observer: the direct image, then the images of
 * light that went around the hole.
 */
import { Vector3 } from 'three';
import { type DeflectionSampler, tableOrbit } from './deflection-table.ts';
import { type DiskSampler, tableInverseRadius } from './disk-table.ts';
import { MU, orbitInverseRadius, sweptAngle } from './geodesic.ts';

/** A view ray against a disk's plane. */
export interface RayPlane {
	/** The observer's radius. */
	r: number;
	/** Angle from the ray to the direction of the hole's centre. */
	psi: number;
	/** Angle about the hole from the observer to the disk's plane, on the
	 *  side the ray leaves by: 0 to π. */
	turn: number;
	/** Cosine of the angle from the disk's spin axis to the axis that the
	 *  view ray turns about. */
	spin: number;
	/** Unit vectors of the ray's plane: from the hole to the observer, and
	 *  across it on the ray's side. */
	out: Vector3;
	side: Vector3;
}

/** `hole`: the hole's centre from the observer. `ray`: the view ray, unit.
 *  `axis`: the disk's spin axis, unit. All on the same axes. */
export function rayPlane(hole: Vector3, ray: Vector3, axis: Vector3): RayPlane {
	const r = hole.length();
	const out = hole.clone().divideScalar(-r);
	const about = new Vector3().crossVectors(out, ray);
	const sin = about.length();
	about.divideScalar(sin);
	const side = new Vector3().crossVectors(about, out);
	const nx = axis.dot(out);
	return {
		r,
		psi: Math.atan2(sin, -ray.dot(out)),
		turn: Math.atan2(Math.abs(nx), -axis.dot(side) * (nx >= 0 ? 1 : -1)),
		spin: axis.dot(about),
		out,
		side
	};
}

/**
 * Inverse radius where the view ray of a static observer at `r`, at `psi`
 * from the hole's centre, has turned `turn` about the hole. Null where it
 * has left or crossed the horizon by then, and for a ray that stays under
 * the photon sphere, where no disk is.
 */
export function diskCrossing(r: number, psi: number, turn: number): number | null {
	const u = 1 / r;
	const sin = Math.sin(psi);
	if (Math.abs(sin) < 1e-300) return null;
	const e2 = (u * u * (1 - u)) / (sin * sin);
	if (e2 === MU || (e2 < MU && u >= 2 / 3)) return null;
	const here = sweptAngle(e2, u);
	if (Math.cos(psi) > 0) return orbitInverseRadius(e2, here + turn);
	return turn > here ? null : orbitInverseRadius(e2, here - turn);
}

/**
 * Frequency seen over frequency sent for light from gas on a circular orbit
 * at inverse radius `u`, by a static observer at inverse radius `observer`
 * on a ray of `e2`. `spin`: as `RayPlane` has it.
 */
export function diskShift(observer: number, e2: number, u: number, spin: number): number {
	const orbit = Math.sqrt((0.5 * u * u * u) / e2);
	return Math.sqrt(1 - 1.5 * u) / (Math.sqrt(1 - observer) * (1 + orbit * spin));
}

/** `bhDiskCrossing` of the disk shader, in double precision, from the two
 *  tables as the samplers read them. Over 1/3 or under 0 where the ray meets
 *  no disk. */
export function tableCrossing(
	deflection: DeflectionSampler,
	disk: DiskSampler,
	u: number,
	sinPsi: number,
	cosPsi: number,
	turn: number
): number {
	const orbit = tableOrbit(deflection, u, sinPsi, cosPsi);
	if (orbit.sense === 0) return 1;
	let phi = orbit.here + orbit.sense * turn;
	if (orbit.sense > 0 && phi > orbit.apsis) phi = 2 * orbit.apsis - phi;
	return tableInverseRadius(disk, orbit.e2, phi);
}
