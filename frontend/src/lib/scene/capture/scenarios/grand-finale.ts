import { travel, tween } from '../moves';
import type { Scenario } from '../scenario';
import { jdOf } from '../sky';
import { facing, trailing } from '../views';

const SUN = 'naif-10';
const SATURN = 'naif-699';
const CASSINI = 'probe-88592384';

// Cassini's first dive between Saturn and its rings crossed the ring plane
// near 09:00 UTC on 26 April 2017; the last one ended in Saturn on 15 September.
const CROSSING = jdOf('2017-04-26T09:00:00Z');

/** Cassini's first Grand Finale dive, through the gap between Saturn's
 *  clouds and its innermost ring. */
const scenario: Scenario = {
	title: 'Grand Finale',
	url: '/b/699?at=2017-04-26T06:00:00Z',
	shots: () => {
		const behind = (p: { backKm: number; upKm: number; sideKm: number; aheadKm: number }) =>
			trailing(CASSINI, SATURN, p);
		const close = { backKm: 0.025, upKm: 0.008, sideKm: 0.012, aheadKm: 0 };
		const wideSaturn = facing(SATURN, SUN, { distanceKm: 6e5, elevation: 12, swing: 60 });
		return [
			{
				name: 'saturn',
				seconds: 8,
				focus: SATURN,
				hide: ['halos'],
				jd: (t) => CROSSING - 0.15 - (1 - t) * 0.02,
				pose: tween(
					(p: { distanceKm: number; elevation: number; swing: number }) => facing(SATURN, SUN, p),
					{ distanceKm: 9e5, elevation: 18, swing: 70 },
					{ distanceKm: 6e5, elevation: 12, swing: 60 },
					{ logKeys: ['distanceKm'] }
				)
			},
			{
				name: 'to cassini',
				seconds: 9,
				focus: CASSINI,
				hide: ['halos', 'orbits'],
				jd: (t) => CROSSING - 0.15 + t * 0.06,
				pose: travel(wideSaturn, behind(close))
			},
			{
				name: 'the dive',
				seconds: 26,
				focus: CASSINI,
				hide: ['halos', 'orbits'],
				jd: (t) => CROSSING - 0.09 + t * 0.15,
				pose: tween(
					behind,
					close,
					{ backKm: 0.04, upKm: 0.004, sideKm: -0.015, aheadKm: 0 },
					{ logKeys: ['backKm'] }
				)
			}
		];
	}
};

export default scenario;
