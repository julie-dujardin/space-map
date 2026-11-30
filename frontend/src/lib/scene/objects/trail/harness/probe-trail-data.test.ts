/**
 * Layer 3 of the probe trail harness (PLAN.md §6): the exported probe files,
 * read with the production parser and resolver. Skipped unless
 * `SPACE_MAP_PROBE_DATA` names an export directory (the one holding
 * `metadata.json`).
 *
 * - I0: at every shared sub-chunk edge, in a record and across chunks, each
 *   side is evaluated in its own sub-chunk at the edge ET. The jump must stay
 *   under the zone's bound.
 * - I1-I3, I5: the trail through the adapter, right after each probe's worst
 *   edge, at its coverage edges and at seeded random dates.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { join } from 'node:path';
import { parsePosition } from '#lib/fetch/position/parse.ts';
import { parseLabels } from '#lib/fetch/position/labels.ts';
import { PROBE_METHOD_CHEBYSHEV, PROBE_METHOD_UNCOVERABLE } from '#lib/fetch/position/format.ts';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import type { Probe } from '#lib/fetch/position/probes/parse.ts';
import type { ProbeZoneParams } from '#lib/fetch/position/probes/store.ts';
import { findSubChunkIndex, probePositionKm } from '#lib/fetch/position/probes/propagate.ts';
import { resolveProbePrimary } from '#lib/fetch/position/probes/primary.ts';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { AU_KM } from '#lib/math/units.ts';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { ESCAPE_CONIC_MIN_KM, LAGRANGE_TRAIL_SPAN_DAYS } from '#lib/fetch/position/probes/trail.ts';
import { etToTdbJd, jdToEt, tdbToUtc } from '#lib/time/jd.ts';
import { ObjectType } from '#lib/types/objects.ts';
import { openTrailWorld, readProbeTrail } from './probe-trail-harness';
import {
	checkChords,
	checkCoverage,
	checkCrossings,
	checkOnPath,
	describe as say,
	projector,
	revolutionDays,
	sceneToKm,
	trailLengthKm,
	truthInFrame,
	turns,
	worst,
	type Truth,
	type Violation
} from './oracle';
import { Report } from './report';
import { kmScene } from './scenarios';
import type { Vec3 } from './synthetic';
import type { Camera, ChunkSource, FixedBody, TrailWorld } from './world';

const DIR = process.env.SPACE_MAP_PROBE_DATA;

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

/** Largest jump each zone's sizing allows: twice its loosest fit threshold. */
function jumpBoundKm(zone: string): number {
	if (zone === 'probes/interplanetary') return 2000;
	if (zone === 'probes/small-bodies') return 1;
	return 1000;
}

interface EdgeStat {
	edges: number;
	over: number;
	worstKm: number;
	worstEt: number;
	worstZone: string;
	keplerSide: boolean;
}

interface ProbeInfo {
	id: string;
	name: string;
	/** Coverage per zone: first and last sub-chunk ET. */
	zones: Map<string, { from: number; to: number; frames: Set<string> }>;
	edge: EdgeStat;
}

const probes = new Map<string, ProbeInfo>();
const fitCenters = new Set<string>();
const radii = new Map<number, number>();
let params = new Map<string, ProbeZoneParams>();

function readChunk(zone: string, idx: number): FetchedProbes | undefined {
	const p = params.get(zone);
	const path = join(DIR!, 'position', zone, `${idx}.bin.gz`);
	if (!p || !existsSync(path)) return undefined;
	const raw = gunzipSync(readFileSync(path));
	const ab = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer;
	const parsed = parsePosition(ab, { probesFloat64: p.float64_coeffs });
	if (parsed.kind !== 'probes') throw new Error(`${zone}/${idx}: ${parsed.kind}`);
	return { ...parsed.chunk, ids: parsed.chunk.probes.map((q) => q.id) };
}

/** Parsed chunks, the most recent few hundred kept. */
const cache = new Map<string, FetchedProbes | undefined>();
const source: ChunkSource = {
	get params() {
		return params;
	},
	chunk(zone, idx) {
		const key = `${zone}:${idx}`;
		if (cache.has(key)) return cache.get(key);
		const chunk = readChunk(zone, idx);
		cache.set(key, chunk);
		if (cache.size > 300) cache.delete(cache.keys().next().value!);
		return chunk;
	}
};

/** UTC JD whose ET is `et`, to the resolution of a JD. */
function jdAtEt(et: number): number {
	let jd = tdbToUtc(etToTdbJd(et));
	jd -= (jdToEt(jd) - et) / 86400;
	return jd;
}

/** Position of sub-chunk `i` of `probe` near `et`, and the ET it was taken at.
 *  Null when the date rounds into a neighbour. */
function sideAt(probe: Probe, i: number, et: number, mu: number): { p: Vec3; et: number } | null {
	const jd = jdAtEt(et);
	const actual = jdToEt(jd);
	if (findSubChunkIndex(probe, actual) !== i) return null;
	const p = probePositionKm(probe, jd, mu);
	return p ? { p, et: actual } : null;
}

/** Position of sub-chunk `i` extrapolated to `edge` from two dates on its side. */
function sideEdge(probe: Probe, i: number, edge: number, dir: -1 | 1, mu: number): Vec3 | null {
	const a = sideAt(probe, i, edge + dir * 0.002, mu);
	const b = sideAt(probe, i, edge + dir * 1.002, mu);
	if (!a || !b) return null;
	const u = (edge - a.et) / (b.et - a.et);
	return [0, 1, 2].map((k) => a.p[k] + (b.p[k] - a.p[k]) * u) as Vec3;
}

function primaryMu(
	probe: Probe,
	et: number,
	zoneCenter: number
): { id: string; mu: number } | null {
	const p = resolveProbePrimary(probe, jdAtEt(et), zoneCenter, null, () => true);
	return p && { id: p.id, mu: p.muKm3S2 };
}

function info(probe: Probe, names: Map<string, { name: string }>): ProbeInfo {
	let p = probes.get(probe.id);
	if (!p) {
		p = {
			id: probe.id,
			name: names.get(probe.id)?.name || probe.id,
			zones: new Map(),
			edge: { edges: 0, over: 0, worstKm: 0, worstEt: NaN, worstZone: '', keplerSide: false }
		};
		probes.set(probe.id, p);
	}
	return p;
}

function noteEdge(p: ProbeInfo, zone: string, km: number, et: number, kepler: boolean): void {
	p.edge.edges++;
	if (km > jumpBoundKm(zone)) p.edge.over++;
	if (km > p.edge.worstKm) {
		p.edge.worstKm = km;
		p.edge.worstEt = et;
		p.edge.worstZone = zone;
		p.edge.keplerSide = kepler;
	}
}

function jumpKm(
	left: Probe,
	i: number,
	right: Probe,
	j: number,
	edge: number,
	zoneCenter: number
): number | null {
	const isKnown = (q: Probe, k: number) => q.subChunks[k].method !== PROBE_METHOD_UNCOVERABLE;
	if (!isKnown(left, i) || !isKnown(right, j)) return null;
	const pl = primaryMu(left, edge - 1, zoneCenter);
	const pr = primaryMu(right, edge, zoneCenter);
	if (!pl || !pr || pl.id !== pr.id) return null;
	const a = sideEdge(left, i, edge, -1, pl.mu);
	const b = sideEdge(right, j, edge, 1, pr.mu);
	if (!a || !b) return null;
	return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

function loadRadii(): void {
	const files = ['major/0/100.bin.gz'];
	for (const sys of ['earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune', 'pluto']) {
		files.push(`moons/${sys}/0.bin.gz`);
	}
	for (const f of files) {
		const path = join(DIR!, 'position', f);
		if (!existsSync(path)) continue;
		const raw = gunzipSync(readFileSync(path));
		const parsed = parsePosition(
			raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer
		);
		if (parsed.kind !== 'chebyshev') continue;
		for (const b of parsed.chunk.bodies) if (b.radiusKm > 0) radii.set(b.naifId, b.radiusKm);
	}
}

/** A fixed scene holding every fit centre: Earth on its mean orbit for the
 *  Lagrange test, every other body at a fixed place. Only frame-relative
 *  geometry is checked, so the places of the others do not matter. */
function fixedBodies(): FixedBody[] {
	const out = new Map<string, FixedBody>();
	const add = (id: string, parentId: string, radiusKm: number, offset: () => Vec3) => {
		if (!out.has(id))
			out.set(id, { id, parentId, objectType: ObjectType.PLANET, radiusKm, offset });
	};
	add('naif-10', 'naif-0', radii.get(10) ?? 695700, () => [0, 0, 0]);
	const ids = new Set(fitCenters);
	for (let n = 1; n <= 9; n++) ids.add(`naif-${n}99`);
	for (const id of ids) {
		const naif = Number(id.slice(id.indexOf('-') + 1));
		const isNaif = id.startsWith('naif-');
		if (isNaif && naif >= 100 && naif < 1000) {
			const sys = Math.floor(naif / 100);
			const bary = `naif-${sys}`;
			if (sys === 3) {
				out.set(bary, {
					id: bary,
					parentId: 'naif-10',
					objectType: ObjectType.BARYCENTER,
					radiusKm: NaN,
					offset: (jd) => {
						const { lon, r } = earthHeliocentric(jd);
						return kmScene([r * AU_KM * Math.cos(lon), r * AU_KM * Math.sin(lon), 0]);
					}
				});
			} else {
				add(bary, 'naif-10', NaN, () => kmScene([sys * AU_KM, 0, 0]));
			}
			add(id, bary, radii.get(naif) ?? NaN, () =>
				kmScene(naif % 100 === 99 ? [0, 0, 0] : [1e6 + naif, 0, 0])
			);
		} else if (id !== 'naif-10') {
			add(id, 'naif-10', isNaif ? (radii.get(naif) ?? NaN) : NaN, () =>
				kmScene([2.5 * AU_KM, 0, 0])
			);
		}
	}
	return [...out.values()];
}

const zoneSystem = (zone: string): string | null => {
	const center = params.get(zone)?.fit_center_naif_id ?? 10;
	return center === 10 ? null : `naif-${Math.floor(center / 100)}`;
};

describe.skipIf(!DIR)('exported probe data (layer 3)', () => {
	const i0 = new Report('layer3-i0', [
		'probe',
		'name',
		'edges',
		'over bound',
		'worst km',
		'at jd (UTC)',
		'zone',
		'kepler side'
	]);
	const trails = new Report('layer3-trails', [
		'probe',
		'name',
		'checks',
		'scale base/view',
		'span d max',
		'turns max',
		'verts max',
		'I1',
		'I2',
		'I3',
		'I5'
	]);
	const spans = new Report('layer3-spans', [
		'probe',
		'name',
		'jd (UTC)',
		'frame',
		'span d',
		'turns',
		'verts',
		'scale base/view'
	]);
	const escape = new Report('layer3-escape', [
		'probe',
		'name',
		'dates',
		'with model',
		'trail AU',
		'model worst km',
		'share of length',
		'at jd',
		'model verts, no data',
		'I1/I2'
	]);
	let names = new Map<string, { name: string }>();

	beforeAll(() => {
		const meta = JSON.parse(readFileSync(join(DIR!, 'metadata.json'), 'utf8'));
		params = new Map();
		for (const [zone, p] of Object.entries(
			meta.position.zones as Record<string, ProbeZoneParams>
		)) {
			if (zone.startsWith('probes/')) params.set(zone, p);
		}
		const global = JSON.parse(readFileSync(join(DIR!, 'systems', 'global.json'), 'utf8'));
		gm.clear();
		for (const [k, v] of Object.entries(global.gm as Record<string, number>)) gm.set(Number(k), v);
		names = parseLabels(gunzipSync(readFileSync(join(DIR!, 'labels', 'en.gz'))).toString('utf8'));
		loadRadii();
	});
	afterAll(() => {
		i0.flush();
		trails.flush();
		spans.flush();
		escape.flush();
	});

	it('keeps every sub-chunk edge continuous (I0)', { timeout: 600_000 }, () => {
		for (const [zone, p] of params) {
			let prev = new Map<string, Probe>();
			for (const [lo, hi] of p.present) {
				for (let idx = lo; idx <= hi; idx++) {
					const chunk = readChunk(zone, idx);
					if (!chunk) continue;
					const next = new Map<string, Probe>();
					for (const probe of chunk.probes) {
						const n = probe.subStartEt.length;
						if (n === 0) continue;
						const pi = info(probe, names);
						let cov = pi.zones.get(zone);
						if (!cov)
							pi.zones.set(zone, (cov = { from: Infinity, to: -Infinity, frames: new Set() }));
						cov.from = Math.min(cov.from, probe.subStartEt[0]);
						cov.to = Math.max(cov.to, probe.subEndEt[n - 1]);
						if (probe.fitCenter) {
							fitCenters.add(probe.fitCenter.id);
							cov.frames.add(probe.fitCenter.id);
						}
						const kepler = (q: Probe, k: number) =>
							q.subChunks[k].method !== PROBE_METHOD_CHEBYSHEV;
						for (let i = 0; i + 1 < n; i++) {
							const edge = probe.subEndEt[i];
							if (edge !== probe.subStartEt[i + 1]) continue;
							const km = jumpKm(probe, i, probe, i + 1, edge, p.fit_center_naif_id);
							if (km !== null)
								noteEdge(pi, zone, km, edge, kepler(probe, i) || kepler(probe, i + 1));
						}
						const before = prev.get(probe.id);
						if (before) {
							const m = before.subEndEt.length;
							if (before.subEndEt[m - 1] === probe.subStartEt[0]) {
								const km = jumpKm(
									before,
									m - 1,
									probe,
									0,
									probe.subStartEt[0],
									p.fit_center_naif_id
								);
								if (km !== null) {
									noteEdge(
										pi,
										zone,
										km,
										probe.subStartEt[0],
										kepler(before, m - 1) || kepler(probe, 0)
									);
								}
							}
						}
						if (!next.has(probe.id)) next.set(probe.id, probe);
					}
					prev = next;
				}
			}
		}
		const rows = [...probes.values()].filter((p) => p.edge.edges > 0);
		rows.sort((a, b) => b.edge.worstKm - a.edge.worstKm);
		for (const p of rows) {
			i0.add([
				p.id,
				p.name.slice(0, 28),
				p.edge.edges,
				p.edge.over,
				p.edge.worstKm.toFixed(1),
				jdAtEt(p.edge.worstEt).toFixed(6),
				p.edge.worstZone.slice('probes/'.length),
				p.edge.keplerSide ? 'yes' : 'no'
			]);
		}
		const over = rows.filter((p) => p.edge.over > 0);
		expect(over.map((p) => `${p.name} ${p.edge.worstKm.toFixed(0)} km`)).toEqual([]);
	});

	it('draws each probe on its ephemeris (I1-I3, I5)', { timeout: 600_000 }, async () => {
		const fixed = fixedBodies();
		let bad = 0;
		const ids = [...probes.keys()].sort();
		for (const id of ids) {
			const p = probes.get(id)!;
			let seed = 0;
			for (const c of id) seed = (seed * 31 + c.charCodeAt(0)) >>> 0;
			const rnd = () => (seed = (seed * 1103515245 + 12345) >>> 0) / 4294967296;
			const dates: [string, number][] = [];
			if (Number.isFinite(p.edge.worstEt))
				dates.push([p.edge.worstZone, jdAtEt(p.edge.worstEt) + 0.002]);
			for (const [zone, cov] of p.zones) {
				dates.push([zone, jdAtEt(cov.from) + 0.002]);
				dates.push([zone, jdAtEt(cov.to) - 0.002]);
				for (let k = 0; k < 2; k++)
					dates.push([zone, jdAtEt(cov.from + rnd() * (cov.to - cov.from))]);
			}
			const found: Record<'i1' | 'i2' | 'i3' | 'i5', Violation[]> = {
				i1: [],
				i2: [],
				i3: [],
				i5: []
			};
			let checks = 0;
			let scale = 1;
			let viewScale = 1;
			let spanMax = 0;
			let turnsMax = 0;
			let vertsMax = 0;
			for (const [zone, jd] of dates) {
				const camera: Camera = {
					around: 'naif-10',
					eye: [0, 0, 1],
					target: [0, 0, 0],
					fovDeg: 50,
					heightPx: 1080
				};
				const world = await openTrailWorld(source, fixed, camera, jd, {
					activeSystemId: zoneSystem(zone),
					focusedId: id
				});
				await world.settledFrame(jd);
				const first = readProbeTrail(world, id);
				if (!first || first.verts.length < 2 || !first.body) continue;
				const frame = first.frameKey;
				const r = Math.max(Math.hypot(...first.body), 1e-12);
				// A camera four orbit radii out, looking at the frame centre. The
				// trail refines for it on the next frame.
				world.camera = {
					around: frame,
					eye: [0, r * 1.5, r * 4],
					target: [0, 0, 0],
					fovDeg: 50,
					heightPx: 1080
				};
				await world.settledFrame(jd);
				const trail = readProbeTrail(world, id);
				if (!trail || trail.verts.length < 2 || trail.frameKey !== frame) continue;
				checks++;
				scale = Math.max(scale, trail.scale);
				viewScale = Math.max(viewScale, trail.viewScale);
				const span = jd - trail.verts[trail.verts.length - 1].jd;
				const k = turns(trail);
				spanMax = Math.max(spanMax, span);
				turnsMax = Math.max(turnsMax, k);
				vertsMax = Math.max(vertsMax, trail.verts.length);
				spans.add([
					id,
					p.name.slice(0, 28),
					jd.toFixed(4),
					frame,
					span.toFixed(3),
					k.toFixed(2),
					trail.verts.length,
					`${trail.scale}/${trail.viewScale}`
				]);
				const proj = projector(world.camera);
				const truth: Truth = truthInFrame(
					world,
					id,
					frame,
					trail.share > 0 ? jd : undefined,
					undefined,
					trail.share
				);
				// The note gives the date of the check, which a segment's dates do not.
				const at = (vs: Violation[]) =>
					vs.map((v) => ({ ...v, note: `${v.note ?? ''} (trail at ${jd.toFixed(5)})` }));
				found.i1.push(...at(checkOnPath(trail, truth, proj)));
				found.i2.push(...at(checkChords(trail, truth, proj)));
				const naif = Number(frame.slice(frame.indexOf('-') + 1));
				const radius = frame.startsWith('naif-') ? radii.get(naif) : undefined;
				if (radius)
					found.i3.push(
						...checkCrossings(trail, truth, [{ id: frame, center: [0, 0, 0], radiusKm: radius }])
					);
				const period = periodDays(
					world,
					id,
					frame,
					jd,
					trail.verts.map((v) => v.jd),
					trail.lagrange,
					trail.share
				);
				if (period > 0 && period <= LAGRANGE_TRAIL_SPAN_DAYS) {
					found.i5.push(...at(checkCoverage(trail, truth, period)));
				}
			}
			const row = [worst(found.i1), worst(found.i2), worst(found.i3), worst(found.i5)];
			if (row.some((v) => v !== null)) bad++;
			if (checks > 0) {
				trails.add([
					id,
					p.name.slice(0, 28),
					checks,
					`${scale}/${viewScale}`,
					spanMax.toFixed(2),
					turnsMax.toFixed(2),
					vertsMax,
					...row.map(say)
				]);
			}
		}
		expect(bad, 'probes with an I1-I3/I5 failure').toBe(0);
	});

	it(
		'extrapolates escape trails on the solar conic within its bound',
		{ timeout: 600_000 },
		async () => {
			const fixed = fixedBodies();
			const inter = 'probes/interplanetary';
			const sunMu = gm.get(10) ?? 0;
			/** Heliocentric distance from the data, km, or 0. */
			const helioKm = (id: string, jd: number): number => {
				const zp = params.get(inter)!;
				const chunk = source.chunk(inter, chunkIndexForJd(zp, jd));
				for (const probe of chunk?.probes ?? []) {
					if (probe.id !== id) continue;
					const p = probePositionKm(probe, jd, sunMu);
					if (p) return Math.hypot(...p);
				}
				return 0;
			};
			let over = 0;
			for (const id of [...probes.keys()].sort()) {
				const p = probes.get(id)!;
				const cov = p.zones.get(inter);
				if (!cov) continue;
				let dates = 0;
				let withModel = 0;
				let worstKm = 0;
				let worstShare = 0;
				let worstLen = 0;
				let worstJd = NaN;
				let noData = 0;
				let failed: Violation | null = null;
				const from = jdAtEt(cov.from) + 0.002;
				const to = jdAtEt(cov.to) - 0.002;
				for (let jd = from; jd <= to; jd += 182) {
					if (!(helioKm(id, jd) > ESCAPE_CONIC_MIN_KM)) continue;
					const camera: Camera = {
						around: 'naif-10',
						eye: [0, 0, 1],
						target: [0, 0, 0],
						fovDeg: 50,
						heightPx: 1080
					};
					const world = await openTrailWorld(source, fixed, camera, jd, {
						activeSystemId: null,
						focusedId: id
					});
					await world.frame(jd);
					const trail = readProbeTrail(world, id);
					if (!trail || trail.frameKey !== 'naif-10' || !trail.body) continue;
					dates++;
					const truth = truthInFrame(world, id, 'naif-10');
					const len = trailLengthKm(trail);
					let km = 0;
					for (const v of trail.verts) {
						if (!v.model) continue;
						const t = truth(v.jd);
						if (t) km = Math.max(km, sceneToKm(Math.hypot(...subV(v.pos, t))));
						else noData++;
					}
					if (trail.verts.some((v) => v.model)) withModel++;
					if (km / len > worstShare) {
						[worstKm, worstShare, worstLen, worstJd] = [km, km / len, len, jd];
					}
					const r = Math.hypot(...trail.body);
					world.camera = { ...camera, eye: [0, r * 1.5, r * 4] };
					const proj = projector(world.camera);
					failed =
						worst([
							...(failed ? [failed] : []),
							...checkOnPath(trail, truth, proj),
							...checkChords(trail, truth, proj)
						]) ?? null;
				}
				if (dates === 0) continue;
				if (failed) over++;
				escape.add([
					id,
					p.name.slice(0, 20),
					dates,
					withModel,
					(worstLen / AU_KM).toFixed(2),
					worstKm.toFixed(0),
					worstShare.toExponential(2),
					Number.isFinite(worstJd) ? worstJd.toFixed(1) : '',
					noData,
					say(failed)
				]);
			}
			expect(over, 'escape trails with an I1/I2 failure').toBe(0);
		}
	);
});

function subV(a: Readonly<Vec3>, b: Readonly<Vec3>): Vec3 {
	return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}

/** Days a trail should span at `jd`: the dense truth's last revolution about
 *  the frame centre ({@link revolutionDays}, also read at the drawn dates),
 *  within one chunk of the head record's zone, or within
 *  {@link LAGRANGE_TRAIL_SPAN_DAYS} for a Lagrange trail (swept co-rotating),
 *  which spans that much where it does not close. 0 for any other trail that
 *  does not close. A trail with a Lagrange `share` between 0 and 1 spans that
 *  share of the way from its own revolution (one chunk where it does not
 *  close) to its Lagrange one cut to that share of the Lagrange span. */
function periodDays(
	world: TrailWorld,
	id: string,
	frame: string,
	jd: number,
	also: number[],
	lagrange: boolean,
	share: number
): number {
	const fix = world.store.probeInFrame(id, jdToEt(jd), frame);
	if (!fix) return 0;
	const inertial = truthInFrame(world, id, frame);
	const own = revolutionDays(inertial, jd, fix.record.chunkS / 86400, also);
	if (share === 0 && !lagrange) return own.closed ? own.days : 0;
	const co = truthInFrame(world, id, frame, jd);
	const lag = revolutionDays(co, jd, LAGRANGE_TRAIL_SPAN_DAYS, also, inertial).days;
	if (share >= 1) return lag;
	return own.days + share * (Math.min(lag, LAGRANGE_TRAIL_SPAN_DAYS * share) - own.days);
}
