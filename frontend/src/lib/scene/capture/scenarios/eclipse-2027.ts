/**
 * The total eclipse of 2 August 2027, the century's longest: the Sun put out
 * over the Earth's limb a little before the Moon's shadow touches down, then
 * the shadow across Spain, North Africa, Egypt and Arabia.
 */

import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { pieceClock } from '../clock';
import { keyed, travel } from '../moves';
import { add, dot, length, monotone, normalize, scale, sub } from '../path';
import type { Scenario, View } from '../scenario';
import { firstWhen, jdOf, type Sky } from '../sky';
import { chain } from '../timeline';

const SUN = 'naif-10';
const EARTH = 'naif-399';
const MOON = 'naif-301';

const RAD = Math.PI / 180;
const km = kmToScene;
const MINUTE = 1 / 1440;
const SECOND = 1 / 86400;
const SUN_RADIUS_KM = 696000;

/** How high over the Earth the shadow's axis passes when it crosses the
 *  camera, and how high the Sun then stands over the limb from there. */
const AXIS_ALT_KM = 300;
const SUN_OVER_LIMB = 3;
/** Greatest duration, near Luxor (6 min 23 s). */
const GREATEST = jdOf('2027-08-02T10:07:00Z');

/** The line of the Moon's shadow: its way, the point of it nearest the
 *  Earth's centre (from that centre), and how far that is. */
function axis(sky: Sky) {
	const moon = sky.centre(MOON);
	const way = normalize(sub(moon, sky.centre(SUN)));
	const v = sub(sky.centre(EARTH), moon);
	const nearest = sub(scale(way, dot(v, way)), v);
	return { way, nearest, km: length(nearest) / km(1) };
}

/** Radius of the umbra where it meets the Earth, in km. */
function umbraKm(sky: Sky): number {
	const rm = sky.radiusKm(MOON);
	const sunMoon = length(sub(sky.centre(MOON), sky.centre(SUN))) / km(1);
	const moonEarth = length(sub(sky.centre(EARTH), sky.centre(MOON))) / km(1);
	return rm - ((moonEarth - sky.radiusKm(EARTH)) * (SUN_RADIUS_KM - rm)) / sunMoon;
}

/** The Sun's angle over the Earth's limb seen from `eye` (from the Earth's
 *  centre), with the Sun along `-way`. */
function sunOverLimb(eye: Vec3, way: Vec3, earthKm: number): number {
	const r = length(eye);
	const dip = Math.acos(km(earthKm) / r) / RAD;
	return dip - Math.asin(dot(way, normalize(eye))) / RAD;
}

interface OverParams {
	lat: number;
	lon: number;
	altKm: number;
	aimLat: number;
	aimLon: number;
}

/** Over the Earth, turning with it, looking at a place on it, north up. */
const over =
	(p: OverParams): View =>
	(sky) => {
		const r = sky.radiusKm(EARTH);
		const eye = scale(sky.localFrame(EARTH, p.lat, p.lon).up, km(r + p.altKm));
		const look = scale(sky.localFrame(EARTH, p.aimLat, p.aimLon).up, km(r));
		return { ref: EARTH, eye, look, up: sky.localFrame(EARTH, 90, 0).up };
	};

const scenario: Scenario = {
	title: 'Eclipse of 2 August 2027',
	url: '/b/399?at=2027-08-02T08:00:00Z',
	// The clouds the clock shows over most of the shadow's way.
	cloudsAt: GREATEST,
	shots: (skyAt) => {
		const R = skyAt(GREATEST).radiusKm(EARTH);
		// The camera stands on the shadow's axis where it passes AXIS_ALT_KM
		// over the morning limb, out past it over the night side, so far that
		// the Sun stands SUN_OVER_LIMB over the limb.
		const crossing = firstWhen(
			skyAt,
			jdOf('2027-08-02T08:00:00Z'),
			(s) => axis(s).km < R + AXIS_ALT_KM,
			{
				stepDays: MINUTE
			}
		);
		const touch = firstWhen(skyAt, crossing, (s) => axis(s).km < R + umbraKm(s), {
			stepDays: 10 * SECOND
		});
		const leaves = firstWhen(skyAt, GREATEST, (s) => axis(s).km > R + umbraKm(s), {
			stepDays: MINUTE
		});
		const at = axis(skyAt(crossing));
		const eyeAt = (s: number) => add(at.nearest, scale(at.way, km(s)));
		let lo = 0;
		let hi = 20000;
		for (let k = 0; k < 50; k++) {
			const mid = (lo + hi) / 2;
			if (sunOverLimb(eyeAt(mid), at.way, R) > SUN_OVER_LIMB) lo = mid;
			else hi = mid;
		}
		const eye = eyeAt(lo);
		const vertical = normalize(eye);
		const toSun = scale(at.way, -1);
		console.info(
			`[eclipse-2027] crossing ${new Date((crossing - 2440587.5) * 864e5).toISOString()}, ` +
				`touch ${new Date((touch - 2440587.5) * 864e5).toISOString()}, ` +
				`leaves ${new Date((leaves - 2440587.5) * 864e5).toISOString()}, ` +
				`eye ${Math.round(lo)} km past the limb, ${Math.round(length(eye) / km(1) - R)} km up`
		);

		/** From the camera's place, `drop` degrees under the Sun. */
		const sunward =
			(p: { drop: number }): View =>
			() => {
				const raise = normalize(sub(vertical, scale(toSun, dot(vertical, toSun))));
				const d = p.drop * RAD;
				const dir = sub(scale(toSun, Math.cos(d)), scale(raise, Math.sin(d)));
				return { ref: EARTH, eye, look: add(eye, scale(dir, km(5000))), up: vertical };
			};
		// Over the path: from the Atlantic to Arabia, nearest Egypt at the greatest.
		const start: OverParams = { lat: 30, lon: -12, altKm: 9000, aimLat: 32, aimLon: -4 };
		const luxor: OverParams = { lat: 27, lon: 24, altKm: 5000, aimLat: 26, aimLon: 30 };
		const end: OverParams = { lat: 18, lon: 42, altKm: 8000, aimLat: 14, aimLon: 46 };

		const WIDE = { drop: 6 };
		const TIGHT = { drop: SUN_OVER_LIMB / 2 + 0.6 };
		const tour = chain(
			[
				{
					name: 'limb',
					seconds: 17,
					move: keyed(sunward, [
						[0, WIDE],
						[0.09, WIDE],
						[0.3, TIGHT],
						[1, TIGHT]
					])
				},
				{
					name: 'to the earth',
					seconds: 6,
					move: travel(sunward(TIGHT), over(start), { rho: 1.1 })
				},
				{
					name: 'the shadow',
					seconds: 22,
					move: keyed(
						over,
						[
							[0, start],
							[0.5, luxor],
							[1, end]
						],
						{ logKeys: ['altKm'] }
					)
				}
			],
			1.5
		);
		const x = (name: string) => tour.startOf(name);
		const endX = tour.seconds;

		// The partial phase seen from the camera fast, its totality slow, then
		// the shadow's way at hundreds of times, slower over Egypt.
		const firstJd = crossing - 60 * MINUTE;
		const coverAt = x('limb') + 5;
		const coverJd = crossing - 12 * MINUTE;
		const totalAt = x('limb') + 12.5;
		const totalJd = crossing - 2.5 * MINUTE;
		const nearOut = crossing + 2.5 * MINUTE;
		const turnAt = x('to the earth');
		const shadowAt = x('the shadow');
		const luxorAt = shadowAt + 11;
		const pathFrom = nearOut + 18 * MINUTE;
		const clock = pieceClock([
			{ x0: 0, x1: coverAt, jd0: firstJd, jd1: coverJd, r0: 700, r1: 150 },
			{ x0: coverAt, x1: totalAt, jd0: coverJd, jd1: totalJd, r0: 150, r1: 50 },
			{ x0: totalAt, x1: turnAt, jd0: totalJd, jd1: nearOut, r0: 50, r1: 70 },
			{ x0: turnAt, x1: shadowAt, jd0: nearOut, jd1: pathFrom, r0: 70, r1: 400 },
			{ x0: shadowAt, x1: luxorAt, jd0: pathFrom, jd1: GREATEST, r0: 400, r1: 250 },
			{
				x0: luxorAt,
				x1: endX + 1,
				jd0: GREATEST,
				jd1: leaves + 2 * MINUTE,
				r0: 250,
				r1: 900
			}
		]);

		const lensKeys: [number, number][] = [
			[0, 40],
			[x('limb') + 1.5, 40],
			[coverAt, 7],
			[turnAt - 0.5, 7],
			[turnAt + 3, 60],
			[endX, 60]
		];
		const lens = monotone(lensKeys.map(([s, f]) => [s, Math.log(f)] as const));
		const hidden: MapLayerId[] = ['orbits', 'halos', 'spacecraft', 'satellites', 'debris'];

		return [
			{
				name: 'eclipse-2027',
				seconds: endX,
				label: (t) => tour.legAt(t * endX),
				jd: (t) => clock(t * endX),
				focus: EARTH,
				hide: hidden,
				overlays: () => 0,
				fov: (t) => Math.exp(lens(t * endX)),
				pose: (t, sky) => tour.pose(t * endX, sky)
			}
		];
	}
};

export default scenario;
