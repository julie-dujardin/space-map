/**
 * Voyager 2's Grand Tour, 1977 to today: away from the Earth, then by
 * Jupiter, Saturn, Uranus and Neptune over its shoulder, turning to the moons
 * it passed closest, with the clock racing through each cruise seen from
 * afar, where the trail bends at each planet; and out to where it is today.
 *
 * Closest approaches as the export places them (they match JPL's to the
 * minute).
 */

import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { eclipticToScene } from '#lib/math/travel/state.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { pieceClock, type Piece } from '../clock';
import { still, travel } from '../moves';
import {
	add,
	cross,
	dot,
	ease,
	length,
	monotone,
	normalize,
	scale,
	slerp,
	sub,
	type ScenePose
} from '../path';
import type { Move, Scenario, View } from '../scenario';
import { jdOf, type Sky } from '../sky';
import { chain, type Leg } from '../timeline';
import { eclipticDir } from '../views';

const SUN = 'naif-10';
const EARTH = 'naif-399';
const VOYAGER = 'probe-49000448';

const km = kmToScene;
const RAD = Math.PI / 180;
const NORTH: Vec3 = [0, 1, 0];

/** Where the camera sits behind the craft: back from it, away from the way
 *  it looks, and above and beside that line. */
interface Shoulder {
	backKm: number;
	upKm: number;
	sideKm: number;
}

/** A turn of the view from the planet to a moon and back. */
interface Glance {
	moon: string;
	/** Closest approach to it, UTC. */
	at: number;
	/** Seconds of video the view takes to turn to it, and stays on it. */
	turn: number;
	hold: number;
	/** The lens while on it, degrees. */
	fov: number;
}

interface Flyby {
	name: string;
	planet: string;
	/** Closest approach, UTC. */
	at: number;
	/** The planet from the Sun then, AU on ecliptic J2000 axes (see `EARTH_AT_START`). */
	place: Vec3;
	/** Seconds of video by the planet, and the sky's seconds per second. */
	seconds: number;
	rate: number;
	/** Seconds of video before closest approach. */
	before: number;
	fov: number;
	glances: Glance[];
	/** The shoulder at the start, the middle and the end. */
	shoulder: [Shoulder, Shoulder, Shoulder];
}

const SHOULDER: [Shoulder, Shoulder, Shoulder] = [
	{ backKm: 0.032, upKm: 0.008, sideKm: 0.011 },
	{ backKm: 0.026, upKm: 0.006, sideKm: 0.009 },
	{ backKm: 0.03, upKm: 0.008, sideKm: 0.005 }
];

const FLYBYS: Flyby[] = [
	{
		name: 'jupiter',
		planet: 'naif-599',
		at: jdOf('1979-07-09T22:28:00Z'),
		place: [-3.93661, 3.59323, 0.07341],
		seconds: 20,
		rate: 6000,
		before: 12,
		fov: 40,
		glances: [
			{ moon: 'naif-503', at: jdOf('1979-07-09T07:14:00Z'), turn: 1.6, hold: 1.6, fov: 22 },
			{ moon: 'naif-502', at: jdOf('1979-07-09T17:50:00Z'), turn: 1.6, hold: 1.2, fov: 22 }
		],
		shoulder: SHOULDER
	},
	{
		name: 'saturn',
		planet: 'naif-699',
		at: jdOf('1981-08-26T03:23:00Z'),
		place: [-9.39229, -1.95291, 0.40725],
		seconds: 17,
		rate: 2700,
		before: 9.5,
		fov: 50,
		glances: [],
		shoulder: SHOULDER
	},
	{
		name: 'uranus',
		planet: 'naif-799',
		at: jdOf('1986-01-24T17:58:00Z'),
		place: [-3.66807, -18.7673, -0.02202],
		seconds: 18,
		rate: 1200,
		before: 11,
		fov: 28,
		glances: [
			{ moon: 'naif-705', at: jdOf('1986-01-24T17:02:00Z'), turn: 1.5, hold: 1.2, fov: 16 }
		],
		shoulder: SHOULDER
	},
	{
		name: 'neptune',
		planet: 'naif-899',
		at: jdOf('1989-08-25T03:55:00Z'),
		place: [6.00031, -29.608, 0.47145],
		seconds: 19,
		rate: 1800,
		before: 7,
		fov: 45,
		glances: [{ moon: 'naif-801', at: jdOf('1989-08-25T09:09:00Z'), turn: 2, hold: 3, fov: 20 }],
		shoulder: SHOULDER
	}
];

/** The export's trajectory starts nine and a half hours after the launch. */
const START = jdOf('1977-08-21T00:05:00Z');
/** The Earth from the Sun at `START`, AU on ecliptic J2000 axes, read from the
 *  export like each flyby's `place`: a place read at another date in a frame
 *  leaves the body there, and later reads in that frame get it. */
const EARTH_AT_START: Vec3 = [0.8593, -0.5338, -0.00002];
const TODAY = jdOf('2026-12-09T00:00:00Z');
/** Voyager 2 from the Sun today, on ecliptic J2000 axes, read from the
 *  export: the page cannot place the craft decades from the frame's date. */
const OUT_TODAY: Vec3 = [0.27686, -0.73149, -0.62312];
const LAUNCH_SECONDS = 7;
const LAUNCH_RATE = 900;
const END_RATE = 3600;

/** 0 before `a`, rising smoothly to 1 at `b`. */
const rise = (x: number, a: number, b: number) => ease((x - a) / (b - a));

function lerpShoulder(a: Shoulder, b: Shoulder, u: number): Shoulder {
	return {
		backKm: a.backKm + (b.backKm - a.backKm) * u,
		upKm: a.upKm + (b.upKm - a.upKm) * u,
		sideKm: a.sideKm + (b.sideKm - a.sideKm) * u
	};
}

/** Over the craft's shoulder toward `toward`, the view turned to a moon by
 *  `w`. */
function shoulderView(toward: string, p: Shoulder, moon?: { id: string; w: number }): View {
	return (sky) => {
		const at = sky.centre(VOYAGER);
		const ahead = sub(sky.centre(toward), at);
		let dir = normalize(ahead);
		if (moon && moon.w > 0) dir = slerp(dir, normalize(sub(sky.centre(moon.id), at)), moon.w);
		const side = normalize(cross(dir, NORTH));
		const up = cross(side, dir);
		const eye = add(
			add(scale(dir, -km(p.backKm)), scale(up, km(p.upKm))),
			scale(side, km(p.sideKm))
		);
		return { ref: VOYAGER, eye, look: scale(dir, length(ahead)), up };
	};
}

/** Seconds into the flyby leg at which the clock passes `jd`. */
const secondsAt = (f: Flyby, jd: number) => f.before + ((jd - f.at) * 86400) / f.rate;

/** How far the view has turned to a glance, `s` seconds into the leg. */
function glanceWeight(f: Flyby, g: Glance, s: number): number {
	const mid = secondsAt(f, g.at);
	const a = mid - g.hold / 2;
	const b = mid + g.hold / 2;
	return Math.min(rise(s, a - g.turn, a), 1 - rise(s, b, b + g.turn));
}

/** The moon the view turns to at `s` seconds into the leg, if any. */
function moonAt(f: Flyby, s: number): { id: string; w: number } | undefined {
	for (const g of f.glances) {
		const w = glanceWeight(f, g, s);
		if (w > 0) return { id: g.moon, w };
	}
	return undefined;
}

function flybyShoulder(f: Flyby, t: number): Shoulder {
	const [a, b] = t < 0.5 ? [f.shoulder[0], f.shoulder[1]] : [f.shoulder[1], f.shoulder[2]];
	return lerpShoulder(a, b, ease(t < 0.5 ? t * 2 : t * 2 - 1));
}

const flybyMove =
	(f: Flyby): Move =>
	(t, sky) =>
		shoulderView(f.planet, flybyShoulder(f, t), moonAt(f, t * f.seconds))(sky);

function flybyFov(f: Flyby, s: number): number {
	let fov = f.fov;
	for (const g of f.glances) fov += (g.fov - f.fov) * glanceWeight(f, g, s);
	return fov;
}

/** Over the way from `from` to `to`, places from the Sun in AU on ecliptic
 *  axes: looking at its middle, raised `tilt` degrees out of the ecliptic on
 *  the Sun's side, `fit` times its length off, the way running left to
 *  right. Held against the Sun. */
function overWay(from: Vec3, to: Vec3, p: { tilt: number; fit: number }): View {
	const inScene = (v: Vec3): Vec3 => {
		const [x, y, z] = eclipticToScene(scale(v, AU_KM));
		return [x, y, z];
	};
	const a = inScene(from);
	const b = inScene(to);
	const look = scale(add(a, b), 0.5);
	const across = normalize(sub(b, a));
	let side = normalize(cross(NORTH, across));
	if (dot(side, look) > 0) side = scale(side, -1);
	const t = p.tilt * RAD;
	const dir = add(scale(NORTH, Math.sin(t)), scale(side, Math.cos(t)));
	const eye = add(look, scale(dir, length(sub(b, a)) * p.fit));
	const pose: ScenePose = { ref: SUN, eye, look, up: normalize(cross(across, scale(dir, -1))) };
	return () => pose;
}

/** From `au` off, raised `tilt` degrees, square to the craft's way out
 *  today, looking at the point `lookAu` out along it. */
const overAll =
	(p: { au: number; tilt: number; lookAu: number }): View =>
	() => {
		const out = eclipticDir(OUT_TODAY);
		const side = normalize(cross(NORTH, out));
		const t = p.tilt * RAD;
		const dir = add(scale(NORTH, Math.sin(t)), scale(side, Math.cos(t)));
		const look = scale(out, km(p.lookAu * AU_KM));
		return { ref: SUN, eye: add(look, scale(dir, km(p.au * AU_KM))), look, up: NORTH };
	};

const scenario: Scenario = {
	title: "Voyager 2's Grand Tour",
	url: '/p/49000448?at=1977-08-21T00:05:00Z',
	shots(_skyAt, o) {
		if (o.check === 'hga') {
			// From the Earth's way the dish should face the camera.
			const jd = FLYBYS[Number(o.at ?? 0)].at;
			return [
				{
					name: 'hga',
					seconds: 2,
					focus: VOYAGER,
					jd: () => jd,
					labels: () => 0,
					pose: (_t, sky) => {
						const toEarth = normalize(sub(sky.centre(EARTH), sky.centre(VOYAGER)));
						return { ref: VOYAGER, eye: scale(toEarth, km(0.03)), look: [0, 0, 0], up: NORTH };
					}
				}
			];
		}
		const legs: Leg[] = [];
		const launchFrom: Shoulder = { backKm: 0.03, upKm: 0.007, sideKm: 0.012 };
		const launchTo: Shoulder = { backKm: 0.036, upKm: 0.009, sideKm: 0.01 };
		legs.push({
			name: 'launch',
			seconds: LAUNCH_SECONDS,
			move: (t, sky) => shoulderView(EARTH, lerpShoulder(launchFrom, launchTo, t))(sky)
		});
		let last: View = shoulderView(EARTH, launchTo);
		let from = EARTH_AT_START;
		for (const f of FLYBYS) {
			const wide = overWay(from, f.place, { tilt: 50, fit: 0.85 });
			const first = shoulderView(f.planet, f.shoulder[0], moonAt(f, 0));
			legs.push(
				{ name: `out to ${f.name}`, seconds: 4.5, move: travel(last, wide, { rho: 1.3 }) },
				{ name: `cruise to ${f.name}`, seconds: 4, move: still(wide) },
				{ name: `in to ${f.name}`, seconds: 4.5, move: travel(wide, first, { rho: 1.3 }) },
				{ name: f.name, seconds: f.seconds, move: flybyMove(f) }
			);
			last = shoulderView(f.planet, f.shoulder[2], moonAt(f, f.seconds));
			from = f.place;
		}
		const whole = overAll({ au: 330, tilt: 25, lookAu: 55 });
		const finale = (p: Shoulder) => shoulderView(SUN, p);
		const finalFrom: Shoulder = { backKm: 0.04, upKm: 0.01, sideKm: 0.016 };
		const finalTo: Shoulder = { backKm: 0.024, upKm: 0.006, sideKm: 0.009 };
		legs.push(
			{ name: 'out of the solar system', seconds: 6, move: travel(last, whole, { rho: 1.3 }) },
			{ name: 'to today', seconds: 7, move: still(whole) },
			{
				name: 'in to voyager',
				seconds: 6,
				move: travel(whole, finale(finalFrom), { rho: 1.3 })
			},
			{
				name: 'today',
				seconds: 7,
				move: (t, sky) => finale(lerpShoulder(finalFrom, finalTo, ease(t)))(sky)
			}
		);
		const tour = chain(legs, 2);
		const x = (name: string) => tour.startOf(name);
		const end = tour.seconds;

		// The clock: steady by each planet, racing between them.
		const pieces: Piece[] = [];
		let jd = START + (LAUNCH_SECONDS * LAUNCH_RATE) / 86400;
		pieces.push({
			x0: 0,
			x1: LAUNCH_SECONDS,
			jd0: START,
			jd1: jd,
			r0: LAUNCH_RATE,
			r1: LAUNCH_RATE
		});
		let rate = LAUNCH_RATE;
		let at = LAUNCH_SECONDS;
		for (const f of FLYBYS) {
			const x0 = x(f.name);
			const jd0 = f.at - (f.before * f.rate) / 86400;
			const jd1 = f.at + ((f.seconds - f.before) * f.rate) / 86400;
			pieces.push({ x0: at, x1: x0, jd0: jd, jd1: jd0, r0: rate, r1: f.rate });
			pieces.push({ x0, x1: x0 + f.seconds, jd0, jd1, r0: f.rate, r1: f.rate });
			jd = jd1;
			rate = f.rate;
			at = x0 + f.seconds;
		}
		const hold = x('today');
		pieces.push({ x0: at, x1: hold, jd0: jd, jd1: TODAY, r0: rate, r1: END_RATE });
		pieces.push({
			x0: hold,
			x1: end + 1,
			jd0: TODAY,
			jd1: TODAY + ((end + 1 - hold) * END_RATE) / 86400,
			r0: END_RATE,
			r1: END_RATE
		});
		const clock = pieceClock(pieces);

		// Lines over the cruises, none by the planets: they fade in the
		// middle of each travel, where all is small.
		const wideAt: [number, number][] = FLYBYS.map((f) => [
			x(`out to ${f.name}`) + 2.5,
			x(`in to ${f.name}`) + 2.5
		]);
		wideAt.push([x('out of the solar system') + 3, x('in to voyager') + 3]);
		const wideness = (s: number) =>
			Math.max(
				...wideAt.map(([a, b]) => Math.min(rise(s, a - 1, a + 1), 1 - rise(s, b - 1, b + 1)))
			);
		// A wide lens over the cruises and each flyby's own by its planet.
		const lensKeys: [number, number][] = [
			[0, 30],
			[LAUNCH_SECONDS, 30]
		];
		for (const f of FLYBYS) {
			lensKeys.push(
				[x(`cruise to ${f.name}`), 55],
				[x(f.name), flybyFov(f, 0)],
				[x(f.name) + f.seconds, flybyFov(f, f.seconds)]
			);
		}
		lensKeys.push([x('to today'), 55], [x('today'), 35]);
		const lens = monotone(lensKeys);
		const fovAt = (s: number) => {
			const f = FLYBYS.find((f) => s >= x(f.name) && s < x(f.name) + f.seconds);
			return f ? flybyFov(f, s - x(f.name)) : lens(s);
		};

		const hidden: MapLayerId[] = ['asteroids', 'comets', 'satellites', 'debris'];
		return [
			{
				name: 'voyager 2',
				seconds: end,
				label: (t) => tour.legAt(t * end),
				jd: (t) => clock(t * end),
				focus: VOYAGER,
				hide: hidden,
				// Names over the cruises only, when the driver draws them.
				labels: (t) => wideness(t * end),
				overlays: (t) => wideness(t * end),
				fov: (t) => fovAt(t * end),
				pose: (t, sky: Sky) => tour.pose(t * end, sky)
			}
		];
	}
};

export default scenario;
