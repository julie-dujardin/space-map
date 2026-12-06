/**
 * Light rays about a Schwarzschild black hole, in double precision. The
 * reference that the deflection table and the lens shader are checked against.
 *
 * Lengths are in Schwarzschild radii. A ray is a curve `u(φ)` in its orbital
 * plane, with `u = 1 / r` and `(du/dφ)² = e² − u²(1 − u)`; `e = 1 / b` is the
 * inverse of its impact parameter. A ray with `e² = MU` winds onto the photon
 * sphere at `u = 2/3`.
 *
 * The cubic `e² − u²(1 − u)` is factored at its roots. One change of variable
 * per case then leaves a smooth integrand, at any distance from the critical ray.
 */

/** `e²` of the critical ray: `b = √27 / 2` Schwarzschild radii. */
export const MU = 4 / 27;
/** The nearest static observer of the lens code, Schwarzschild radii: none
 *  is at the horizon. */
export const NEAREST_OBSERVER = 1.0001;

const GAUSS_NODES = [0.1834346424956498, 0.525532409916329, 0.7966664774136267, 0.9602898564975363];
const GAUSS_WEIGHTS = [
	0.362683783378362, 0.3137066458778873, 0.2223810344533745, 0.1012285362903763
];
/** Longest panel of the rule, in the integration variable, for the reference. */
const PANEL_SPAN = 0.15;

function integrate(
	f: (t: number) => number,
	from: number,
	to: number,
	panels: number,
	longest: number
): number {
	if (!Number.isFinite(to - from)) throw new RangeError(`integral over ${from} to ${to}`);
	const count = Math.max(panels, Math.ceil(Math.abs(to - from) / longest));
	const half = (to - from) / (2 * count);
	let sum = 0;
	for (let p = 0; p < count; p++) {
		const mid = from + (2 * p + 1) * half;
		for (let i = 0; i < 4; i++) {
			const dt = GAUSS_NODES[i] * half;
			sum += GAUSS_WEIGHTS[i] * (f(mid - dt) + f(mid + dt));
		}
	}
	return sum * half;
}

/** Inverse radius of the nearest point of a ray with `e² < MU`. */
export function apsis(e2: number): number {
	const a = Math.asin(Math.sqrt(Math.min(e2 / MU, 1)));
	return (4 / 3) * Math.cos(a / 3 - Math.PI / 6) * Math.sin(a / 3);
}

/**
 * The deflection `D(e², u)` at each of `us`, which ascend: the angle `φ` that
 * a ray from infinity has swept when it reaches `u` inbound, less the
 * `atan2(u, du/dφ)` that a straight line has swept there. Each gap between
 * values takes `panels` panels of the rule or more, none longer than `longest`.
 * `e2` is not `MU`; with `e² < MU` no value passes the apsis.
 */
export function orbitDeflections(
	e2: number,
	us: ArrayLike<number>,
	panels = 1,
	longest = PANEL_SPAN
): Float64Array {
	const out = new Float64Array(us.length);
	let swept = 0;
	if (e2 < MU) {
		// Roots u1 < 0 < ua < u3. With ua − u = gap · sinh²t the integrand is
		// 2 / √(u − u1).
		const ratio = e2 / MU;
		const a =
			ratio < 0.5 ? Math.asin(Math.sqrt(ratio)) : Math.PI / 2 - Math.asin(Math.sqrt(1 - ratio));
		const ua = apsis(e2);
		const gap = (2 / Math.sqrt(3)) * Math.sin((Math.PI - 2 * a) / 3);
		const span = (2 / Math.sqrt(3)) * Math.sin((2 * a) / 3);
		const f = (t: number) => 2 / Math.sqrt(span - gap * Math.sinh(t) ** 2);
		let t = Math.asinh(Math.sqrt(ua / gap));
		for (let i = 0; i < us.length; i++) {
			const below = Math.max(ua - us[i], 0);
			const next = Math.asinh(Math.sqrt(below / gap));
			swept += integrate(f, next, t, panels, longest);
			t = next;
			const slope = Math.sqrt((span - below) * below * (gap + below));
			out[i] = swept - Math.atan2(us[i], slope);
		}
	} else {
		// One real root u1 and the pair m ± i·n. With u − m = n · sinh t the
		// integrand is 1 / √(u − u1).
		const b = (2 / 3) * Math.asinh(Math.sqrt(e2 / MU - 1));
		const m = (1 + Math.cosh(b)) / 3;
		const n = Math.sinh(b) / Math.sqrt(3);
		const span = Math.cosh(b);
		const f = (t: number) => 1 / Math.sqrt(span + n * Math.sinh(t));
		let t = Math.asinh(-m / n);
		for (let i = 0; i < us.length; i++) {
			const next = Math.asinh((us[i] - m) / n);
			swept += integrate(f, t, next, panels, longest);
			t = next;
			const slope = Math.sqrt((us[i] - m + span) * ((us[i] - m) ** 2 + n * n));
			out[i] = swept - Math.atan2(us[i], slope);
		}
	}
	return out;
}

/** `D(MU, u)` under the photon sphere, where `(du/dφ)² = (2/3 − u)²(u + 1/3)`. */
function criticalDeflection(u: number): number {
	const root = Math.sqrt(u + 1 / 3);
	const swept = 2 * (Math.atanh(root) - Math.atanh(Math.sqrt(1 / 3)));
	return swept - Math.atan2(u, (2 / 3 - u) * root);
}

/** Panels of one reference integral. */
const REFERENCE_PANELS = 16;

/** Half of the total deflection of a ray that passes the hole with `e² < MU`. */
export function apsisDeflection(
	e2: number,
	panels = REFERENCE_PANELS,
	longest = PANEL_SPAN
): number {
	return orbitDeflections(e2, [apsis(e2)], panels, longest)[0];
}

/** Angle from the hole's centre to the edge of its shadow, for a static
 *  observer at `r`. Over 90° inside the photon sphere. */
export function shadowAngle(r: number): number {
	const u = 1 / r;
	const edge = Math.asin(Math.min(Math.sqrt((u * u * (1 - u)) / MU), 1));
	return u > 2 / 3 ? Math.PI - edge : edge;
}

export interface RayFate {
	/** The ray, followed back from the observer, ends in the hole. */
	captured: boolean;
	/** Angle (rad) from the view ray to the direction it has far from the hole,
	 *  turned toward the hole's centre in the plane of the two. 0 when captured. */
	bend: number;
}

/** The fate of the view ray of a static observer at `r`, at angle `psi` from
 *  the direction to the hole's centre. `panels` and `longest` are those of
 *  `orbitDeflections`: the defaults are the reference's. */
export function traceRay(
	r: number,
	psi: number,
	panels = REFERENCE_PANELS,
	longest = PANEL_SPAN
): RayFate {
	const u = 1 / r;
	const s = Math.sin(psi);
	const c = Math.cos(psi);
	const inbound = c > 0;
	if (Math.abs(s) < 1e-300) return { captured: inbound, bend: 0 };
	const e2 = (u * u * (1 - u)) / (s * s);
	const captured = inbound ? e2 >= MU || u >= 2 / 3 : e2 <= MU && u > 2 / 3;
	if (captured) return { captured, bend: 0 };
	const k = Math.sqrt(1 - u);
	// The static observer sees the ray at `psi`; the straight line of `D` is at atan2(s, k·c).
	const frame = Math.atan2((s * c * u) / (1 + k), s * s + k * c * c);
	// A ray this close to radial has no deflection that a double holds.
	let here = 0;
	// An escaping ray with this `e2` is outbound above the photon sphere.
	if (e2 === MU) here = criticalDeflection(u);
	else if (e2 <= 1e30) here = orbitDeflections(e2, [u], panels, longest)[0];
	return {
		captured,
		bend: (inbound ? 2 * apsisDeflection(e2, panels, longest) - here : here) - frame
	};
}

/** The angle `φ` that a ray from infinity has swept when it first reaches
 *  `u`: at most the apsis with `e² < MU`. `e2` is not `MU`. */
export function sweptAngle(e2: number, u: number): number {
	const slope = Math.sqrt(Math.max(e2 - u * u * (1 - u), 0));
	return orbitDeflections(e2, [u], REFERENCE_PANELS)[0] + Math.atan2(u, slope);
}

/**
 * Inverse radius of a ray from infinity where it has swept `phi`. Null past
 * its end: it has left again (`e² < MU`) or crossed the horizon. `e2` is not
 * `MU`.
 */
export function orbitInverseRadius(e2: number, phi: number): number | null {
	if (phi < 0) return null;
	let top = 1;
	let angle = phi;
	if (e2 < MU) {
		top = apsis(e2);
		const turn = sweptAngle(e2, top);
		if (angle > 2 * turn) return null;
		// The way out mirrors the way in.
		if (angle > turn) angle = 2 * turn - angle;
	} else if (angle > sweptAngle(e2, 1)) return null;
	let low = 0;
	for (let i = 0; i < 60; i++) {
		const middle = (low + top) / 2;
		if (sweptAngle(e2, middle) < angle) low = middle;
		else top = middle;
	}
	return (low + top) / 2;
}
