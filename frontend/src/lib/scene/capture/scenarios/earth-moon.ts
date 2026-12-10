/**
 * Earth to the Moon on 6 April 2026, the day Artemis II flew round it: an
 * orbital sunrise beside the ISS, out to Orion, its "Earthset" photograph,
 * and down over the Moon to Apollo 15 at Hadley.
 */

import { kmToScene } from '#lib/math/units.ts';
import { SUN_ID } from '#lib/constants.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { pieceClock } from '../clock';
import { flight, keyed, travel } from '../moves';
import { add, cross, dot, length, monotone, normalize, scale, sub } from '../path';
import type { Scenario, View } from '../scenario';
import { firstWhen, jdOf, type Sky } from '../sky';
import { around, chase } from '../views';
import { chain } from '../timeline';

const EARTH = 'naif-399';
const MOON = 'naif-301';
const ISS = 'norad_satcat-25544';
const ORION = 'probe-121737217';
const FALCON = 'probe-39936001';

const RAD = Math.PI / 180;
const km = kmToScene;
const SECOND = 1 / 86400;

// The ISS sunrise nearest before the flyby; Orion's photograph was taken at
// 22:41 UTC (NASA art002e009288, 380 mm on a Nikon D5).
const SEARCH_FROM = jdOf('2026-04-06T21:30:00Z');
const FALCON_SITE = { lat: 26.1322, lon: 3.6339 };
/** The photograph's lens across a 16:9 frame: 5.4° wide. */
const PEEK_FOV = 3.05;

/** Body axes of `body` moving round `host`: up from the host, ahead along
 *  the motion, and to the right of it. */
function orbitFrame(sky: Sky, body: string, host: string) {
	const radial = normalize(sub(sky.centre(body), sky.centre(host)));
	const side = normalize(cross(sky.heading(body, host), radial));
	return { radial, side, ahead: cross(radial, side) };
}

/** `az` degrees from ahead toward the right and `el` up, in that frame. */
function toward(f: ReturnType<typeof orbitFrame>, az: number, el: number): Vec3 {
	const h = add(scale(f.ahead, Math.cos(az * RAD)), scale(f.side, Math.sin(az * RAD)));
	return add(scale(h, Math.cos(el * RAD)), scale(f.radial, Math.sin(el * RAD)));
}

interface PerchParams {
	/** Where the eye is from the ISS. */
	distKm: number;
	az: number;
	el: number;
	/** Where it looks, in the same frame: down by the horizon's dip plus `pitch`. */
	lookAz: number;
	pitch: number;
	roll: number;
}

/** Riding along with the ISS, looking out over the horizon. */
const perch =
	(p: PerchParams): View =>
	(sky) => {
		const f = orbitFrame(sky, ISS, EARTH);
		const eye = scale(toward(f, p.az, p.el), km(p.distKm));
		const r = length(sub(add(sky.centre(ISS), eye), sky.centre(EARTH)));
		const dip = Math.acos(km(sky.radiusKm(EARTH)) / r) / RAD;
		const dir = toward(f, p.lookAz, p.pitch - dip);
		const level = normalize(sub(f.radial, scale(dir, dot(f.radial, dir))));
		const roll = p.roll * RAD;
		const up = add(scale(level, Math.cos(roll)), scale(cross(dir, level), Math.sin(roll)));
		return { ref: ISS, eye, look: add(eye, scale(dir, km(2000))), up };
	};

/** Beside the ISS, looking at it. */
const beside =
	(p: { distKm: number; az: number; el: number }): View =>
	(sky) => {
		const f = orbitFrame(sky, ISS, EARTH);
		return {
			ref: ISS,
			eye: scale(toward(f, p.az, p.el), km(p.distKm)),
			look: [0, 0, 0],
			up: f.radial
		};
	};

/** The Sun's angle over the Earth's limb seen from `eye` (scene, from the
 *  barycentre), in degrees. */
function sunOverLimb(sky: Sky, eye: Vec3): number {
	const up = sub(eye, sky.centre(EARTH));
	const dip = Math.acos(km(sky.radiusKm(EARTH)) / length(up)) / RAD;
	const sun = normalize(sub(sky.centre(SUN_ID), eye));
	return Math.asin(dot(sun, normalize(up))) / RAD + dip;
}

/** The Sun's azimuth in the ISS's frame. */
function sunAzimuth(sky: Sky): number {
	const f = orbitFrame(sky, ISS, EARTH);
	const sun = normalize(sub(sky.centre(SUN_ID), sky.centre(ISS)));
	return Math.atan2(dot(sun, f.side), dot(sun, f.ahead)) / RAD;
}

/** From Orion, the Earth's lower edge over the Moon's limb, in degrees. */
function earthOverLimb(sky: Sky): number {
	const o = sky.centre(ORION);
	const e = sub(sky.centre(EARTH), o);
	const m = sub(sky.centre(MOON), o);
	const apart = Math.acos(dot(normalize(e), normalize(m))) / RAD;
	const moon = Math.asin(km(sky.radiusKm(MOON)) / length(m)) / RAD;
	const earth = Math.asin(km(sky.radiusKm(EARTH)) / length(e)) / RAD;
	return apart - moon - earth;
}

/**
 * Out of an Orion window at the Earth: the Earth `right` and `up` degrees
 * off the middle, and the Moon's centre at `moonAt` degrees round the frame
 * from its right, counterclockwise.
 */
const peek =
	(p: { right: number; up: number; moonAt: number }): View =>
	(sky) => {
		const o = sky.centre(ORION);
		const toEarth = normalize(sub(sky.centre(EARTH), o));
		const toMoon = normalize(sub(sky.centre(MOON), o));
		const m = normalize(sub(toMoon, scale(toEarth, dot(toMoon, toEarth))));
		const q = cross(m, toEarth);
		const a = p.moonAt * RAD;
		const right = sub(scale(m, Math.cos(a)), scale(q, Math.sin(a)));
		const up = add(scale(m, Math.sin(a)), scale(q, Math.cos(a)));
		const dir = normalize(sub(toEarth, add(scale(right, p.right * RAD), scale(up, p.up * RAD))));
		// In front of the craft, on the side the chase views keep to, so that the
		// way here from them stays clear of its arrays.
		const side = normalize(cross(toMoon, [0, 1, 0]));
		const eye = add(scale(toEarth, km(0.03)), scale(side, km(0.03)));
		return { ref: ORION, eye, look: add(eye, scale(dir, km(9000))), up };
	};

/** Unit vector to a place on the Moon, on scene axes. */
const moonUp = (sky: Sky, lat: number, lon: number) => sky.localFrame(MOON, lat, lon).up;

interface LatLon {
	lat: number;
	lon: number;
}

interface TrackParams extends LatLon {
	altKm: number;
	/** Degrees east of north that it looks. */
	heading: number;
	/** Degrees down from the local horizontal. */
	pitch: number;
}

/** Over the Moon, looking `heading` and `pitch` down, the local vertical up. */
const track =
	(p: TrackParams): View =>
	(sky) => {
		const f = sky.localFrame(MOON, p.lat, p.lon);
		const eye = scale(f.up, km(sky.radiusKm(MOON) + p.altKm));
		const h = p.heading * RAD;
		const level = add(scale(f.north, Math.cos(h)), scale(f.east, Math.sin(h)));
		const dir = sub(scale(level, Math.cos(p.pitch * RAD)), scale(f.up, Math.sin(p.pitch * RAD)));
		return { ref: MOON, eye, look: add(eye, scale(dir, km(1000))), up: f.up };
	};

/** The way east from `from` to `to`, straight on a map of latitude and
 *  longitude: where it is and where it heads a fraction `along` of it, and
 *  its length in radii. */
function eastward(from: LatLon, to: LatLon) {
	const lon0 = from.lon > to.lon ? from.lon - 360 : from.lon;
	const dLat = to.lat - from.lat;
	const dLon = to.lon - lon0;
	const at = (along: number) => {
		const lat = from.lat + dLat * along;
		const heading = Math.atan2(dLon * Math.cos(lat * RAD), dLat) / RAD;
		return { lat, lon: lon0 + dLon * along, heading };
	};
	let radii = 0;
	for (let i = 0; i < 100; i++) {
		const lat = (from.lat + (dLat * (i + 0.5)) / 100) * RAD;
		radii += (Math.hypot(dLat, dLon * Math.cos(lat)) * RAD) / 100;
	}
	return { at, radii };
}

/** Where `id` stands over the Moon: body-fixed latitude, longitude, height. */
function overMoon(sky: Sky, id: string) {
	const v = sub(sky.centre(id), sky.centre(MOON));
	const d = normalize(v);
	const lat = Math.asin(dot(d, moonUp(sky, 90, 0))) / RAD;
	const lon = Math.atan2(dot(d, moonUp(sky, 0, 90)), dot(d, moonUp(sky, 0, 0))) / RAD;
	return { lat, lon, altKm: length(v) / km(1) - sky.radiusKm(MOON) };
}

const scenario: Scenario = {
	title: 'Earth and Moon, 6 April 2026',
	url: '/e/25544?at=2026-04-06T21:30:00Z',
	shots: (skyAt, o) => {
		// The opening: 20 km off the ISS on the side away from the Sun, looking
		// over the limb where it comes up, a little left of it. The Sun's
		// azimuth is read at the sunrise, which depends on it: twice.
		const opening = (az: number): PerchParams => ({
			distKm: Number(o.dist ?? 20),
			az: az + Number(o.az ?? 168),
			el: Number(o.el ?? 4),
			lookAz: az + Number(o.look ?? -9),
			pitch: Number(o.pitch ?? 13),
			roll: 0
		});
		const riseFor = (az: number) =>
			firstWhen(
				skyAt,
				SEARCH_FROM,
				(sky) => sunOverLimb(sky, add(sky.centre(ISS), perch(opening(az))(sky).eye)) > 0,
				{ stepDays: 20 * SECOND }
			);
		let sunAz = sunAzimuth(skyAt(riseFor(sunAzimuth(skyAt(SEARCH_FROM)))));
		const rise = riseFor(sunAz);
		sunAz = sunAzimuth(skyAt(rise));
		const first = opening(sunAz);
		const sunrise = { ...first, lookAz: first.lookAz + 10, pitch: first.pitch - 18, roll: 8 };
		const sunOver = (jd: number) => {
			const sky = skyAt(jd);
			return sunOverLimb(sky, add(sky.centre(ISS), perch(first)(sky).eye));
		};
		// Degrees a second of the sky, and the clock that brings the Sun clear
		// of the air in about four seconds from the sunrise.
		const climb = (sunOver(rise + 30 * SECOND) - sunOver(rise)) / 30;
		const SUN_RATE = 2.2 / 4 / climb;
		const peekFrom = firstWhen(
			skyAt,
			jdOf('2026-04-06T22:20:00Z'),
			(sky) => earthOverLimb(sky) < 0.25,
			{ stepDays: 10 * SECOND }
		);
		const peekTo = firstWhen(skyAt, peekFrom, (sky) => earthOverLimb(sky) < -0.9, {
			stepDays: 10 * SECOND
		});
		const leave = overMoon(skyAt(peekTo), ORION);

		const shoulder = (p: { backKm: number; upKm: number; sideKm: number }) => chase(ORION, MOON, p);
		const issNear = { distKm: 0.13, az: sunAz + 230, el: 14 };
		const issLeave = { distKm: 0.11, az: sunAz + 240, el: 12 };
		const follow = { backKm: 0.065, upKm: 0.022, sideKm: 0.05 };
		const followEnd = { backKm: 0.04, upKm: 0.004, sideKm: 0.022 };
		const PEEK = { right: 1.35, up: 0.35, moonAt: 215 };
		const PEEK_END = { ...PEEK, right: 1.2 };
		const legs = [
			{
				name: 'sunrise',
				seconds: 8,
				move: keyed(perch, [
					[0, sunrise],
					[0.6, sunrise],
					[1, first]
				])
			},
			{
				name: 'to the iss',
				seconds: 9,
				move: flight(perch(first), beside(issNear), {
					arriveKm: 0.12,
					easing: [0.2, 1],
					ahead: false
				})
			},
			{
				name: 'iss',
				seconds: 5,
				move: keyed(beside, [
					[0, issNear],
					[1, issLeave]
				])
			},
			{
				name: 'to orion',
				seconds: 10,
				move: travel(beside(issLeave), shoulder(follow), { rho: 1.1 })
			},
			{
				name: 'orion',
				seconds: 14,
				move: keyed(
					shoulder,
					[
						[0, follow],
						[0.5, { backKm: 0.05, upKm: 0.012, sideKm: 0.032 }],
						[1, followEnd]
					],
					{ logKeys: ['backKm'] }
				)
			},
			{
				name: 'to the window',
				seconds: 5,
				move: flight(shoulder(followEnd), peek(PEEK), { ahead: false, easing: 0.8 })
			},
			{
				name: 'earthset',
				seconds: 12,
				move: keyed(peek, [
					[0, PEEK],
					[1, PEEK_END]
				])
			}
		];

		// Down from Orion's place to Hadley in one pass, east along the 20s of
		// latitude: from high over the far side, closing in to a low run over
		// the near side, down to the site.
		const way = eastward(leave, FALCON_SITE);
		const moonKm = skyAt(peekTo).radiusKm(MOON);
		/** `kmToGo` short of the site, as a fraction of the way. */
		const short = (kmToGo: number) => 1 - kmToGo / (way.radii * moonKm);
		/** `altKm` up, looking `extra` degrees under the horizon. */
		const low = (along: number, altKm: number, extra: number): TrackParams => ({
			...way.at(along),
			altKm,
			pitch: Math.acos(moonKm / (moonKm + altKm)) / RAD + extra
		});
		const passKeys: [number, TrackParams][] = [
			[0, { ...way.at(0), altKm: leave.altKm, pitch: 87 }],
			[0.1, low(0.12, 3000, 20)],
			[0.22, low(0.36, 1000, 14)],
			[0.4, low(0.62, 220, 11)],
			[0.62, low(short(450), 90, 10)],
			[0.82, low(short(110), 35, 10)],
			// Hadley ahead and below.
			[1, { ...way.at(short(25)), altKm: 12, pitch: 25 }]
		];
		const passEnd = passKeys[passKeys.length - 1][1];
		const site = (p: { distanceKm: number; azimuth: number; elevation: number }) =>
			around(FALCON, MOON, FALCON_SITE.lat, FALCON_SITE.lon, p);
		const siteFar = { distanceKm: 6, azimuth: 345, elevation: 30 };
		const siteNear = { distanceKm: 0.035, azimuth: 345, elevation: 10 };
		legs.push(
			{
				name: 'out of the window',
				seconds: 4,
				move: flight(peek(PEEK_END), track(passKeys[0][1]), { ahead: false, easing: 0.8 })
			},
			{
				name: 'over the moon',
				seconds: 40,
				move: keyed(track, passKeys, { logKeys: ['altKm'] })
			},
			{
				name: 'to hadley',
				seconds: 7,
				move: flight(track(passEnd), site(siteFar), { ahead: false, easing: [0.3, 1] })
			},
			{
				name: 'falcon',
				seconds: 11,
				move: keyed(
					site,
					[
						[0, siteFar],
						[0.85, siteNear],
						[1, siteNear]
					],
					{ logKeys: ['distanceKm'] }
				)
			}
		);
		const tour = chain(legs, 2);
		const x = (name: string) => tour.startOf(name);
		const end = tour.seconds;

		// The clock: the Sun's rate through the sunrise, slowing by the ISS,
		// racing out to Orion, the flyby's, the photograph's, then the Moon's.
		const startJd = rise - 1.5 * SUN_RATE * SECOND;
		const issEnd = x('to orion');
		const sunEnd = x('iss');
		const sunEndJd = startJd + sunEnd * SUN_RATE * SECOND;
		const ISS_RATE = 3;
		const issEndJd = sunEndJd + (issEnd - sunEnd) * ((SUN_RATE + ISS_RATE) / 2) * SECOND;
		const peekRate = (peekTo - peekFrom) / SECOND / (x('out of the window') - x('earthset'));
		const FOLLOW_RATE = 120;
		const windowJd =
			peekFrom - (x('earthset') - x('to the window')) * ((FOLLOW_RATE + peekRate) / 2) * SECOND;
		const followJd = windowJd - (x('to the window') - x('orion')) * FOLLOW_RATE * SECOND;
		const MOON_RATE = 40;
		const clock = pieceClock([
			{ x0: 0, x1: sunEnd, jd0: startJd, jd1: sunEndJd, r0: SUN_RATE, r1: SUN_RATE },
			{ x0: sunEnd, x1: issEnd, jd0: sunEndJd, jd1: issEndJd, r0: SUN_RATE, r1: ISS_RATE },
			{ x0: issEnd, x1: x('orion'), jd0: issEndJd, jd1: followJd, r0: ISS_RATE, r1: FOLLOW_RATE },
			{
				x0: x('orion'),
				x1: x('to the window'),
				jd0: followJd,
				jd1: windowJd,
				r0: FOLLOW_RATE,
				r1: FOLLOW_RATE
			},
			{
				x0: x('to the window'),
				x1: x('earthset'),
				jd0: windowJd,
				jd1: peekFrom,
				r0: FOLLOW_RATE,
				r1: peekRate
			},
			{
				x0: x('earthset'),
				x1: x('out of the window'),
				jd0: peekFrom,
				jd1: peekTo,
				r0: peekRate,
				r1: peekRate
			},
			{
				x0: x('out of the window'),
				x1: end + 1,
				jd0: peekTo,
				jd1: peekTo + (end + 1 - x('out of the window')) * MOON_RATE * SECOND,
				r0: peekRate,
				r1: MOON_RATE
			}
		]);

		// The photograph's lens comes in over the way to the window and goes
		// out over the descent no faster than the Moon grows, so that it
		// keeps filling the frame.
		const lensKeys: [number, number][] = [
			[0, 60],
			[x('orion') - 2, 60],
			[x('orion') + 1, 45],
			[x('to the window') + 0.5, 45],
			[x('earthset') - 0.3, PEEK_FOV],
			[x('out of the window'), PEEK_FOV],
			[x('over the moon'), 22],
			[x('over the moon') + 4, 32],
			[x('over the moon') + 8, 50],
			[x('over the moon') + 11, 60],
			[end, 60]
		];
		const lens = monotone(lensKeys.map(([s, f]) => [s, Math.log(f)] as const));
		const hidden: MapLayerId[] = ['orbits', 'halos', 'debris'];

		return [
			{
				name: 'earth-moon',
				seconds: end,
				label: (t) => tour.legAt(t * end),
				jd: (t) => clock(t * end),
				focus: (t) => {
					const s = t * end;
					if (s < x('to orion') + 4) return ISS;
					if (s < x('out of the window') + 2) return ORION;
					if (s < x('to hadley')) return MOON;
					return FALCON;
				},
				hide: hidden,
				fov: (t) => Math.exp(lens(t * end)),
				// The satellites' dots crowd the sky round the ISS and ring the
				// Earth from the Moon; their models stay.
				overlays: () => 0,
				pose: (t, sky) => tour.pose(t * end, sky)
			}
		];
	}
};

export default scenario;
