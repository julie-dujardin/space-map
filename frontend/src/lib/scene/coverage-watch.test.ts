/** How far the clock may go for each focus, alone and through navigations and trips. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import type { Notice } from './notice';
import type { SceneRenderer } from './renderer';

const FIRST = 2305447.5;
const LAST = 2670690.5;
const PROBE_END = 2461500;
const FAR = 5008300;
const NOW = 2461404;
/** The watch keeps this far off an edge. */
const INSET = 1e-6;

vi.mock('#lib/fetch/coverage.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/coverage.ts')>()),
	ephemerisSpan: () => Promise.resolve([FIRST, LAST]),
	coverageOf: (id: string) =>
		Promise.resolve(
			id.startsWith('x-')
				? [[-Infinity, Infinity]]
				: id === 'naif--31'
					? [[NOW - 100, PROBE_END]]
					: [[FIRST, LAST]]
		)
}));

import { SimClock } from './state/clock.svelte';
import { CoverageWatch } from './coverage-watch';
import { SpaceMap } from './space-map.svelte';

function body(id: string, orbitalSource?: OrbitalSource): PositionedBody {
	return { data: { id, name: id, orbitalSource, radiusKm: 1 } } as unknown as PositionedBody;
}
const EARTH = body('naif-399');
const MARS = body('naif-499');
const STAR = body('x-27424668');
const VOYAGER = body('naif--31', OrbitalSource.SPICE_PROBE);

/** Let the mocked fetches resolve. */
const fetched = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));

/** One step of the clock, `days` long. */
function step(clock: SimClock, days: number): void {
	clock.setTimeScale(86400);
	clock.tick(performance.now() + days * 1000);
}

describe('CoverageWatch', () => {
	let clock: SimClock;
	const notices = { notify: vi.fn(), dismiss: vi.fn() };
	let watch: CoverageWatch;

	beforeEach(async () => {
		vi.clearAllMocks();
		clock = new SimClock(NOW);
		watch = new CoverageWatch(clock, notices);
		watch.sync(VOYAGER, false);
		await fetched();
	});

	it('stops at the end of the ephemeris, and takes the notice back off it', () => {
		void clock.jumpTo(LAST - 1);
		watch.sync(EARTH, false);
		step(clock, 5);
		expect(clock.jd).toBe(LAST - INSET);
		expect(clock.playing).toBe(false);
		expect(notices.notify).toHaveBeenCalledExactlyOnceWith({
			topic: 'coverage-pause',
			name: 'naif-399',
			direction: 'forward',
			jd: LAST - INSET,
			asked: undefined
		});
		watch.sync(EARTH, false);
		expect(notices.dismiss).not.toHaveBeenCalled();
		clock.setJD(NOW);
		watch.sync(EARTH, false);
		expect(notices.dismiss).toHaveBeenCalledExactlyOnceWith('coverage-pause');
	});

	it('keeps the wall of a spacecraft, which a seek crosses', () => {
		watch.sync(VOYAGER, false);
		step(clock, 200);
		expect(clock.jd).toBe(PROBE_END - INSET);
		expect(notices.notify).toHaveBeenCalledTimes(1);
		clock.setJD(PROBE_END + 5000);
		watch.sync(VOYAGER, false);
		expect(clock.jd).toBe(PROBE_END + 5000);
		step(clock, 5);
		expect(clock.playing).toBe(true);
	});

	it('bounds a spacecraft by the ephemeris too', () => {
		watch.sync(VOYAGER, false);
		void clock.jumpTo(FAR);
		expect(clock.jd).toBe(LAST - INSET);
	});

	it('does not wall an object that is not a spacecraft at its own coverage', () => {
		watch.sync(EARTH, false);
		step(clock, 5000);
		expect(clock.playing).toBe(true);
	});

	it('leaves the clock free where the date does not matter', () => {
		watch.sync(STAR, true);
		void clock.jumpTo(FAR);
		watch.sync(STAR, true);
		expect(clock.jd).toBe(FAR);
		expect(notices.notify).not.toHaveBeenCalled();
	});
});

describe('the clock of a map', () => {
	const bodies = new Map([EARTH, MARS, STAR].map((b) => [b.data.id, b]));

	/** A map opened on `id`, with a renderer that only gives the focus. */
	async function opened(id: string, jd: number) {
		const map = new SpaceMap({ view: { body: id } });
		void map.clock.jumpTo(jd);
		const seen: Notice[] = [];
		map.on('notice', (notice) => seen.push(notice));
		vi.spyOn(map, 'open').mockResolvedValue();
		vi.spyOn(map.ctx, 'ready').mockResolvedValue(undefined as never);
		vi.spyOn(map.ctx, 'ensureBody').mockResolvedValue(undefined as never);
		vi.spyOn(map.ctx, 'getBody').mockImplementation((key) => bodies.get(key));
		const { beforeClock, onFocusChange } = map['callbacks']();
		map.renderer = {
			getCameraState: () => ({ distance: 1 }),
			holdDate: () => () => {},
			placeOf: () => [0, 0, 0],
			setPinnedBodies: () => {},
			focusOnBody: (key: string) => {
				onFocusChange(bodies.get(key), bodies.get(key), false);
				return 0;
			}
		} as unknown as SceneRenderer;
		const frame = (): void => beforeClock?.(map.focusedBody);
		frame();
		await fetched();
		return { map, seen, frame, pick: (b: PositionedBody) => onFocusChange(b, b, true) };
	}

	it('opens a link past the edge on the edge, paused, and says so once', async () => {
		const { map, seen, frame } = await opened('naif-399', FAR);
		const arrival = await map.goTo('naif-399');
		frame();
		expect(arrival.clockMoved).toEqual({ from: FAR, to: map.clock.jd });
		expect(map.clock.jd).toBeCloseTo(LAST, 2);
		expect(map.clock.playing).toBe(false);
		expect(seen).toEqual([]);
	});

	it('plays on from the edge when the clock runs into the ephemeris', async () => {
		const { map, frame } = await opened('x-27424668', FAR);
		frame();
		map.clock.setTimeScale(1);
		map.clock.toggleDirection();
		await map.goTo('naif-499');
		expect(map.clock.jd).toBeCloseTo(LAST, 2);
		expect(map.clock.playing).toBe(true);
	});

	it('stays at any date at a star, and comes back to the last covered one', async () => {
		const { map, seen, frame } = await opened('x-27424668', FAR);
		frame();
		await map.goTo('x-27424668');
		frame();
		expect(map.clock.jd).toBe(FAR);
		const arrival = await map.goTo('naif-499');
		frame();
		expect(arrival.clockMoved?.from).toBe(FAR);
		expect(map.clock.jd).toBeCloseTo(LAST, 2);
		expect(seen).toEqual([]);
	});

	it('goes back to the far date of a star from the Solar System', async () => {
		const { map, frame } = await opened('naif-499', NOW);
		await map.goTo('naif-499');
		frame();
		const back = map.goTo('x-27424668', { at: FAR });
		frame();
		const arrival = await back;
		frame();
		expect(arrival.clockMoved).toBeUndefined();
		expect(map.clock.jd).toBe(FAR);
	});

	it('bounds the clock when the reader clicks into the Solar System', async () => {
		const { map, seen, frame, pick } = await opened('x-27424668', FAR);
		await map.goTo('x-27424668');
		pick(EARTH);
		frame();
		expect(map.clock.jd).toBeCloseTo(LAST, 2);
		expect(seen).toMatchObject([{ topic: 'coverage-pause', name: 'naif-399', asked: FAR }]);
	});

	it('leaves a trip its dates, and bounds the clock when the trip closes', async () => {
		const { map, seen, frame } = await opened('naif-399', NOW);
		map.setTripEnds(['naif-399', 'x-27424668']);
		await map.goTo('naif-399', { clock: 'keep' });
		frame();
		map.clock.sweepTo(FAR);
		frame();
		map.clock.setJD(FAR + 10);
		frame();
		expect(map.clock.jd).toBe(FAR + 10);
		expect(seen).toEqual([]);

		map.setTripEnds([]);
		frame();
		expect(map.clock.jd).toBeCloseTo(LAST, 2);
		expect(seen).toMatchObject([{ topic: 'coverage-pause', asked: FAR + 10 }]);
	});

	it('goes back to the far date of a trip before the page sets its ends', async () => {
		const { map, frame } = await opened('naif-399', NOW);
		await map.goTo('naif-399');
		frame();
		const back = map.goTo('naif-499', { clock: 'keep', at: FAR });
		frame();
		map.setTripEnds(['x-27424668', 'naif-499']);
		await back;
		frame();
		expect(map.clock.jd).toBe(FAR);
	});
});
