import { ease, lerpLog } from '../path';
import { still, travel, tween } from '../moves';
import type { Scenario, Shot } from '../scenario';
import { jdOf } from '../sky';
import { facing, groundTo } from '../views';

const SUN = 'naif-10';
const EARTH = 'naif-399';

// The umbra touched down in the Pacific at 16:39 UTC and left Canada at 19:55.
const FIRST = jdOf('2024-04-08T16:42:00Z');
// Dallas saw totality from 18:40:40 to 18:44:47.
const DALLAS = { lat: 32.78, lon: -96.8, altKm: 0.3 };
const TOTALITY = jdOf('2024-04-08T18:42:43Z');
const MINUTE = 1 / 1440;

/** The total eclipse of 8 April 2024: the Moon's shadow crossing Mexico and
 *  Texas seen from the Sun's side, a dive into it, and the Sun from Dallas. */
const scenario: Scenario = {
	title: 'Eclipse of 8 April 2024',
	url: '/b/399?at=2024-04-08T16:42:00Z',
	shots: () => {
		const hide: Shot['hide'] = ['orbits', 'halos', 'spacecraft', 'satellites', 'debris'];
		const sunward = (p: { distanceKm: number; elevation: number; swing: number }) =>
			facing(EARTH, SUN, p);
		const wide = { distanceKm: 42000, elevation: 8, swing: 12 };
		const near = { distanceKm: 24000, elevation: 22, swing: 4 };
		const dallas = groundTo(EARTH, DALLAS, SUN);
		const dive = TOTALITY - 16 * MINUTE;
		return [
			{
				name: 'the shadow',
				seconds: 20,
				focus: EARTH,
				hide,
				jd: (t) => FIRST + t * (dive - FIRST),
				pose: tween(sunward, wide, near, { logKeys: ['distanceKm'] })
			},
			{
				name: 'into the shadow',
				seconds: 12,
				focus: EARTH,
				hide,
				jd: (t) => dive + t * 12 * MINUTE,
				pose: travel(sunward(near), dallas, { rho: 1.1 })
			},
			{
				name: 'totality',
				seconds: 18,
				focus: EARTH,
				hide,
				jd: (t) => TOTALITY - 4 * MINUTE + t * 6 * MINUTE,
				// A long lens, so the Sun is more than a point.
				fov: (t) => lerpLog(60, 1.6, ease(t / 0.4)),
				pose: still(dallas)
			}
		];
	}
};

export default scenario;
