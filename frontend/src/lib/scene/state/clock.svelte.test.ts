import { describe, it, expect, vi } from 'vitest';
import { FIRST_DATE_JD, LAST_DATE_JD } from '#lib/time/jd.ts';
import { SimClock } from './clock.svelte';

const BASE = 2460000;

/** True when `promise` resolves before the next timer task. */
async function settled(promise: Promise<void>): Promise<boolean> {
	let done = false;
	void promise.then(() => (done = true));
	await new Promise((resolve) => setTimeout(resolve, 0));
	return done;
}

describe('SimClock.jumpTo', () => {
	it('resolves when a frame shows the date of the jump', async () => {
		const clock = new SimClock(BASE);
		const jump = clock.jumpTo(BASE + 10);
		expect(await settled(jump)).toBe(false);
		clock.placed(clock.jumps);
		expect(await settled(jump)).toBe(true);
	});

	it('resolves the jumps before the one a frame shows, and not the ones after', async () => {
		const clock = new SimClock(BASE);
		const first = clock.jumpTo(BASE + 10);
		const firstJumps = clock.jumps;
		const second = clock.setDate(new Date('2035-06-01T00:00:00Z'));
		clock.placed(firstJumps);
		expect(await settled(first)).toBe(true);
		expect(await settled(second)).toBe(false);
		clock.placed(clock.jumps);
		expect(await settled(second)).toBe(true);
	});
});

describe('SimClock past the range of Date', () => {
	it('holds every date a Date holds, and asks for the same one', () => {
		const clock = new SimClock(BASE);
		clock.setJD(BASE + 1e6);
		expect(clock.jd).toBe(BASE + 1e6);
		expect(clock.askedJd).toBe(BASE + 1e6);
		clock.sweepTo(BASE - 5);
		expect(clock.askedJd).toBe(clock.jd);
	});

	it('stops at the last date a Date holds, and keeps the date asked for', () => {
		const clock = new SimClock(BASE);
		const far = LAST_DATE_JD + 3e8;
		clock.setJD(far);
		expect(clock.jd).toBe(LAST_DATE_JD);
		expect(clock.askedJd).toBe(far);
		expect(Number.isFinite(clock.date.getTime())).toBe(true);
		clock.sweepTo(FIRST_DATE_JD - 1);
		expect(clock.jd).toBe(FIRST_DATE_JD);
		expect(Number.isFinite(clock.date.getTime())).toBe(true);
	});

	it('pauses a running clock at the end of the range', () => {
		const clock = new SimClock(LAST_DATE_JD - 1);
		clock.setTimeScale(86400 * 10);
		clock.tick(performance.now() + 1000);
		expect(clock.jd).toBe(LAST_DATE_JD);
		expect(clock.askedJd).toBe(LAST_DATE_JD);
		expect(clock.playing).toBe(false);
	});

	it('keeps the date asked for when played on past the range', () => {
		const clock = new SimClock(BASE);
		const far = LAST_DATE_JD + 3e8;
		clock.setJD(far);
		clock.setTimeScale(86400 * 365);
		clock.tick(performance.now() + 1000);
		expect(clock.askedJd).toBe(far);
		expect(clock.jd).toBe(LAST_DATE_JD);
		expect(clock.playing).toBe(false);
		// The clock did not move: a trip that leaves "now" keeps its date.
		expect(clock.settledJd).toBe(BASE);
	});

	it('runs back toward the range from past its last date', () => {
		const clock = new SimClock(BASE);
		clock.setJD(LAST_DATE_JD + 1000);
		clock.toggleDirection();
		clock.setTimeScale(86400 * 30);
		clock.tick(performance.now() + 1000);
		expect(clock.askedJd).toBeCloseTo(LAST_DATE_JD + 970, 1);
		expect(clock.jd).toBe(LAST_DATE_JD);
		expect(clock.playing).toBe(true);
	});

	it('runs forward toward the range from before its first date', () => {
		const clock = new SimClock(BASE);
		clock.setJD(FIRST_DATE_JD - 1000);
		clock.setTimeScale(86400 * 30);
		clock.tick(performance.now() + 1000);
		expect(clock.askedJd).toBeCloseTo(FIRST_DATE_JD - 970, 1);
		expect(clock.jd).toBe(FIRST_DATE_JD);
		expect(clock.playing).toBe(true);
	});

	it('runs back into the range from the date asked for', () => {
		const clock = new SimClock(BASE);
		clock.setJD(LAST_DATE_JD + 10);
		clock.toggleDirection();
		clock.setTimeScale(86400 * 30);
		clock.tick(performance.now() + 1000);
		expect(clock.askedJd).toBeCloseTo(LAST_DATE_JD - 20, 1);
		expect(clock.jd).toBe(clock.askedJd);
		expect(clock.playing).toBe(true);
	});
});

describe('SimClock.hold', () => {
	it('pauses, and leaves the settled date where it was', () => {
		const clock = new SimClock(BASE);
		clock.hold();
		clock.sweepTo(BASE + 40);
		expect(clock.playing).toBe(false);
		expect(clock.settledJd).toBe(BASE);
		clock.pause();
		expect(clock.settledJd).toBe(BASE + 40);
	});
});

describe('SimClock within bounds', () => {
	const FIRST = BASE - 1000;
	const LAST = BASE + 1000;

	function bounded(at: number, wall: [number, number] = [FIRST, LAST]) {
		const clock = new SimClock(at);
		const onEdge = vi.fn();
		clock.setBounds({ range: [FIRST, LAST], wall, onEdge });
		return { clock, onEdge };
	}

	/** Run the clock `days` on, in one step. */
	function run(clock: SimClock, days: number): void {
		if (days < 0 !== clock.direction < 0) clock.toggleDirection();
		clock.setTimeScale(86400);
		clock.play();
		clock.tick(performance.now() + Math.abs(days) * 1000);
	}

	it.each([
		['last', LAST, 5],
		['first', FIRST, -5]
	])('stops a run on the %s date, holds there, and runs back', (_, edge, days) => {
		const { clock, onEdge } = bounded(edge - days / 5);
		run(clock, days);
		expect(clock.jd).toBe(edge);
		expect(clock.playing).toBe(false);
		expect(onEdge).toHaveBeenLastCalledWith(edge);

		run(clock, days);
		expect(clock.jd).toBe(edge);
		expect(clock.playing).toBe(false);

		run(clock, -days);
		expect(clock.jd).toBeCloseTo(edge - days, 1);
		expect(clock.playing).toBe(true);
	});

	it('lands a seek on the edge, tells the date asked for, and pauses a run toward it', () => {
		const { clock, onEdge } = bounded(BASE);
		void clock.jumpTo(LAST + 5e5);
		expect(clock.jd).toBe(LAST);
		expect(clock.askedJd).toBe(LAST);
		expect(clock.playing).toBe(false);
		expect(onEdge).toHaveBeenCalledExactlyOnceWith(LAST, LAST + 5e5);
	});

	it('lets a run away from the edge play on after a seek past it', () => {
		const { clock } = bounded(BASE);
		void clock.jumpTo(FIRST - 10);
		expect(clock.jd).toBe(FIRST);
		expect(clock.playing).toBe(true);
	});

	it('stops a run at the wall, and lets a seek or a second run cross it', () => {
		const { clock, onEdge } = bounded(BASE, [BASE - 10, BASE + 10]);
		run(clock, 20);
		expect(clock.jd).toBe(BASE + 10);
		expect(onEdge).toHaveBeenCalledTimes(1);
		run(clock, 20);
		expect(clock.jd).toBeCloseTo(BASE + 30, 1);
		clock.setJD(BASE - 50);
		expect(clock.jd).toBe(BASE - 50);
		expect(onEdge).toHaveBeenCalledTimes(1);
	});

	it('jumps to the edge when the bounds close in on it, and does not spring back', () => {
		const clock = new SimClock(LAST + 5e5);
		const onEdge = vi.fn();
		const open: [number, number] = [-Infinity, Infinity];
		clock.setBounds({ range: [FIRST, LAST], wall: [FIRST, LAST], onEdge });
		expect(clock.jd).toBe(LAST);
		expect(clock.jumps).toBe(1);
		expect(onEdge).toHaveBeenCalledExactlyOnceWith(LAST, LAST + 5e5);
		clock.setBounds({ range: open, wall: open, onEdge });
		expect(clock.jd).toBe(LAST);
	});

	it('leaves a live clock inside the bounds live', () => {
		const clock = new SimClock(BASE, true);
		clock.setBounds({ range: [FIRST, LAST], wall: [FIRST, LAST], onEdge: vi.fn() });
		clock.tick(performance.now() + 1000);
		expect(clock.live).toBe(true);
		expect(clock.playing).toBe(true);
	});
});
