/**
 * How far the expansion of the universe lets the planner go.
 *
 * The planner holds space still: a crossing is a line between two places that
 * stay where they are, priced in flat spacetime. That holds where gravity holds
 * space together against the expansion: inside one group or cluster of
 * galaxies, as the group catalogues draw them. Between groups, places recede
 * with the Hubble flow, so a craft would have to catch up with a place that
 * space carries away the whole time, and a line between two fixed places gives
 * no real date. Past the cosmic event horizon, no craft reaches the place at
 * all, not even light sent today.
 *
 * Places are comoving distances: the map draws each galaxy where it is today
 * (`docs/export-format/extrasolar.md`, "Frame").
 */

import { norm, sub, type Vec3 } from '#lib/math/travel/index.ts';
import { KM_PER_PC } from '#lib/math/units.ts';

/** Kilometres in a megaparsec. */
const KM_PER_MPC = 1e6 * KM_PER_PC;

/** The cosmology that places the galaxies (`data/.../galaxies/cosmology.py`):
 *  flat ΛCDM with the H0 of Cosmicflows-4 and the matter density of Planck 2018. */
const H0_KMS_MPC = 74.6;
const OMEGA_M = 0.315;
const OMEGA_LAMBDA = 1 - OMEGA_M;
const C_KMS = 299_792.458;

/**
 * The comoving distance of the cosmic event horizon today, km: how far light
 * sent now ever gets, (c / H0) ∫₁^∞ da / (a² E(a)). With x = 1 / a it is
 * (c / H0) ∫₀¹ dx / √(Ωm x³ + ΩΛ), smooth on the whole span, so Simpson's rule
 * on 64 steps holds it to far under a parsec. About 4.62 Gpc.
 */
function eventHorizonKm(): number {
	const steps = 64;
	const f = (x: number) => 1 / Math.sqrt(OMEGA_M * x ** 3 + OMEGA_LAMBDA);
	let sum = f(0) + f(1);
	for (let i = 1; i < steps; i++) sum += (i % 2 === 1 ? 4 : 2) * f(i / steps);
	return (C_KMS / H0_KMS_MPC) * (sum / (3 * steps)) * KM_PER_MPC;
}

export const EVENT_HORIZON_KM = eventHorizonKm();

/** What the expansion leaves of a trip.
 *  - `bound`: both ends in one group or cluster of galaxies, where the planner
 *    prices it.
 *  - `receding`: otherwise; space carries the ends apart.
 *  - `beyond-horizon`: the ends are farther apart than the event horizon, so
 *    nothing leaving one now ever reaches the other. */
export type CosmicReach = 'bound' | 'receding' | 'beyond-horizon';

/** The solar system, at this scale: its barycentre. */
const SOLAR_SYSTEM_KM: Vec3 = [0, 0, 0];

/** What the expansion leaves of a trip between two places, km on the ecliptic
 *  axes of J2000 from the solar-system barycentre. Null is an end in the solar
 *  system. `sameGroup`: both ends are in one group or cluster of galaxies. */
export function cosmicReach(
	originKm: Vec3 | null,
	targetKm: Vec3 | null,
	sameGroup: boolean
): CosmicReach {
	const from = originKm ?? SOLAR_SYSTEM_KM;
	const to = targetKm ?? SOLAR_SYSTEM_KM;
	if (norm(sub(from, to)) > EVENT_HORIZON_KM) return 'beyond-horizon';
	return sameGroup ? 'bound' : 'receding';
}
