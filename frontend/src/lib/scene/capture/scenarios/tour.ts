/**
 * The tour of the solar system and out of the Milky Way, as one unbroken
 * camera move. With the option `ui=clean` it hides the map's markers and
 * lines, and crosses the main belt without slowing.
 *
 * Its dates are the moments, found in the SPICE kernels, when Phobos stands
 * over Mars's afternoon ahead of the canyon flown at sunset, and Pan over
 * Saturn's dusk side.
 */

import { AU_KM, kmToScene } from '#lib/math/units.ts';
import { SUN_ID } from '#lib/constants.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { daysOver, pieceClock, type Piece } from '../clock';
import { flight, keyed, solarTrack, through, travel, type SolarTrackParams } from '../moves';
import {
	add,
	carry,
	cross,
	dot,
	ease,
	length,
	monotone,
	normalize,
	paced,
	scale,
	slerp,
	sub,
	type ScenePose
} from '../path';
import type { Move, Scenario, View } from '../scenario';
import { jdOf, type Sky } from '../sky';
import {
	around,
	chase,
	eclipticDir,
	frozen,
	galactic,
	galacticDir,
	galacticOf,
	galacticPoint,
	ground,
	pinned,
	type AroundParams,
	type ChaseParams
} from '../views';
import { chain, type Leg } from '../timeline';

const MARS = 'naif-499';
const PHOBOS = 'naif-401';
const SATURN = 'naif-699';
const PAN = 'naif-618';
const PLUTO = 'naif-999';
export const CURIOSITY = 'probe-100265984';
const NEW_HORIZONS = 'probe-104804352';

const HOUR = 1 / 24;
const MINUTE = HOUR / 60;

// Curiosity's place in the rover kernel's runout, which carries it to today.
export const ROVER = { lat: -4.8144, lon: 137.3816 };
// The arm's turret, seen from above: 2.2 m from the mast toward 237°. Its
// name plate faces 245°.
export const ARM = { eastKm: -0.00184, northKm: -0.0012, lookUpKm: 0.0009 };
// Straight in front of the arm's name plate, its text running down the arm:
// turned a quarter round, the name reads level.
export const ON_PLATE = {
	eastKm: -0.00133,
	northKm: -0.00123,
	lookUpKm: 0.00132,
	distanceKm: 0.0004,
	azimuth: 245,
	elevation: 0,
	roll: 90
};
// Back off the plate, level, a little above it: looking down from there the
// ground would fill the frame.
export const OFF_PLATE = {
	...ARM,
	lookUpKm: 0.0015,
	distanceKm: 0.0024,
	azimuth: 245,
	elevation: 2,
	roll: 0
};
const ON_ROVER = { eastKm: 0, northKm: 0, lookUpKm: 0.0012 };
// Ius Chasma, the western Valles Marineris.
const IUS = { lat: -7.0, lon: 279.0 };

// Ten minutes before sunset over Ius Chasma: the hour the flight west and
// the canyon keep to.
const DUSK = jdOf('2026-11-23T16:29:00Z');
const FLIGHT_HOURS = 17.5;
// Down the canyon the Sun must outrun the camera toward the terminator ahead,
// so that it stays in daylight.
const CANYON_RATE = 400;

// Down Valles Marineris from Coprates through Melas into Ius Chasma, as
// [east longitude, latitude, height]: the trough's middle, and a height
// 2.5-3 km over its floor and 4-6 km under its rims, from the HRSC/MOLA
// blend DEM (heights over the 3396.19 km sphere the map measures from).
// It comes in over the rim and climbs out of Ius at the end.
const CANYON: [number, number, number][] = [
	[279, -8.0, 6.0],
	[280.5, -8.4, -1.4],
	[282, -8.75, -1.0],
	[284, -8.9, -0.3],
	[286, -9.0, -1.2],
	[287.5, -9.6, -1.8],
	[289, -10.5, -2.2],
	[291, -11.4, -2.0],
	[293, -11.8, -2.0],
	[295, -12.4, -1.8],
	[297, -12.7, 8.0]
];
const CANYON_SECONDS = 18;
// How much of the canyon the camera flies before it climbs out to Phobos.
const CANYON_PART = 0.28;
const CLIMB_SECONDS = 6;
// Under Phobos at the climb's end, the clock having kept the canyon's pace.
// Phobos then stands 35° up ahead, over Mars's afternoon, its Mars-facing
// side in night and lit by Mars.
const ARRIVE =
	DUSK -
	2 * MINUTE -
	((1 - CANYON_PART) * CANYON_RATE * CANYON_SECONDS) / 86400 +
	daysOver(CANYON_RATE, 60, CLIMB_SECONDS);
// How close the camera comes to Phobos's centre: nearer, its shape model and
// map turn soft.
export const PHOBOS_KM = 26;

// From the cut through the main belt the clock runs at a week a second, so
// that the asteroids move from the moment they show.
const BELT_RATE = 7 * 86400;
// Mars to Saturn in mid-November 2014, on ecliptic J2000 axes, a few degrees
// from the way from Mars at the cut to Saturn at the pass. The Sun stands 72-88° off
// it, out of the frame.
const TO_SATURN_ECLIPTIC: Vec3 = [-0.67338, -0.73813, 0.04154];
// Pan just short of Saturn's dusk terminator, where the way in from Mars runs
// along Pan's way round and 21° down through the ring plane. The camera
// crosses that plane in the Encke gap `outKm` out from Pan's path and
// `aheadKm` ahead of Pan, `way` km along at each fraction of the pass; it
// goes by Pan, just above the rings and just outside it, at `passAt`. It
// looks toward a point `lookKm` from Pan toward Saturn, turned that way by
// `aim`: from `start`, to `peak` at `peakAt`, to `end` at `endAt`, so that it
// lets go before Pan is behind.
const PAN_PASS = {
	at: jdOf('2015-01-15T17:36:00Z'),
	outKm: 140,
	aheadKm: 130,
	// Slowest going by Pan, 150 km off: 45 km/s.
	way: [
		[0, -200000],
		[0.182, -30000],
		[0.327, -3500],
		[0.418, -800],
		[0.491, -300],
		[0.564, -180],
		[0.636, -141],
		[0.709, -100],
		[0.782, -30],
		[0.845, 150],
		[0.918, 1500],
		[1, 25000]
	],
	lookKm: 40000,
	aim: { start: 0.5, peak: 0.9, peakAt: 0.564, end: 0, endAt: 0.873 },
	passAt: 0.636,
	seconds: 11,
	lens: 5
} as const;
const NH_CLOSEST = jdOf('2015-07-14T11:50:00Z');
// The Taurus molecular clouds.
const TAURUS = { l: 172, b: -14 };
const NH_SECONDS = 14;
// Seconds of the sky per second of video through the rings, slow enough
// that Pan moves by at 85 km/s, and at Pluto.
const RING_RATE = 5;
const PLUTO_RATE = 180;

const km = kmToScene;
const TO_SATURN = eclipticDir(TO_SATURN_ECLIPTIC);

/** `au` from the Sun on its line through New Horizons, looking at the Sun:
 *  straight back from the craft, with the ecliptic north up. */
function pulledBack(au: number): View {
	return (sky) => {
		const out = normalize(sub(sky.centre(NEW_HORIZONS), sky.centre(SUN_ID)));
		return { ref: SUN_ID, eye: scale(out, km(au * AU_KM)), look: [0, 0, 0], up: [0, 1, 0] };
	};
}

/** 0 before `a`, rising smoothly to 1 at `peak`, back to 0 at `b`. */
function bump(t: number, a: number, peak: number, b: number): number {
	return t < peak ? ease((t - a) / (peak - a)) : ease((b - t) / (b - peak));
}

/** Mars's north, made square to the way the camera looks. */
function marsUp(sky: Sky, look: Vec3): Vec3 {
	const pole = sky.localFrame(MARS, 90, 0).up;
	const d = normalize(look);
	return normalize(sub(pole, scale(d, dot(pole, d))));
}

/** Where Ius Chasma's ground is, from Mars's centre. */
function iusPoint(sky: Sky): Vec3 {
	return scale(sky.localFrame(MARS, IUS.lat, IUS.lon).up, km(sky.radiusKm(MARS)));
}

/** Round Phobos in the plane of Ius Chasma, Phobos and the Sun: `angle` 0 is
 *  under it, between it and Mars; 180 beyond it, on the line from Ius. */
function aroundPhobos(p: { angle: number; distanceKm: number; aim: number }): View {
	return (sky) => {
		const mars = sky.centre(MARS);
		const phobos = sub(sky.centre(PHOBOS), mars);
		const ius = iusPoint(sky);
		const out = normalize(sub(phobos, ius));
		const sun = normalize(sub(sky.centre(SUN_ID), sky.centre(PHOBOS)));
		const side = normalize(sub(sun, scale(out, dot(sun, out))));
		const a = (p.angle * Math.PI) / 180;
		const eye = add(
			phobos,
			scale(add(scale(out, -Math.cos(a)), scale(side, Math.sin(a))), km(p.distanceKm))
		);
		const toPhobos = sub(phobos, eye);
		const toIus = sub(ius, eye);
		const dir = slerp(normalize(toPhobos), normalize(toIus), p.aim);
		const look = add(eye, scale(dir, length(toPhobos)));
		return { ref: MARS, eye, look, up: marsUp(sky, dir) };
	};
}

/** `distanceKm` out from where `from` stands, along a way fixed in space,
 *  looking along `look`. */
function departing(distanceKm: number, from: View, dir: Vec3, look: Vec3): View {
	return (sky) => {
		const start = from(sky);
		const eye = add(start.eye, scale(dir, km(distanceKm)));
		return {
			ref: start.ref,
			eye,
			look: add(eye, scale(look, km(Math.max(distanceKm, 20000)))),
			up: [0, 1, 0]
		};
	};
}

/** The way out from over Ius Chasma at `jd`: tilted from straight up toward
 *  the way to Saturn by `tiltDeg`. It is fixed in space, so the cut changes
 *  nothing in view. */
function wayOut(skyAt: (jd: number) => Sky, jd: number, tiltDeg: number): Vec3 {
	const up = skyAt(jd).localFrame(MARS, IUS.lat, IUS.lon).up;
	const across = normalize(sub(TO_SATURN, scale(up, dot(TO_SATURN, up))));
	const a = (tiltDeg * Math.PI) / 180;
	return add(scale(up, Math.cos(a)), scale(across, Math.sin(a)));
}

/** On the line from Mars to Saturn where it crosses `auFromSun` from the Sun. */
function beltPoint(auFromSun: number, widthAu: number): View {
	return (sky) => {
		const sun = sky.centre(SUN_ID);
		const mars = sub(sky.centre(MARS), sun);
		const dir = TO_SATURN;
		// |mars + dir s| = r, solved for s.
		const b = dot(mars, dir);
		const r = km(auFromSun * AU_KM);
		const s = -b + Math.sqrt(b * b - (dot(mars, mars) - r * r));
		const eye = add(mars, scale(dir, s));
		return { ref: SUN_ID, eye, look: add(eye, scale(dir, km(widthAu * AU_KM))), up: [0, 1, 0] };
	};
}

/** From afar, looking at the Sun, from Galactic longitude `l` and latitude
 *  `b`; `up` turns the view's top from the ecliptic north to the Galactic. */
function overSolarSystem(p: { l: number; b: number; au: number; up: number }): View {
	return () => {
		const eye = scale(galacticDir(p.l, p.b), km(p.au * AU_KM));
		const up = slerp([0, 1, 0], galacticDir(0, 90), p.up);
		return { ref: SUN_ID, eye, look: [0, 0, 0], up };
	};
}

/** The whole solar system from within the Galactic plane, the Milky Way
 *  lying level across the view with the Galactic north up. */
export const LEVEL = overSolarSystem({ l: 186, b: 0, au: 320, up: 1 });

/** Backing away from the Sun on the line through the Taurus clouds' core,
 *  140 pc off, still looking at the Sun and the Galactic centre. */
const behindTaurus = (pc: number) =>
	galactic({
		eye: galacticPoint(TAURUS.l, TAURUS.b, pc),
		look: galacticPoint(TAURUS.l, TAURUS.b, pc - 60)
	});

/** From {@link LEVEL} out along the plane through the Taurus clouds and up
 *  out of it, looking at the Galactic centre; it rests only at the very end. */
export function outOfTheGalaxy({ along = 8, out = 19 } = {}): Leg[] {
	return [
		{
			name: 'along the plane',
			seconds: along,
			move: travel(LEVEL, behindTaurus(95), { eased: false, rho: 1.1 })
		},
		{
			name: 'out through taurus',
			seconds: out,
			move: travel(behindTaurus(95), galactic({ eye: [-9, 0, 14], look: [8.2, 0, 0] }), {
				rho: 1.2,
				eased: [0, 1]
			})
		}
	];
}

const scenario: Scenario = {
	title: 'Tour',
	url: '/b/499?at=2026-12-11T10:00:00Z',
	shots(skyAt, options) {
		const clean = options.ui === 'clean';
		const depart = DUSK - FLIGHT_HOURS * HOUR;
		// Into the canyon in time for a whole flight of it to reach Ius as the
		// Sun touches its horizon, and out of it partway.
		const intoCanyon = DUSK - 2 * MINUTE - (CANYON_RATE * CANYON_SECONDS) / 86400;
		const outOfCanyon = intoCanyon + (CANYON_PART * CANYON_RATE * CANYON_SECONDS) / 86400;

		// The local solar time at a place on Mars.
		const hourAt = (jd: number, lon: number) => {
			const sun = skyAt(jd).subsolar(MARS).lon;
			return 12 + (((((lon - sun) % 360) + 540) % 360) - 180) / 15;
		};
		const startHour = hourAt(depart, ROVER.lon);
		const [entryLon, entryLat] = CANYON[CANYON.length - 1];
		const entryHour = hourAt(intoCanyon, entryLon);

		const rover = (p: AroundParams) => around(CURIOSITY, MARS, ROVER.lat, ROVER.lon, p);
		const roverEnd = { distanceKm: 0.014, azimuth: 95, elevation: 26, lookUpKm: 0.0012 };

		// 27 km west of the rover and 6 km up, so that the takeoff climbs at
		// about 12° rather than skimming the ground; up as the pace grows.
		const flightStart = {
			hour: startHour - 0.03,
			lat: ROVER.lat,
			altKm: 6,
			heading: 270,
			pitch: -12,
			rangeKm: 30
		};
		// Down the canyon at an even pace, heading along it.
		const canyonLat = monotone(CANYON.map(([lon, lat]) => [lon, lat] as const));
		const canyonAlt = monotone(CANYON.map(([lon, , alt]) => [lon, alt] as const));
		const canyonLon = monotone([
			[0, entryLon],
			[0.1, 294.7],
			[0.9, 280.6],
			[1, CANYON[0][0]]
		]);
		const alongCanyon = (lon: number) => {
			const lat = canyonLat(lon);
			// Over 1.5° of longitude: the trough's way, not every bend of its middle.
			const slope = (canyonLat(lon + 0.75) - canyonLat(lon - 0.75)) / 1.5;
			return (Math.atan2(-Math.cos((lat * Math.PI) / 180), -slope) * 180) / Math.PI + 360;
		};
		const canyon: Move = (t, sky) => {
			const lon = canyonLon(t);
			return ground(MARS, {
				lat: canyonLat(lon),
				lon,
				altKm: canyonAlt(lon),
				heading: alongCanyon(lon),
				// Down into it at the rim, so that the floor coming up keeps the pace.
				pitch: -14 - 8 * bump(t, 0, 0.06, 0.15) + 4 * ease(t / 0.15),
				rangeKm: 60
			})(sky);
		};
		const canyonEntry: SolarTrackParams = {
			hour: entryHour,
			lat: entryLat,
			altKm: CANYON[CANYON.length - 1][2],
			heading: alongCanyon(entryLon),
			pitch: -14,
			rangeKm: 60
		};
		const westKeys: [number, SolarTrackParams][] = [
			[0, flightStart],
			// The hour held while the clock is slow: a later hour here
			// would carry the camera east, against the way.
			[0.08, { ...flightStart, lat: -4.9, altKm: 9, pitch: -11, rangeKm: 60 }],
			[
				0.15,
				{
					hour: startHour - 0.02,
					lat: -5.0,
					altKm: 15,
					heading: 270,
					pitch: -10,
					rangeKm: 200
				}
			],
			[
				0.5,
				{
					hour: startHour + 0.9,
					lat: -5.8,
					altKm: 45,
					heading: 268,
					pitch: -12,
					rangeKm: 600
				}
			],
			[
				0.82,
				{
					hour: entryHour - 0.2,
					lat: -10.5,
					altKm: 20,
					heading: 275,
					pitch: -8,
					rangeKm: 300
				}
			],
			[1, canyonEntry]
		];
		const west = solarTrack(MARS, westKeys);
		const westLeg = 'west to the sunset';

		const underPhobos = aroundPhobos({ angle: 0, distanceKm: PHOBOS_KM, aim: 0 });
		// Out of the canyon up to Phobos ahead, on one smooth
		// curve: it leaves along the canyon, pulls up, and comes in under
		// Phobos; the view turns up to Phobos early and stays on it, so that
		// Mars is seen again only from Phobos.
		const climb: Move = (t, sky) => {
			const a = canyon(CANYON_PART, sky);
			const b = underPhobos(sky);
			const da = normalize(sub(a.look, a.eye));
			const db = normalize(sub(b.look, b.eye));
			// Close ahead and above, so that it pulls up within the first
			// seconds, started slowly so that it leaves at the canyon's pace.
			const vertical = normalize(a.eye);
			const fwd = normalize(sub(da, scale(vertical, dot(da, vertical))));
			const p1 = add(a.eye, add(scale(fwd, km(500)), scale(vertical, km(300))));
			const p2 = sub(b.eye, scale(db, km(2500)));
			const bezier = (u: number): Vec3 => {
				const v = 1 - u;
				return add(
					add(scale(a.eye, v * v * v), scale(p1, 3 * v * v * u)),
					add(scale(p2, 3 * v * u * u), scale(b.eye, u * u * u))
				);
			};
			const eye = bezier(paced(t, [0.6, 0.3]));
			const phobos = normalize(sub(sub(sky.centre(PHOBOS), sky.centre(MARS)), eye));
			const dir = slerp(slerp(da, phobos, ease(t / 0.35)), db, ease((t - 0.7) / 0.3));
			// The top turned along with the view, then round to Mars's north,
			// the Phobos shots' top.
			const top = slerp(carry(normalize(a.up), da, dir), b.up, ease((t - 0.2) / 0.8));
			const span = Math.exp(
				Math.log(length(sub(a.look, a.eye))) * (1 - t) + Math.log(length(sub(b.look, b.eye))) * t
			);
			return { ref: MARS, eye, look: add(eye, scale(dir, span)), up: top };
		};
		const beyondPhobos = aroundPhobos({ angle: 168, distanceKm: 100, aim: 1 });
		// Saturn's way is 149° from straight up over Ius, nearly through Mars:
		// out past Mars's side, the view turning once from Mars to that way,
		// so that Mars slides out of the frame before the cut.
		// Set when the clock is: the cut's date, counted back from Pan's pass.
		let cutJd = NaN;
		const atCut = () => cutJd;
		const outward = departing(400000, beyondPhobos, wayOut(skyAt, ARRIVE, 120), TO_SATURN);
		// After the cut, whose dates are years before the tour's start, held
		// where Mars was at it: the clock races Mars off at a week a second.
		const heldAfterCut = (view: View): View => {
			const held = pinned(view, skyAt, atCut);
			return (sky) => (sky.jd < ARRIVE - 365 ? held(sky) : view(sky));
		};
		const leavingPhobos = heldAfterCut(beyondPhobos);
		const away = heldAfterCut(outward);

		const legs: Leg[] = [
			{
				name: 'round the arm and the rover',
				seconds: 15,
				// Out from the name plate, turning level, on round the arm; then,
				// the centre sliding over to the rover, round the rover to its east
				// side, looking west over it.
				move: keyed(
					rover,
					[
						[0, ON_PLATE],
						[0.08, { ...ON_PLATE, distanceKm: 0.00045 }],
						[0.27, OFF_PLATE],
						[
							0.379,
							{ ...ARM, lookUpKm: 0.0012, distanceKm: 0.0026, azimuth: 262, elevation: 8, roll: 0 }
						],
						[0.541, { ...ON_ROVER, distanceKm: 0.0055, azimuth: 290, elevation: 14, roll: 0 }],
						[0.77, { ...ON_ROVER, distanceKm: 0.009, azimuth: 380, elevation: 20, roll: 0 }],
						[1, { ...roverEnd, ...ON_ROVER, azimuth: 455, roll: 0 }]
					],
					{ logKeys: ['distanceKm'] }
				)
			},
			{
				name: 'lift',
				seconds: 7,
				move: flight(rover(roverEnd), (sky) => west(0, sky), {
					easing: [0.3, 0.85],
					ahead: false
				})
			},
			{
				name: westLeg,
				seconds: 20,
				move: west
			},
			{
				name: 'down valles marineris',
				seconds: CANYON_SECONDS * CANYON_PART,
				move: (t, sky) => canyon(t * CANYON_PART, sky)
			},
			{ name: 'up to phobos', seconds: CLIMB_SECONDS, move: climb },
			{
				name: 'round phobos',
				seconds: 10,
				// Close round its night side to its sunlit one, then back enough
				// for Mars to show round it.
				move: keyed(
					aroundPhobos,
					[
						[0, { angle: 0, distanceKm: PHOBOS_KM, aim: 0 }],
						[0.55, { angle: 100, distanceKm: PHOBOS_KM + 4, aim: 0.15 }],
						[1, { angle: 168, distanceKm: 100, aim: 1 }]
					],
					{ logKeys: ['distanceKm'] }
				)
			},
			{
				name: 'away from mars',
				seconds: 6,
				// Turned from Phobos's view by 70% of the way: the cut late in
				// the leg moves Phobos, but nothing in view.
				move: flight(leavingPhobos, away, { upBy: 0.6, ahead: false, turnBy: 0.7 })
			}
		];
		// Along with Pan just above the rings, then down through the Encke gap
		// ahead of it: Pan goes by to the side in front of half-lit Saturn.
		const saturnLeg = 'past pan';
		const ringPoints = (sky: Sky): [number, Vec3][] => {
			const pole = sky.localFrame(SATURN, 90, 0).up;
			const at = sub(sky.centre(PAN), sky.centre(SATURN));
			const out = normalize(sub(at, scale(pole, dot(at, pole))));
			const way = normalize(cross(pole, out));
			const gap = add(at, add(scale(out, km(PAN_PASS.outKm)), scale(way, km(PAN_PASS.aheadKm))));
			return PAN_PASS.way.map(([t, d]) => [t, add(gap, scale(TO_SATURN, km(d)))]);
		};
		const ringEntry: View = (sky) => {
			const p = ringPoints(sky);
			return { ref: SATURN, eye: p[0][1], look: p[1][1], up: sky.localFrame(SATURN, 90, 0).up };
		};
		if (clean) {
			legs.push({
				name: 'to saturn',
				seconds: 14,
				move: flight(away, ringEntry, { easing: [0.6, 0.6], ahead: false })
			});
		} else {
			// Through the belt as it stands at the cut: the clock races there.
			const beltIn = pinned(beltPoint(2.3, 0.3), skyAt, atCut);
			const beltOut = pinned(beltPoint(3.2, 0.3), skyAt, atCut);
			legs.push(
				{
					name: 'to the belt',
					seconds: 6,
					move: flight(away, beltIn, { easing: [0.6, 0], ahead: false })
				},
				{
					name: 'main belt',
					seconds: 6,
					move: flight(beltIn, beltOut, { easing: 0 })
				},
				{
					name: 'to saturn',
					seconds: 7,
					move: flight(beltOut, ringEntry, { turn: 0.35, easing: [0, 0.6] })
				}
			);
		}

		const ring = through(SATURN, ringPoints, {
			// To the side, never back: Pan low in the frame on the rings, Saturn
			// rising beyond them.
			look: (sky) => {
				const at = sub(sky.centre(PAN), sky.centre(SATURN));
				return scale(at, 1 - km(PAN_PASS.lookKm) / length(at));
			},
			aim: (t) => {
				const { start, peak, peakAt, end, endAt } = PAN_PASS.aim;
				return t < peakAt
					? start + (peak - start) * ease(t / peakAt)
					: peak + (end - peak) * ease((t - peakAt) / (endAt - peakAt));
			},
			up: (sky) => sky.localFrame(SATURN, 90, 0).up
		});
		legs.push({ name: saturnLeg, seconds: PAN_PASS.seconds, move: ring });
		// Set when the clock is: the date the cruise to Pluto leaves.
		let leaveSaturn = NaN;
		const afterGap = frozen(
			(sky) => ring(1, sky),
			skyAt,
			() => leaveSaturn
		);

		const shoulder = (p: ChaseParams) => chase(NEW_HORIZONS, PLUTO, p);
		const nhApproach = shoulder({ backKm: 0.02, upKm: 0.005, sideKm: 0.007 });
		// Slowing at the craft's own size, not Pluto's.
		const cruise = flight(afterGap, nhApproach, { arriveKm: 0.05, easing: [0, 1], ahead: false });
		// Turned to Pluto as seen from where the camera is, so that Pluto comes
		// into the middle once and stays there as the craft comes in.
		const toPluto: Move = (t, sky) => {
			const p = cruise(t, sky);
			const a = afterGap(sky);
			const from = normalize(sub(a.look, a.eye));
			const pluto = normalize(sub(sub(sky.centre(PLUTO), sky.centre(p.ref)), p.eye));
			const dir = slerp(from, pluto, ease(t));
			return { ...p, look: add(p.eye, scale(dir, length(sub(p.look, p.eye)))) };
		};
		legs.push(
			{
				name: 'to pluto',
				seconds: 4.5,
				move: toPluto
			},
			{
				name: 'new horizons',
				seconds: NH_SECONDS,
				// Over its shoulder at Pluto: the camera swings round the craft
				// as it passes, and ends looking back.
				move: keyed(shoulder, [
					[0, { backKm: 0.02, upKm: 0.005, sideKm: 0.007 }],
					[0.5, { backKm: 0.016, upKm: 0.004, sideKm: 0.006 }],
					[1, { backKm: 0.022, upKm: 0.006, sideKm: 0.004 }]
				])
			}
		);
		const nhEnd = shoulder({ backKm: 0.022, upKm: 0.006, sideKm: 0.004 });

		// Out: straight back from the craft until the whole solar system is in
		// view, then round the Sun until the Milky Way lies level, then out of
		// the Galaxy.
		const BACK_AU = 150;
		// From where the way out ends, read once New Horizons is in.
		const roundTheSun = (sky: Sky): Move => {
			const outward = galacticOf(sub(sky.centre(NEW_HORIZONS), sky.centre(SUN_ID)));
			return keyed(
				overSolarSystem,
				[
					[0, { l: outward.l, b: outward.b, au: BACK_AU, up: 0 }],
					[1, { l: 186, b: 0, au: 320, up: 1 }]
				],
				{ logKeys: ['au'] }
			);
		};
		let round: Move | null = null;
		legs.push(
			{
				name: 'zoom out',
				seconds: 9,
				move: travel(nhEnd, pulledBack(BACK_AU), { eased: false, rho: 1.3 })
			},
			{
				name: 'level with the galaxy',
				seconds: 11,
				move: (t, sky) => (round ??= roundTheSun(sky))(t, sky)
			},
			...outOfTheGalaxy()
		);

		const tour = chain(legs, 2);
		const x = (name: string) => tour.startOf(name);

		// The clock, piece by piece, in seconds of video.
		const westStart = x(westLeg);
		const canyonStart = x('down valles marineris');
		const phobosStart = x('up to phobos');
		const roundStart = x('round phobos');
		const awayStart = x('away from mars');
		const cutAt = awayStart + 4.6;
		const FADE_FROM = 2.4;
		const ringStart = x(saturnLeg);
		const plutoStart = x('to pluto');
		const nhStart = x('new horizons');
		const outStart = x('zoom out');
		const end = tour.seconds;
		const panBefore = (PAN_PASS.passAt * PAN_PASS.seconds * RING_RATE) / 86400;
		// The rings' slow clock runs a second into the cruise, through the seam.
		const panAfter = ((1 - PAN_PASS.passAt) * PAN_PASS.seconds * RING_RATE + RING_RATE) / 86400;
		const nhBefore = (0.45 * NH_SECONDS * PLUTO_RATE) / 86400;
		const nhAfter = (0.55 * NH_SECONDS * PLUTO_RATE) / 86400;
		// The cruise's last seconds slow from half an hour a second to the
		// flyby's rate.
		const NH_SETTLE = 2.5;
		const SETTLE_RATE = 1800;
		const settleJd = NH_CLOSEST - nhBefore - daysOver(SETTLE_RATE, PLUTO_RATE, NH_SETTLE);
		// From the cut at `BELT_RATE` through the main belt, then slowing into
		// the rings: the cut's date is what that leaves before Pan's pass.
		const afterCut = (): Piece[] => {
			const ringJd = PAN_PASS.at - panBefore;
			const outX = clean ? cutAt : x('to saturn');
			const outJd = ringJd - daysOver(BELT_RATE, RING_RATE, ringStart - outX);
			cutJd = outJd - daysOver(BELT_RATE, BELT_RATE, outX - cutAt);
			const slowing = {
				x0: outX,
				x1: ringStart,
				jd0: outJd,
				jd1: ringJd,
				r0: BELT_RATE,
				r1: RING_RATE
			};
			if (clean) return [slowing];
			return [
				{ x0: cutAt, x1: outX, jd0: cutJd, jd1: outJd, r0: BELT_RATE, r1: BELT_RATE },
				slowing
			];
		};
		const pieces: Piece[] = [
			{ x0: 0, x1: westStart, jd0: depart - 4 * MINUTE, jd1: depart, r0: 8, r1: 60 },
			{ x0: westStart, x1: canyonStart, jd0: depart, jd1: intoCanyon, r0: 60, r1: CANYON_RATE },
			{
				x0: canyonStart,
				x1: phobosStart,
				jd0: intoCanyon,
				jd1: outOfCanyon,
				r0: CANYON_RATE,
				r1: CANYON_RATE
			},
			// The climb keeps the canyon's pace, slowing to the round's.
			{
				x0: phobosStart,
				x1: roundStart,
				jd0: outOfCanyon,
				jd1: ARRIVE,
				r0: CANYON_RATE,
				r1: 60
			},
			{
				x0: roundStart,
				x1: cutAt,
				jd0: ARRIVE,
				jd1: ARRIVE + 20 * MINUTE,
				r0: 60,
				r1: 120
			},
			...afterCut(),
			{
				x0: ringStart,
				x1: plutoStart + 1,
				jd0: PAN_PASS.at - panBefore,
				jd1: PAN_PASS.at + panAfter,
				r0: RING_RATE,
				r1: RING_RATE
			},
			{
				x0: plutoStart + 1,
				x1: nhStart - NH_SETTLE,
				jd0: PAN_PASS.at + panAfter,
				jd1: settleJd,
				r0: RING_RATE,
				r1: SETTLE_RATE
			},
			// The last seconds of the way in slowing to the flyby's own rate: in
			// the hour before it Pluto's way from the craft swings by 40°, which
			// must not pass in a blink as the camera comes in.
			{
				x0: nhStart - NH_SETTLE,
				x1: nhStart,
				jd0: settleJd,
				jd1: NH_CLOSEST - nhBefore,
				r0: SETTLE_RATE,
				r1: PLUTO_RATE
			},
			{
				x0: nhStart,
				x1: outStart,
				jd0: NH_CLOSEST - nhBefore,
				jd1: NH_CLOSEST + nhAfter,
				r0: PLUTO_RATE,
				r1: PLUTO_RATE
			},
			{
				x0: outStart,
				x1: end + 1,
				jd0: NH_CLOSEST + nhAfter,
				jd1: NH_CLOSEST + nhAfter + 90,
				r0: PLUTO_RATE,
				r1: 3 * 86400
			}
		];
		const clock = pieceClock(pieces);
		leaveSaturn = clock(plutoStart);

		const quiet: MapLayerId[] = clean
			? ['orbits', 'halos', 'spacecraft', 'satellites', 'debris']
			: [];
		const onMars: MapLayerId[] = clean ? quiet : ['orbits'];
		const hide = (s: number): MapLayerId[] => (s < phobosStart ? onMars : quiet);
		// Labels, orbit lines and small bodies follow the bodies through the
		// cut, so they fade out as Mars leaves the frame, before far ones come
		// in, and back in after it.
		const labels = (s: number) =>
			s < cutAt ? ease((awayStart + FADE_FROM - s) / 1.5) : ease((s - cutAt) / 1.5);

		return [
			{
				name: 'tour',
				seconds: tour.seconds,
				label: (t) => tour.legAt(t * tour.seconds),
				jd: (t) => clock(t * tour.seconds),
				focus: (t) => {
					const s = t * tour.seconds;
					if (s < x('lift') + 3) return CURIOSITY;
					if (s < phobosStart + 5) return MARS;
					// The new focus at the cut itself, while labels and lines are faded
					// out: what it brings in comes in unseen, and fades in after. Pan,
					// not Saturn, so that its shape model is in for the pass.
					if (s < cutAt) return PHOBOS;
					if (s < nhStart - 2) return PAN;
					if (s < outStart + 6) return NEW_HORIZONS;
					return SUN_ID;
				},
				hide: (t) => hide(t * tour.seconds),
				// A longer lens for the flyby, so Pluto reads at New Horizons' real distance.
				fov: (t) => {
					const s = t * tour.seconds;
					// A little longer past Pan, so that it reads against Saturn.
					const pass = Math.min(
						ease((s - ringStart - 0.15 * PAN_PASS.seconds) / 2),
						ease((ringStart + 0.85 * PAN_PASS.seconds - s) / 2)
					);
					return (
						60 -
						PAN_PASS.lens * pass -
						22 * Math.min(ease((s - nhStart + 3) / 3), ease((outStart + 4 - s) / 4))
					);
				},
				labels: (t) => labels(t * tour.seconds),
				overlays: (t) => labels(t * tour.seconds),
				pose: (t, sky): ScenePose => tour.pose(t * tour.seconds, sky)
			}
		];
	}
};

export default scenario;
