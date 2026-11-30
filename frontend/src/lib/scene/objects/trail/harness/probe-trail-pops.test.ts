/**
 * Survey over the exported data: forward play, each frame settled, across
 * every date where a trail's rule hands over, with the pop invariant
 * ({@link checkPop}) and the whole-trail move invariant ({@link checkMove})
 * between every two frames, and the fade ({@link checkFade}) on every frame.
 * A trail is a function of the date, so it may only change there as fast as
 * the data under it does.
 *
 * - `POPS=escape`: every craft with Sun-frame data, read at the escape grid's
 *   step over its coverage; where its fade (the escape share) changes, played
 *   at `POP_STEP` days (default 0.5) from a step before to a step after.
 * - `POPS=lagrange`: every edge of the Lagrange envelope listed in
 *   `POP_LAGFLAG` (lines `id|name|ON|<jd> … to <jd> …`), played from 2 d
 *   before it to a chunk after it at `POP_STEP` days (default 0.25).
 * - `POPS=holes`: the end of every hole in the index (`RT_INDEX`), played over
 *   one chunk of its zone in `POP_STEPS` steps (default 120).
 *
 * A play that draws no trail checks nothing; the summary counts them. Opt-in:
 * `SPACE_MAP_PROBE_DATA` and `POPS`; `RT_PART=k/n` takes a share of the
 * probes, `RT_PROBES` a list of ids. Rows go to `RT_OUT`.
 */

import { appendFileSync, readFileSync } from 'node:fs';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { PROBE_METHOD_UNCOVERABLE } from '#lib/fetch/position/format.ts';
import type { ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import {
	DIR,
	fixedBodies,
	fmtJd,
	index,
	init,
	jdAtEt,
	nameOf,
	openFor,
	params,
	readChunk,
	zoneSystem
} from './data-kit';
import { playPops } from './pop-kit';
import type { FixedBody } from './world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const MODE = process.env.POPS;
const OUT = process.env.RT_OUT ?? '/dev/null';
const log = (s: string) => {
	appendFileSync(OUT, s + '\n');
	process.stdout.write(s + '\n');
};
const [PART, PARTS] = (process.env.RT_PART ?? '0/1').split('/').map(Number);
const ONLY = process.env.RT_PROBES?.split(',');
const BUDGET_MS = Number(process.env.POP_BUDGET_S ?? 3300) * 1000;

function probes(filter: (id: string) => boolean): string[] {
	return [...index.keys()]
		.filter((id) => (!ONLY || ONLY.includes(id)) && filter(id))
		.sort()
		.filter((_, k) => k % PARTS === PART);
}

const SUN = 'naif-10';
const INTER = 'probes/interplanetary';

describe.skipIf(!DIR || !MODE)('pops across rule changes', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 600_000);

	it(`${MODE}`, { timeout: BUDGET_MS + 300_000 }, async () => {
		const t00 = Date.now();
		let frames = 0;
		let plays = 0;
		let empty = 0;
		const pops: string[] = [];
		const moves: string[] = [];
		const fades: string[] = [];
		const record = (what: string, id: string, r: Awaited<ReturnType<typeof playPops>>) => {
			frames += r.frames;
			plays++;
			if (r.drawn === 0 || !(r.most > 0)) empty++;
			for (const p of r.pops) pops.push(`${nameOf(id)} ${id} ${what}: ${p}`);
			for (const m of r.moves) moves.push(`${nameOf(id)} ${id} ${what}: ${m}`);
			// One line a play: its first frame off the drawn ramp.
			if (r.fades.length) {
				fades.push(`${nameOf(id)} ${id} ${what}: ${r.fades.length} frames, ${r.fades[0]}`);
			}
			log(
				`${id}|${nameOf(id)}|${what}|${r.drawn} of ${r.frames} frames drawn|span ${r.least.toFixed(2)}–${r.most.toFixed(2)} d|${r.pops.length ? 'POP ' + r.pops.join(' / ') : 'ok'}${r.moves.length ? '|MOVE ' + r.moves.join(' / ') : ''}${r.fades.length ? `|FADE ${r.fades.length} frames: ${r.fades[0]}` : ''}`
			);
		};
		const late = () => Date.now() - t00 > BUDGET_MS;

		if (MODE === 'escape') {
			const step = Number(process.env.POP_STEP ?? 0.5);
			const grid = params.get(INTER)!.chunk_days / 8;
			for (const id of probes((x) => index.get(x)!.some((r) => r.frame === SUN))) {
				if (late()) break;
				const recs = index.get(id)!.filter((r) => r.frame === SUN && Number.isFinite(r.from));
				const lo = jdAtEt(Math.min(...recs.map((r) => r.from))) + 1;
				const hi = jdAtEt(Math.max(...recs.map((r) => r.to))) - 1;
				if (!(hi > lo)) continue;
				const { world } = await openFor(fixed, id, lo, null);
				const fade = () =>
					(world.bodyObjects.get(id)?.trail?.userData.probeLine as ProbeLineState | undefined)
						?.window?.fullReach ?? NaN;
				let was = fade();
				const turns: [number, number, number][] = [];
				for (let jd = lo + grid; jd < hi; jd += grid) {
					await world.settledFrame(jd);
					const now = fade();
					if (now !== was && Number.isFinite(now) && Number.isFinite(was)) {
						turns.push([jd - grid, was, now]);
					}
					was = now;
				}
				for (const [from, a, b] of turns) {
					if (late()) break;
					const r = await playPops(world, id, from - grid, from + 2 * grid, step);
					record(`fade ${a} → ${b} near ${fmtJd(from)}`, id, r);
				}
			}
		} else if (MODE === 'lagrange') {
			const step = Number(process.env.POP_STEP ?? 0.25);
			const edges = new Map<string, number[]>();
			for (const line of readFileSync(process.env.POP_LAGFLAG!, 'utf8').split('\n')) {
				const m = /^(probe-\d+)\|[^|]*\|ON\|([\d.]+) \S+ to ([\d.]+)/.exec(line);
				if (!m) continue;
				const list = edges.get(m[1]) ?? [];
				list.push(Number(m[2]), Number(m[3]));
				edges.set(m[1], list);
			}
			const chunk = params.get('probes/earth-moon')!.chunk_days;
			for (const id of probes((x) => edges.has(x))) {
				for (const edge of edges.get(id)!) {
					if (late()) break;
					let world;
					try {
						world = (await openFor(fixed, id, edge - 2, 'naif-3')).world;
					} catch {
						continue;
					}
					const r = await playPops(world, id, edge - 2, edge + chunk, step);
					record(`envelope edge ${fmtJd(edge)}`, id, r);
				}
			}
		} else if (MODE === 'holes') {
			const steps = Number(process.env.POP_STEPS ?? 120);
			for (const id of probes(() => true)) {
				if (late()) break;
				const recs = index.get(id)!.filter((r) => Number.isFinite(r.from));
				/** Hole ends: [ET, zone]. */
				const ends: [number, string][] = [];
				const groups = new Map<string, typeof recs>();
				for (const r of recs) {
					const key = `${r.zone}|${r.frame}`;
					groups.set(key, [...(groups.get(key) ?? []), r]);
				}
				for (const list of groups.values()) {
					list.sort((a, b) => a.from - b.from);
					for (let k = 1; k < list.length; k++) {
						if (list[k].from - list[k - 1].to > 60) ends.push([list[k].from, list[k].zone]);
					}
					for (const r of list) {
						if (r.unc === 0) continue;
						const probe = readChunk(r.zone, r.idx)?.probes[r.row];
						if (!probe) continue;
						for (let i = 1; i < probe.subChunks.length; i++) {
							const was = probe.subChunks[i - 1].method === PROBE_METHOD_UNCOVERABLE;
							const now = probe.subChunks[i].method === PROBE_METHOD_UNCOVERABLE;
							if (was && !now) ends.push([probe.subStartEt[i], r.zone]);
						}
					}
				}
				for (const [et, zone] of ends) {
					if (late()) break;
					const days = params.get(zone)!.chunk_days;
					const from = jdAtEt(et) + 20 / 86400;
					let world;
					try {
						world = (await openFor(fixed, id, from, zoneSystem(zone))).world;
					} catch {
						continue;
					}
					const r = await playPops(world, id, from, from + days, days / steps);
					record(`hole end ${fmtJd(from)} ${zone}`, id, r);
				}
			}
		}
		log(
			`[pops ${MODE} ${PART}/${PARTS}] ${plays} plays (${empty} with no trail drawn), ${frames} frames, ${pops.length} pops, ${moves.length} moves, ${fades.length} plays with fades off the drawn line, ${((Date.now() - t00) / 1000).toFixed(0)} s${late() ? ' (time budget reached)' : ''}`
		);
		for (const p of pops) log(`    ${p}`);
		for (const m of moves) log(`    move: ${m}`);
		for (const f of fades) log(`    fade: ${f}`);
		expect.soft(moves).toEqual([]);
		expect.soft(fades).toEqual([]);
		expect(pops).toEqual([]);
	});
});
