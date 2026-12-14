/**
 * The tour in short, as one pull-back: from Curiosity's name plate, on one
 * straight line up past Phobos until it stands in front of Mars, and on out
 * through the solar system into the Galactic plane and out of the Milky Way.
 */

import { SUN_ID } from '#lib/constants.ts';
import { kmToScene, sceneToKm } from '#lib/math/units.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { daysOver, pieceClock } from '../clock';
import { keyed, travel } from '../moves';
import {
	add,
	carry,
	dot,
	ease,
	length,
	normalize,
	scale,
	slerp,
	sub,
	type ScenePose
} from '../path';
import type { Scenario, View } from '../scenario';
import { jdOf, type Sky } from '../sky';
import { chain, type Leg } from '../timeline';
import { around, type AroundParams } from '../views';
import { CURIOSITY, LEVEL, OFF_PLATE, ON_PLATE, PHOBOS_KM, ROVER, outOfTheGalaxy } from './tour';

const MARS = 'naif-499';
const PHOBOS = 'naif-401';

// Phobos stands 81° up over Gale crater, the afternoon Sun 43° up in the
// west, on the side the name plate faces.
const PHOBOS_HIGH = jdOf('2026-12-12T11:00:00Z');
// The climb passes Phobos this far off its sunlit side and goes on out the
// same line this far beyond it.
const BEYOND_KM = 3000;
// The climb's pace is one of scale, by the nearer of the rover and Phobos.
// It goes slower its first few hundred metres, as the rover drops away; a
// little faster in between; and slower once past Phobos, while it comes into
// view and falls away in front of Mars.
const CLIMB_SECONDS = 11.2;
const OFF_GROUND_SLOWER = 1.8;
const PAST_PHOBOS_SLOWER = 2.5;
const IN_BETWEEN_FASTER = 1.5;
// How far the climb backs away from the rover as it rises, before it goes
// straight up.
const BACK_KM = 0.04;
// Phobos's distance from the rover then, which places the slowing in time
// for the focus.
const PHOBOS_UP_KM = 6000;
// Seconds of the sky per second of video at Mars, slow enough that Phobos
// keeps its place over Gale while the camera rises.
const MARS_RATE = 20;

/** Distances along the climb by the fraction of it flown, for a climb that
 *  starts `nearKm` from what it looks at and comes `lineKm` to Phobos's
 *  side. */
function climbPace(lineKm: number, nearKm: number): (t: number) => number {
	const scaleAt = (s: number) => 1 / (1 / (s + nearKm) + 1 / Math.hypot(s - lineKm, PHOBOS_KM));
	// Even steps of log scale, then seconds over them.
	const h = 0.004;
	const ss = [0];
	while (ss[ss.length - 1] < lineKm + BEYOND_KM) {
		const s0 = ss[ss.length - 1];
		ss.push(s0 + h * scaleAt(s0 + (h * scaleAt(s0)) / 2));
	}
	const tauWhere = (test: (s: number) => boolean) => ss.findIndex(test) * h;
	const pastPhobos = tauWhere((s) => s >= lineKm) + 2;
	const offGround = tauWhere((s) => s >= 0.05);
	const lowDown = tauWhere((s) => s >= 0.2);
	const atPhobos = tauWhere((s) => s >= lineKm - 60);
	const within = (x: number) => 1 / (1 + Math.exp(-x / 0.7));
	const secs = [0];
	for (let i = 1; i < ss.length; i++) {
		const tau = (i - 0.5) * h;
		const slow = 1 + (PAST_PHOBOS_SLOWER - 1) * Math.exp(-(((tau - pastPhobos) / 1.5) ** 2));
		const fast = 1 + (IN_BETWEEN_FASTER - 1) * within(tau - offGround) * within(atPhobos - tau);
		const low = 1 + (OFF_GROUND_SLOWER - 1) * within(lowDown - tau);
		secs.push(secs[i - 1] + (h * slow * low) / fast);
	}
	const total = secs[secs.length - 1];
	return (t) => {
		const x = Math.min(Math.max(t, 0), 1) * total;
		let lo = 0;
		let hi = secs.length - 1;
		while (hi - lo > 1) {
			const mid = (lo + hi) >> 1;
			if (secs[mid] <= x) lo = mid;
			else hi = mid;
		}
		const f = (x - secs[lo]) / (secs[hi] - secs[lo] || 1);
		return ss[lo] + (ss[hi] - ss[lo]) * f;
	};
}

/** `v` between `lo` and `hi` by ratio, eased, 0 below. */
function logStep(v: number, lo: number, hi: number): number {
	return v <= lo ? 0 : ease(Math.log(v / lo) / Math.log(hi / lo));
}

/**
 * From `start` back and up, then on one straight line past Phobos,
 * `PHOBOS_KM` off its sunlit side, and on out `BEYOND_KM` beyond it. It looks
 * back all the way: at what the start looks at, then, from far enough that
 * that lies in Mars's disc, at Mars's centre.
 */
function straightPastPhobos(start: View) {
	const nominal = climbPace(PHOBOS_UP_KM, 0.0024);
	return {
		/** How far up the line the camera is by the fraction of the climb
		 *  flown, near enough to pick the focus by. */
		km: nominal,
		pose(t: number, sky: Sky): ScenePose {
			const p0 = start(sky);
			const mars = sky.centre(MARS);
			const at0 = sub(sky.centre(p0.ref), mars);
			const a = add(at0, p0.eye);
			const look0 = add(at0, p0.look);
			const phobos = sub(sky.centre(PHOBOS), mars);
			const toward = normalize(sub(phobos, a));
			const sun = normalize(sub(sky.centre(SUN_ID), sky.centre(PHOBOS)));
			const side = normalize(sub(sun, scale(toward, dot(sun, toward))));
			const by = sub(add(phobos, scale(side, kmToScene(PHOBOS_KM))), a);
			const lineKm = sceneToKm(length(by));
			const km = climbPace(lineKm, sceneToKm(length(sub(look0, a))))(t);
			const vertical = normalize(a);
			const away = sub(a, look0);
			const back = normalize(sub(away, scale(vertical, dot(away, vertical))));
			const eye = add(
				add(a, scale(normalize(by), kmToScene(km))),
				scale(back, kmToScene(BACK_KM * Math.tanh(km / BACK_KM)))
			);

			const toStart = sub(look0, eye);
			const toMars = scale(eye, -1);
			const centred = logStep(km, 1000, lineKm + BEYOND_KM);
			const dir0 = normalize(sub(look0, a));
			const dir = slerp(normalize(toStart), normalize(toMars), centred);
			const span = Math.exp(
				(1 - centred) * Math.log(length(toStart)) + centred * Math.log(length(toMars))
			);
			// The start's up turned with the look, as a camera pitching down.
			const top = carry(p0.up, dir0, dir);
			const up = normalize(sub(top, scale(dir, dot(top, dir))));
			// Measured from the nearest body, which is the precise one there.
			const toPhobos = length(sub(phobos, eye));
			const ref = km < 100 ? p0.ref : toPhobos < kmToScene(5000) ? PHOBOS : MARS;
			const off = sub(sky.centre(ref), mars);
			return { ref, eye: sub(eye, off), look: sub(add(eye, scale(dir, span)), off), up };
		}
	};
}

const scenario: Scenario = {
	title: 'Tour, short',
	url: '/b/499?at=2026-12-12T10:55:00Z',
	shots() {
		const rover = (p: AroundParams) => around(CURIOSITY, MARS, ROVER.lat, ROVER.lon, p);
		const climb = straightPastPhobos(rover(OFF_PLATE));
		const legs: Leg[] = [
			{
				name: 'off the plate',
				seconds: 3,
				// Out from the name plate, turning level.
				move: keyed(
					rover,
					[
						[0, ON_PLATE],
						[0.3, { ...ON_PLATE, distanceKm: 0.00045 }],
						[1, OFF_PLATE]
					],
					{ logKeys: ['distanceKm'] }
				)
			},
			{
				name: 'up past phobos',
				seconds: CLIMB_SECONDS,
				move: (t, sky) => climb.pose(t, sky)
			},
			{
				name: 'out of the solar system',
				seconds: 7,
				seam: 0.5,
				move: travel((sky) => climb.pose(1, sky), LEVEL, { eased: [0, 0] })
			},
			...outOfTheGalaxy({ along: 6, out: 14 })
		];
		const tour = chain(legs, 2);
		const x = (name: string) => tour.startOf(name);
		const upStart = x('up past phobos');
		const upKm = (s: number) => climb.km((s - upStart) / CLIMB_SECONDS);
		const outStart = x('out of the solar system');

		// Slow at Mars, the camera reaching Phobos as it stands highest; then
		// faster out where nothing moves to see.
		const clock = pieceClock([
			{
				x0: 0,
				x1: outStart,
				jd0: PHOBOS_HIGH - (outStart * MARS_RATE) / 86400,
				jd1: PHOBOS_HIGH,
				r0: MARS_RATE,
				r1: MARS_RATE
			},
			{
				x0: outStart,
				x1: tour.seconds + 1,
				jd0: PHOBOS_HIGH,
				jd1: PHOBOS_HIGH + daysOver(MARS_RATE, 3 * 86400, tour.seconds + 1 - outStart),
				r0: MARS_RATE,
				r1: 3 * 86400
			}
		]);
		// Orbit lines over the ground would cross the rover.
		const hide = (s: number): MapLayerId[] => (upKm(s) < 1000 ? ['orbits'] : []);

		return [
			{
				name: 'tour-short',
				seconds: tour.seconds,
				label: (t) => tour.legAt(t * tour.seconds),
				jd: (t) => clock(t * tour.seconds),
				focus: (t) => {
					const s = t * tour.seconds;
					if (upKm(s) < 2) return CURIOSITY;
					// Phobos once the ground is far below: a moon's shape model loads
					// only while it is focused.
					if (upKm(s) < PHOBOS_UP_KM - 2000) return MARS;
					if (s < outStart + 4) return PHOBOS;
					return SUN_ID;
				},
				hide: (t) => hide(t * tour.seconds),
				pose: (t, sky) => tour.pose(t * tour.seconds, sky)
			}
		];
	}
};

export default scenario;
