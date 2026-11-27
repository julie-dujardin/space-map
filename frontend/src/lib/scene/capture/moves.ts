/**
 * Moves: camera poses over the fraction `t` of a shot or leg, built from
 * views.
 */

import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import {
	add,
	carry,
	dot,
	ease,
	lerpLog,
	lerpVec,
	length,
	monotone,
	normalize,
	paced,
	scale,
	slerp,
	smoothstep,
	spline,
	sub,
	travelPose,
	type ScenePose,
	type WorldPose
} from './path';
import type { Move, View } from './scenario';
import type { Sky } from './sky';
import { ground, type GroundParams } from './views';

type Numeric<P> = { [K in keyof P]: P[K] extends number ? K : never }[keyof P];

function toWorld(pose: ScenePose, sky: Sky): WorldPose {
	const c = sky.centre(pose.ref);
	return { eye: add(c, pose.eye), look: add(c, pose.look), up: pose.up };
}

/** World vectors back onto `ref`'s centre. */
function onBody(ref: string, w: WorldPose, sky: Sky): ScenePose {
	const c = sky.centre(ref);
	return { ref, eye: sub(w.eye, c), look: sub(w.look, c), up: w.up };
}

/** One view for the whole shot. */
export const still =
	(view: View): Move =>
	(_t, sky) =>
		view(sky);

/** Each number of keyed parameters on its own smooth curve through its keys;
 *  the `logKeys` ones, distances, by ratio. */
function keyedValues<P extends object>(
	frames: [number, P][],
	logKeys: readonly string[] = []
): (t: number) => P {
	const base = frames[0][1] as Record<string, unknown>;
	const curves = new Map<string, (t: number) => number>();
	for (const key of Object.keys(base)) {
		if (typeof base[key] !== 'number') continue;
		const log = logKeys.includes(key);
		const curve = monotone(
			frames.map(([t, p]) => {
				const v = (p as Record<string, number>)[key];
				return [t, log ? Math.log(v) : v] as const;
			})
		);
		curves.set(key, log ? (t) => Math.exp(curve(t)) : curve);
	}
	return (t) => {
		const p = { ...base };
		for (const [key, curve] of curves) p[key] = curve(t);
		return p as P;
	};
}

/**
 * Through keyed views: `frames` pairs a fraction of the shot with the
 * parameters of `make` there, and each number runs on a smooth curve through
 * its keys; the `logKeys` ones, distances, by ratio. Keys at 0 and 1 hold the
 * ends, and a key twice in a row holds still between them.
 */
export function keyed<P extends object>(
	make: (p: P) => View,
	frames: [number, P][],
	{ logKeys = [] as Numeric<P>[] } = {}
): Move {
	const values = keyedValues(frames, logKeys as string[]);
	return (t, sky) => make(values(t))(sky);
}

/** From the view `make(a)` to the view `make(b)`, eased in and out unless
 *  told not to. */
export function tween<P extends object>(
	make: (p: P) => View,
	a: P,
	b: P,
	{ logKeys = [] as Numeric<P>[], eased = true } = {}
): Move {
	const move = keyed(
		make,
		[
			[0, a],
			[1, b]
		],
		{ logKeys }
	);
	return (t, sky) => move(eased ? ease(t) : t, sky);
}

export interface SolarTrackParams extends Omit<GroundParams, 'lon' | 'rangeKm'> {
	/** Local solar time under the camera, in hours: 12 has the Sun overhead
	 *  in longitude, 18 on the evening terminator. */
	hour: number;
	rangeKm: number;
}

/** Over `host` at a set local solar time rather than a set longitude: the
 *  longitude follows the Sun, so a camera keyed between afternoon and
 *  evening stays in daylight whatever the clock does. */
export function solarTrack(host: string, frames: [number, SolarTrackParams][]): Move {
	const values = keyedValues(frames);
	return (t, sky) => {
		const p = values(t);
		const lon = sky.subsolar(host).lon + (p.hour - 12) * 15;
		return ground(host, { ...p, lon })(sky);
	};
}

export interface FlightParams {
	/** How far the pull of the first and last views reaches, as fractions of
	 *  the way: within them the view turns from theirs to the way ahead. */
	turn?: number;
	/** The fraction of the way by which the view's top has turned from the
	 *  first view's to the second's; left out, it turns as the view does
	 *  into the second view's. */
	upBy?: number;
	/** The size the pace slows to at the end, in km, where the second view
	 *  looks past something small and near at something far: a craft. */
	arriveKm?: number;
	/** How much the pace eases at the start and the end, 0 to 1, or both
	 *  alike: at 0 it is even, and the legs on either side carry it into and
	 *  out of the move. */
	easing?: number | [number, number];
	/** Whether the view turns to the way ahead on the way: false swings it
	 *  straight from the first view's to the second's, for a way that would
	 *  look at nothing, such as the sky over a climb. */
	ahead?: boolean;
	/** With `ahead` false, the fraction of the way by which the view has
	 *  turned into the second's: before a cut that moves the first view. */
	turnBy?: number;
}

/**
 * From one view to another in a straight line, looking ahead, at an even
 * pace against the scale of the views: the distance to the start, near it,
 * and to the end, near that. It moves from the first frame, however small
 * the first view is against the way.
 */
export function flight(
	a: View,
	b: View,
	{
		turn = 0.25,
		upBy,
		arriveKm,
		easing = 0.6,
		ahead: viaAhead = true,
		turnBy = 1
	}: FlightParams = {}
): Move {
	return (t, sky) => {
		const pa = a(sky);
		const pb = b(sky);
		const wa = toWorld(pa, sky);
		const wb = toWorld(pb, sky);
		const across = sub(wb.eye, wa.eye);
		const d = length(across);
		const w0 = length(sub(wa.look, wa.eye));
		const w1 = length(sub(wb.look, wb.eye));
		// σ(u) = ln((w0 + u) / w0) + ln((s1 + d) / (s1 + d - u)), even in t.
		const s1 = arriveKm ? kmToScene(arriveKm) : w1;
		const sigma = Math.log((w0 + d) / w0) + Math.log((s1 + d) / s1);
		const c = Math.min(Math.max(t, 0), 1);
		const p = paced(c, typeof easing === 'number' ? [easing, easing] : easing);
		const k = (Math.exp(p * sigma) * w0) / (s1 + d);
		const u = (k * (s1 + d) - w0) / (1 + k);
		const eye = add(wa.eye, scale(across, d > 0 ? u / d : 0));
		const ahead = normalize(across);
		const da = normalize(sub(wa.look, wa.eye));
		const db = normalize(sub(wb.look, wb.eye));
		const first = viaAhead ? slerp(da, ahead, smoothstep(t / turn)) : da;
		const into = viaAhead ? smoothstep((t - 1 + turn) / turn) : smoothstep(t / turnBy);
		const dir = slerp(first, db, into);
		// Each end's top as it is, blended; but where the view comes near
		// to pointing along it, turned along with the view instead, so that
		// it does not roll as it swings past. The second's counts only once the
		// view turns toward it: from a way nearly opposite, the turn that
		// carries it is all but undefined.
		const w = upBy === undefined ? into : smoothstep(t / upBy);
		const plain = slerp(normalize(pa.up), normalize(pb.up), w);
		const carried = slerp(
			carry(carry(normalize(pa.up), da, first), first, dir),
			carry(normalize(pb.up), db, dir),
			w
		);
		const up = slerp(plain, carried, smoothstep((Math.abs(dot(dir, plain)) - 0.85) / 0.12));
		const look = add(eye, scale(dir, lerpLog(w0, w1, c)));
		return onBody(t < 0.5 ? pa.ref : pb.ref, { eye, look, up }, sky);
	};
}

/**
 * Through points that move with the bodies they are set by: `points` gives,
 * at each date, the eye's places [fraction of the leg, offset from `ref`'s
 * centre in scene units]. The curve through them keeps its speed at each.
 * The view looks ahead along the way, turned toward `look` by `aim(t)`.
 */
export function through(
	ref: string,
	points: (sky: Sky) => [number, Vec3][],
	{
		look,
		aim = () => 0,
		up
	}: {
		look?: (sky: Sky, t: number) => Vec3;
		aim?: (t: number) => number;
		up: (sky: Sky, t: number) => Vec3;
	}
): Move {
	return (t, sky) => {
		const curve = spline(points(sky));
		const eye = curve(t);
		const h = 1e-3;
		const step = sub(curve(t + h), curve(t - h));
		const k = length(step) > 0 ? aim(t) : 1;
		const ahead = normalize(step);
		const dir = look && k > 0 ? slerp(ahead, normalize(sub(look(sky, t), eye)), k) : ahead;
		// Where the curve holds still, the look stays at a size of its own.
		const span = Math.max(length(sub(curve(t + 0.02), eye)), 1e-3 * length(eye));
		return { ref, eye, look: add(eye, scale(dir, span)), up: up(sky, t) };
	};
}

/**
 * From one view to another, however far apart and whatever their scale: out,
 * across and in again (see {@link travelPose}). The pose is measured from the
 * nearer end's body, which is the precise one there.
 */
export function travel(
	a: View,
	b: View,
	{
		rho,
		eased = true
	}: {
		rho?: number;
		/** Eased in and out, or neither, or by how much at the start and end
		 *  as in {@link FlightParams.easing}. */
		eased?: boolean | [number, number];
	} = {}
): Move {
	return (t, sky) => {
		const pa = a(sky);
		const pb = b(sky);
		const u = Array.isArray(eased) ? paced(t, eased) : eased ? ease(t) : t;
		const w = travelPose(toWorld(pa, sky), toWorld(pb, sky), u, rho);
		return onBody(u < 0.5 ? pa.ref : pb.ref, w, sky);
	};
}

/** Blend two moves, `b` by `weight(t)` from 0 to 1, by where the eye is and
 *  what it looks at. */
export function blend(a: Move, b: Move, weight: (t: number) => number): Move {
	return (t, sky) => {
		const u = weight(t);
		if (u <= 0) return a(t, sky);
		if (u >= 1) return b(t, sky);
		const pa = a(t, sky);
		const pb = b(t, sky);
		const wa = toWorld(pa, sky);
		const wb = toWorld(pb, sky);
		return onBody(
			u < 0.5 ? pa.ref : pb.ref,
			{
				eye: lerpVec(wa.eye, wb.eye, u),
				look: lerpVec(wa.look, wb.look, u),
				up: slerp(pa.up, pb.up, u)
			},
			sky
		);
	};
}
