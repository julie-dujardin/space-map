import { ease, lerpLog } from '../path';
import { blend, keyed } from '../moves';
import type { Move, Scenario } from '../scenario';
import { jdOf } from '../sky';
import { ground, groundTo } from '../views';

const MOON = 'naif-301';
const EARTH = 'naif-399';

// Apollo 8 took "Earthrise" on its fourth orbit, at 16:40 UTC.
const START = jdOf('1968-12-24T16:25:00Z');

type Pass = {
	lat: number;
	lon: number;
	altKm: number;
	heading: number;
	pitch: number;
	rangeKm: number;
	/** How far under the Earth the turned view looks, to keep the horizon in. */
	dropDeg: number;
};

/** Low over the Moon's far side, westward toward the near side, as Apollo 8
 *  was when the crew saw the Earth come up. From 110 km the horizon lies 20°
 *  under level, so the Earth clears it near 110° of longitude. As it does the
 *  view turns to it and narrows to the 250 mm lens of the photograph. */
const scenario: Scenario = {
	title: 'Earthrise',
	url: '/b/301?at=1968-12-24T16:25:00Z',
	shots: () => {
		const pass: [number, Pass][] = [
			[0, { lat: 9, lon: 132, altKm: 110, heading: 268, pitch: -24, rangeKm: 900, dropDeg: 2 }],
			[0.5, { lat: 10, lon: 116, altKm: 108, heading: 270, pitch: -17, rangeKm: 900, dropDeg: 2 }],
			[1, { lat: 11, lon: 106, altKm: 106, heading: 272, pitch: -11, rangeKm: 900, dropDeg: 5.5 }]
		];
		const fly = keyed((p: Pass) => ground(MOON, p), pass);
		const place = keyed((p: Pass) => groundTo(MOON, p, EARTH), pass);
		const turn = (t: number) => ease((t - 0.4) / 0.35);
		const pose: Move = blend(fly, place, turn);
		return [
			{
				name: 'far side',
				seconds: 32,
				focus: MOON,
				hide: ['orbits', 'halos', 'spacecraft', 'satellites', 'debris'],
				jd: (t) => START + t * (20 / 1440),
				fov: (t) => lerpLog(60, 16, ease((t - 0.45) / 0.45)),
				pose
			}
		];
	}
};

export default scenario;
