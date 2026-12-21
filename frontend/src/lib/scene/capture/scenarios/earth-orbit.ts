/**
 * Earth orbit filling up, 1959 to now: a few hours of each 4 October
 * (Sputnik's anniversary) from the same place, cut from year to year, then
 * in 2026 the clock runs on and the camera pulls back over L2, with the L1
 * observatories beyond the Earth.
 */

import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import { daysOver, pieceClock } from '../clock';
import { still, travel } from '../moves';
import { add, cross, dot, monotone, normalize, scale, sub } from '../path';
import type { Scenario, Shot, View } from '../scenario';
import { jdOf, type Sky } from '../sky';
import { chain } from '../timeline';

const SUN = 'naif-10';
const EARTH = 'naif-399';
const JWST = 'probe-115347456';
/** What flies round the Sun–Earth L1 and L2 points in the export. */
const LAGRANGE_CRAFT = [
	JWST,
	'probe-117612544', // Euclid
	'probe-122601472', // Nancy Grace Roman
	'probe-76357632', // SOHO
	'probe-105070592', // DSCOVR
	'probe-78942208', // ACE
	'probe-74735616', // Wind
	'probe-117874688', // Aditya-L1
	'probe-120958977', // IMAP
	'probe-120958976', // SWFO-L1
	'probe-120958978' // Carruthers
];

const RAD = Math.PI / 180;
const km = kmToScene;
const HOUR = 1 / 24;

const FIRST_YEAR = 1959;
const LAST_YEAR = 2026;
/** Video seconds per year; the encode's year caption counts on it. */
const YEAR_SECONDS = 1.5;
/** The export holds no satellites at all for 1972, and only a few dozen from
 *  late August to mid October 1966: that year shows its first full week
 *  after. */
const SKIPPED = new Set([1972]);
const DAY: Record<number, string> = { 1966: '11-07' };

interface EarthParams {
	distanceKm: number;
	/** Degrees round the Earth's axis from the Sun, toward the evening side. */
	azimuth: number;
	/** Degrees above the equator. */
	elevation: number;
	/** How far above the Earth's centre, along the frame's up, the view is
	 *  centred: the GEO ring's far side above the Earth. */
	lookUpKm: number;
}

/** The Earth from a place set against the Sun and its axis, with its north
 *  up: the same picture on the same date of every year. */
const earthView =
	(p: EarthParams): View =>
	(sky) => {
		const pole = sky.localFrame(EARTH, 90, 0).up;
		const sun = normalize(sub(sky.centre(SUN), sky.centre(EARTH)));
		const s = normalize(sub(sun, scale(pole, dot(sun, pole))));
		const w = cross(pole, s);
		const a = p.azimuth * RAD;
		const e = p.elevation * RAD;
		const dir = add(
			scale(add(scale(s, Math.cos(a)), scale(w, Math.sin(a))), Math.cos(e)),
			scale(pole, Math.sin(e))
		);
		const eye = scale(dir, km(p.distanceKm));
		const right = normalize(cross(scale(dir, -1), pole));
		const up = cross(right, scale(dir, -1));
		return { ref: EARTH, eye, look: scale(up, km(p.lookUpKm)), up: pole };
	};

/** Over the Sun–Earth line from beyond L2: `backKm` out on the night side,
 *  `upKm` toward the ecliptic north and `sideKm` across, looking at the
 *  point `lookKm` out on that line. */
const overLine =
	(p: { backKm: number; upKm: number; sideKm: number; lookKm: number }): View =>
	(sky) => {
		const away = normalize(sub(sky.centre(EARTH), sky.centre(SUN)));
		const north: Vec3 = [0, 1, 0];
		const side = normalize(cross(away, north));
		const eye = add(
			add(scale(away, km(p.backKm)), scale(north, km(p.upKm))),
			scale(side, km(p.sideKm))
		);
		return { ref: EARTH, eye, look: scale(away, km(p.lookKm)), up: north };
	};

/** 0 to 1 over the second from 0. */
const smooth = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));

const num = (o: Record<string, string>, k: string, d: number) => (k in o ? Number(o[k]) : d);

const scenario: Scenario = {
	title: 'Earth orbit, 1959 to 2026',
	// Opened on the last day: the L1 and L2 craft are only loaded by a page
	// that opens after their launches.
	url: '/b/399?at=2026-10-04T10:00:00Z',
	// The export has no clouds from 4 to 11 October 2026.
	cloudsAt: jdOf('2026-10-03T12:00:00Z'),
	// Labels are off over the years, so the first few satellites show as dots.
	satelliteDots: true,
	shots(_skyAt, o) {
		const frame: EarthParams = {
			distanceKm: num(o, 'dist', 48000),
			azimuth: num(o, 'az', -50),
			elevation: num(o, 'el', 32),
			lookUpKm: num(o, 'lookUp', 6000)
		};
		const fov = num(o, 'fov', 60);
		const startHour = num(o, 'hour', 10);
		const hours = num(o, 'hours', 3);
		const first = num(o, 'from', FIRST_YEAR);
		const last = num(o, 'to', LAST_YEAR - 1);
		const hidden = (o.hide ?? 'orbits,halos,asteroids,comets')
			.split(',')
			.filter(Boolean) as MapLayerId[];
		// Each year's hours start in the day where the last year's ended, so the
		// Earth turns on across the cuts; against the Sun-fixed camera a day
		// later or earlier changes nothing else.
		const day = (y: number) => {
			let cuts = 0;
			for (let x = FIRST_YEAR; x < y; x++) if (!SKIPPED.has(x)) cuts++;
			const date = `${y}-${DAY[y] ?? '10-04'}T${String(startHour).padStart(2, '0')}:00:00Z`;
			return jdOf(date) + ((cuts * hours) % 24) * HOUR;
		};

		const shots: Shot[] = [];
		for (let y = first; y <= last; y++) {
			if (SKIPPED.has(y)) continue;
			const jd0 = day(y);
			shots.push({
				name: String(y),
				seconds: YEAR_SECONDS,
				focus: EARTH,
				jd: (t) => jd0 + t * hours * HOUR,
				pose: still(earthView(frame)),
				labels: () => 0,
				hide: hidden,
				fov
			});
		}
		if (o.final === 'no') return shots;

		// 2026: the same few hours, then on without a cut back out over L2.
		const earth = earthView(frame);
		const wide = overLine({
			backKm: num(o, 'backKm', 2.8e6),
			upKm: num(o, 'upKm', 2.3e6),
			sideKm: num(o, 'sideKm', -1.0e6),
			lookKm: num(o, 'lookKm', -3e5)
		});
		const tour = chain(
			[
				{ name: '2026', seconds: YEAR_SECONDS + 2.5, move: still(earth) },
				{ name: 'out', seconds: 8, move: travel(earth, wide, { rho: 1.2 }) },
				{ name: 'over L2', seconds: num(o, 'wideSeconds', 6), move: still(wide) }
			],
			1.5
		);
		const endX = tour.seconds;
		const leave = tour.startOf('out');
		const over = tour.startOf('over L2');
		// The clock runs on as in the years, then up to a day a second over the
		// orbits.
		const rate0 = (hours * 3600) / YEAR_SECONDS;
		const fast = num(o, 'fastRate', 86400);
		const jd0 = day(LAST_YEAR);
		const jdA = jd0 + (rate0 * leave) / 86400;
		const jdB = jdA + daysOver(rate0, fast, over - leave);
		const clock = pieceClock([
			{ x0: 0, x1: leave, jd0, jd1: jdA, r0: rate0, r1: rate0 },
			{ x0: leave, x1: over, jd0: jdA, jd1: jdB, r0: rate0, r1: fast },
			{
				x0: over,
				x1: endX + 1,
				jd0: jdB,
				jd1: jdB + daysOver(fast, fast, endX + 1 - over),
				r0: fast,
				r1: fast
			}
		]);
		// Once the Earth is small: the orbits with their halos and the names, and
		// a second on, once the satellites are a speck, the focus on JWST, which
		// draws its whole orbit (the pinned craft draw their last stretch).
		const orbitsAt = leave + num(o, 'orbitsAfter', 3);
		const focusAt = orbitsAt + 1;
		const named = (x: number) => smooth(x - orbitsAt);
		const flightHidden: MapLayerId[] = ['asteroids', 'comets'];
		const lensKeys: [number, number][] = [
			[0, fov],
			[leave, fov],
			[over, num(o, 'wideFov', 50)]
		];
		const lens = monotone(lensKeys.map(([s, f]) => [s, Math.log(f)] as const));
		shots.push({
			name: '2026',
			seconds: endX,
			label: (t) => tour.legAt(t * endX),
			jd: (t) => clock(t * endX),
			focus: (t) => (t * endX < focusAt ? EARTH : JWST),
			hide: (t) => (t * endX < orbitsAt ? [...hidden, ...flightHidden] : flightHidden),
			pinned: (t) => (t * endX < orbitsAt ? [] : LAGRANGE_CRAFT),
			labels: (t) => named(t * endX),
			fov: (t) => Math.exp(lens(t * endX)),
			pose: (t, sky: Sky) => tour.pose(t * endX, sky)
		});
		return shots;
	}
};

export default scenario;
