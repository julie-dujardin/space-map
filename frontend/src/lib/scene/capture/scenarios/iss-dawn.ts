import { tween } from '../moves';
import type { Scenario } from '../scenario';
import { firstWhen, jdOf, shadowed } from '../sky';
import { trailing } from '../views';

const EARTH = 'naif-399';
const ISS = 'norad_satcat-25544';
const FROM = jdOf('2026-11-20T12:00:00Z');

/** Behind the International Space Station as it comes out of the Earth's
 *  shadow: an orbital sunrise, one of sixteen a day. */
const scenario: Scenario = {
	title: 'Dawn on the ISS',
	url: '/e/25544?at=2026-11-20T12:00:00Z',
	shots: (skyAt) => {
		// Into the night first, so that the next exit is a whole one.
		const night = firstWhen(skyAt, FROM, (sky) => shadowed(sky, ISS, EARTH));
		const dawn = firstWhen(skyAt, night, (sky) => !shadowed(sky, ISS, EARTH));
		const view = (p: { backKm: number; upKm: number; sideKm: number; aheadKm: number }) =>
			trailing(ISS, EARTH, p);
		return [
			{
				name: 'sunrise',
				seconds: 30,
				focus: ISS,
				hide: ['orbits', 'halos', 'debris'],
				jd: (t) => dawn - 2.5 / 1440 + t * (9 / 1440),
				pose: tween(
					view,
					{ backKm: 0.07, upKm: 0.02, sideKm: 0.03, aheadKm: 0 },
					{ backKm: 0.11, upKm: 0.03, sideKm: -0.04, aheadKm: 0 },
					{ logKeys: ['backKm'] }
				)
			}
		];
	}
};

export default scenario;
