/**
 * What a scenario is: shots, each a run of dates and camera poses over a
 * number of seconds, and what the map shows meanwhile.
 */

import type { MapLayerId } from '#lib/scene/layers.ts';
import type { ScenePose } from './path';
import type { Sky } from './sky';

/** A pose at fraction `t` of a shot or leg. */
export type Move = (t: number, sky: Sky) => ScenePose;
/** A pose that depends only on the date. */
export type View = (sky: Sky) => ScenePose;

export interface Shot {
	name: string;
	/** What the logs call the part of the shot at fraction t. */
	label?: (t: number) => string;
	seconds: number;
	/** The body the map focuses, so that it and its system draw in detail. */
	focus: string | ((t: number) => string);
	jd: (t: number) => number;
	pose: Move;
	/** How much of the map's labels show, 0 to 1, at fraction t. */
	labels?: (t: number) => number;
	/** How much of the orbit lines and small bodies' dots shows, 0 to 1, at
	 *  fraction t. */
	overlays?: (t: number) => number;
	/** The camera's vertical field of view in degrees, 60 when left out. */
	fov?: number | ((t: number) => number);
	/** Map layers left out of the shot, or at fraction t of it; every other
	 *  one shows. A layer comes and goes at once, so a change is best made
	 *  where it is small on screen. */
	hide?: MapLayerId[] | ((t: number) => MapLayerId[]);
	/** Bodies kept in sight at every scale at fraction t: a dot of a point
	 *  cloud is built as a body while pinned, and draws its orbit. */
	pinned?: (t: number) => string[];
}

export interface Scenario {
	title: string;
	/** The app page the recording opens on, its date in `?at=`. */
	url: string;
	/** The date (JD) whose clouds the Earth wears all through; left out,
	 *  they follow the clock. */
	cloudsAt?: number;
	/** Earth satellites stay dots however few: the app otherwise builds the
	 *  members of a group under 50 as bodies, seen only by their labels. */
	satelliteDots?: boolean;
	/** The shots, given a way to read the sky at any date so that a scenario
	 *  can time a shot by where the Sun stands. */
	shots(skyAt: (jd: number) => Sky, options: Record<string, string>): Shot[] | Promise<Shot[]>;
}
