import { describe, expect, it } from 'vitest';
import type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
import {
	arrowsOf,
	bearingDeg,
	findPanorama,
	groundDistanceM,
	neighboursOf,
	panoramaAt,
	spreadBearings
} from './traverse';

const MARS_RADIUS_KM = 3389.5;

function entry(over: Partial<PanoramaEntry>): PanoramaEntry {
	return { id: 'x', time: '2021-02-20T00:00:00Z', lat: 0, lon: 0, north_offset_deg: 0, ...over };
}

describe('panoramaAt', () => {
	it('round-trips through findPanorama', () => {
		const e = entry({ id: 'a', lat: 18.444627146, lon: 77.450885729 });
		expect(findPanorama([entry({ id: 'b', lat: 1 }), e], panoramaAt(e))).toBe(e);
		expect(findPanorama([e], null)).toBeNull();
	});

	it('tells apart two mosaics of one stop', () => {
		// A stop held for days dates every mosaic from the first frame, so time
		// and place alone name several panoramas.
		const first = entry({ id: 'sol59' });
		const second = entry({ id: 'sol93' });
		expect(panoramaAt(first)).not.toBe(panoramaAt(second));
		expect(findPanorama([first, second], panoramaAt(second))).toBe(second);
	});

	it('still resolves a link written with the old time and place key', () => {
		const e = entry({ id: 'a', lat: 18.4, lon: 77.4 });
		expect(findPanorama([e], `${e.time},${e.lat},${e.lon}`)).toBe(e);
	});
});

describe('ground geometry', () => {
	it('measures a step north and its bearing', () => {
		const a = entry({ lat: 18, lon: 77 });
		const b = entry({ lat: 18.001, lon: 77 });
		expect(groundDistanceM(a, b, MARS_RADIUS_KM)).toBeCloseTo(59.16, 1);
		expect(bearingDeg(a, b)).toBeCloseTo(0, 5);
		expect(bearingDeg(b, a)).toBeCloseTo(180, 5);
	});

	it('bears east for a step in longitude', () => {
		expect(bearingDeg(entry({ lat: 0, lon: 10 }), entry({ lat: 0, lon: 11 }))).toBeCloseTo(90, 5);
	});
});

describe('neighboursOf', () => {
	it('steps only within the mission', () => {
		const c = entry({ id: 'c', mission: 'curiosity' });
		const p1 = entry({ id: 'p1', mission: 'perseverance', lat: 18, lon: 77 });
		const p2 = entry({ id: 'p2', mission: 'perseverance', lat: 18.001, lon: 77 });
		const list = [c, p1, p2];
		expect(neighboursOf(list, p1, MARS_RADIUS_KM).previous).toBeNull();
		expect(neighboursOf(list, p1, MARS_RADIUS_KM).next?.entry).toBe(p2);
		expect(neighboursOf(list, p2, MARS_RADIUS_KM).next).toBeNull();
		expect(neighboursOf(list, p2, MARS_RADIUS_KM).previous?.bearingDeg).toBeCloseTo(180, 5);
	});

	it('steps past the other mosaics of the same stop', () => {
		const before = entry({ id: 'before', mission: 'm', lat: 17.999 });
		const stop = [1, 2, 3].map((n) => entry({ id: `stop${n}`, mission: 'm', lat: 18 }));
		// Half a metre: a re-localisation of the same stop, not a drive.
		const nudged = entry({ id: 'nudged', mission: 'm', lat: 18.0000085 });
		const after = entry({ id: 'after', mission: 'm', lat: 18.001 });
		const list = [before, ...stop, nudged, after];
		const middle = neighboursOf(list, stop[1], MARS_RADIUS_KM);
		expect(middle.previous?.entry).toBe(before);
		expect(middle.next?.entry).toBe(after);
		expect(neighboursOf(list, after, MARS_RADIUS_KM).previous?.entry).toBe(nudged);
	});

	it('has no neighbour where the rest of the traverse is the same spot', () => {
		const list = [1, 2].map((n) => entry({ id: `p${n}`, mission: 'm' }));
		expect(neighboursOf(list, list[0], MARS_RADIUS_KM)).toEqual({
			previous: null,
			next: null,
			crossings: []
		});
	});
});

/** A traverse through places given in metres east and north. */
function track(...places: [id: string, east: number, north: number][]): PanoramaEntry[] {
	const deg = 180 / Math.PI / (MARS_RADIUS_KM * 1000);
	return places.map(([id, east, north]) =>
		entry({ id, mission: 'm', lon: east * deg, lat: north * deg })
	);
}

function arrowIds(entries: PanoramaEntry[], id: string): Record<string, string> {
	const at = entries.find((e) => e.id === id)!;
	return Object.fromEntries(
		arrowsOf(neighboursOf(entries, at, MARS_RADIUS_KM)).map(({ key, n }) => [key, n.entry.id])
	);
}

describe('crossings', () => {
	/** South to north through `x`, then west to east 2 m north of it. */
	const cross = track(
		['s', 0, -30],
		['x', 0, 0],
		['n', 0, 30],
		['far', -60, 60],
		['w', -40, 2],
		['e', 50, 2],
		['end', 300, 2]
	);

	it('leads both ways along the other pass, the nearer first', () => {
		expect(arrowIds(cross, 'x')).toEqual({
			previous: 's',
			next: 'n',
			'crossing-0': 'w',
			'crossing-1': 'e'
		});
	});

	it('leads back from a panorama that only another pass leads to', () => {
		expect(Object.values(arrowIds(cross, 'w'))).toContain('x');
		expect(Object.values(arrowIds(cross, 'e'))).toContain('x');
	});

	it('offers nothing past the reach', () => {
		const list = track(['s', 0, -30], ['x', 0, 0], ['n', 0, 30], ['w', -140, 0], ['e', 50, 0]);
		expect(Object.values(arrowIds(list, 'x'))).toEqual(['s', 'n', 'e']);
	});

	it('leaves out a pass that does not come through the place', () => {
		const list = track(['s', 0, -30], ['x', 0, 0], ['n', 0, 30], ['w', -40, 8], ['e', 50, 8]);
		expect(Object.keys(arrowIds(list, 'x'))).toEqual(['previous', 'next']);
	});

	it('leaves out a direction a nearer neighbour already has', () => {
		const list = track(['s', 0, -30], ['x', 0, 0], ['n', 0, 30], ['ne', 20, 50], ['sw', -40, -10]);
		// The way in from the north-east runs alongside `n`.
		expect(Object.values(arrowIds(list, 'x'))).not.toContain('ne');
	});

	it('goes on from a spur driven out and back', () => {
		const list = track(['a', -20, 0], ['x', 0, 0], ['spur', 0, 20], ['x2', 0, 0], ['b', 25, 0]);
		expect(arrowIds(list, 'x')).toEqual({ previous: 'a', next: 'spur', 'crossing-0': 'b' });
		expect(arrowIds(list, 'x2')).toEqual({ previous: 'spur', next: 'b', 'crossing-0': 'a' });
	});

	it('opens the widest panorama of a stop, and none with an unknown heading', () => {
		const list = cross.flatMap((e): PanoramaEntry[] =>
			e.id === 'w'
				? [
						{ ...e, id: 'w-strip', horizon_deg: 40 },
						{ ...e, id: 'w-full', horizon_deg: 360 },
						{ ...e, id: 'w-lost', horizon_deg: 360, orientation: 'unknown' }
					]
				: [e]
		);
		expect(arrowIds(list, 'x')['crossing-0']).toBe('w-full');
	});
});

describe('spreadBearings', () => {
	const rounded = (b: number[], gap: number) => spreadBearings(b, gap).map((x) => Math.round(x));

	it('leaves arrows that are far enough apart', () => {
		expect(rounded([350, 90, 200], 20)).toEqual([350, 90, 200]);
		expect(rounded([], 20)).toEqual([]);
		expect(rounded([42], 20)).toEqual([42]);
	});

	it('parts a pair evenly, across north too', () => {
		expect(rounded([100, 100], 20)).toEqual([90, 110]);
		expect(rounded([358, 6], 20)).toEqual([352, 12]);
		expect(rounded([6, 358], 20)).toEqual([12, 352]);
	});

	it('pushes on an arrow that the parting reaches', () => {
		expect(rounded([100, 104, 118], 20)).toEqual([87, 107, 127]);
	});
});
