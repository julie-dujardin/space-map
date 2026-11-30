/**
 * A chunk still to come starts where its chunk does, in TDB: a walk that
 * meets it reads from there to the date it stopped at, and a start a minute
 * late inverts that range for a date in the chunk's first minute, which
 * drops the zone from what the trail holds.
 *
 * A date before the zone's first chunk or past its last has no chunk to come:
 * the nearest one cannot answer it, and a walk that waits on it waits forever.
 *
 * The data: the synthetic Earth–Moon zone, the clock in chunk 2, chunk 3 in
 * flight; asked at 1, 30 and 60 s into chunk 3. Then the clock in chunk 0
 * and in the last chunk, each in flight; asked a day outside the zone.
 *
 * Invariants: every pending chunk returned starts at or before the date
 * asked; none is returned for a date outside the zone's chunks.
 */

import { describe, expect, it } from 'vitest';
import { FIXED, START, ZONES, utc } from '../scenarios';
import { buildChunks, chebyshevSub, tdbJdToEt } from '../synthetic';
import { FAR } from '../data-kit';
import { TrailWorld } from '../world';

const ZONE = ZONES.earthMoon;

const data = () =>
	buildChunks(
		[ZONE],
		[
			{
				zone: ZONE.name,
				id: 'probe-1001',
				fromJd: START,
				toJd: START + ZONE.chunks * ZONE.chunkDays,
				sub: (s, e) => chebyshevSub(() => [7e4, 0, 0], s, e, 1, true)
			}
		]
	);

describe('a chunk still to come', () => {
	it('starts at its chunk start', async () => {
		const world = new TrailWorld(data(), FIXED, FAR);
		world.store.hold(ZONE.name, 3);
		await world.store.load(utc(START + 2.5 * ZONE.chunkDays));
		await world.settle();
		const start = tdbJdToEt(START + 3 * ZONE.chunkDays);
		const late: string[] = [];
		for (const s of [1, 30, 60]) {
			const got = world.store.pendingAt([ZONE.name], start + s);
			expect(got.length, `chunk 3 pending ${s} s in`).toBe(1);
			if (got[0].fromEt > start + s)
				late.push(`${s} s in: starts ${(got[0].fromEt - start).toFixed(1)} s in`);
		}
		process.stdout.write(
			`[pending-bounds] chunk 3 in flight: ${late.join(', ') || 'starts at its chunk start'}\n`
		);
		expect(late).toEqual([]);
	});

	it('is none for a date outside the zone', async () => {
		const outside: string[] = [];
		for (const [idx, day] of [
			[0, -1],
			[ZONE.chunks - 1, ZONE.chunks * ZONE.chunkDays + 1]
		]) {
			const world = new TrailWorld(data(), FIXED, FAR);
			world.store.hold(ZONE.name, idx);
			const loading = world.store.load(utc(START + (idx + 0.5) * ZONE.chunkDays));
			await world.settle();
			const got = world.store.pendingAt([ZONE.name], tdbJdToEt(START + day));
			if (got.length) outside.push(`day ${day}: chunk starting at day ${idx * ZONE.chunkDays}`);
			world.store.release(ZONE.name, idx);
			await loading;
		}
		process.stdout.write(
			`[pending-bounds] outside the zone: ${outside.join(', ') || 'nothing to come'}\n`
		);
		expect(outside).toEqual([]);
	});
});
