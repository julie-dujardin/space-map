/**
 * Kit over the exported probe data (`SPACE_MAP_PROBE_DATA`): the production
 * parser, store and placer through the harness world, an index of every
 * record of every probe, and a truth that does not use the store's ranking
 * (every record of the probe fit against the frame).
 */

import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { join } from 'node:path';
import { parsePosition } from '#lib/fetch/position/parse.ts';
import { parseLabels } from '#lib/fetch/position/labels.ts';
import {
	PROBE_METHOD_CHEBYSHEV,
	PROBE_METHOD_KEPLER_DRIFT,
	PROBE_METHOD_KEPLER_PURE
} from '#lib/fetch/position/format.ts';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import type { Probe } from '#lib/fetch/position/probes/parse.ts';
import type { ProbeZoneParams } from '#lib/fetch/position/probes/store.ts';
import { probePositionScene } from '#lib/fetch/position/probes/propagate.ts';
import { resolveProbePrimary } from '#lib/fetch/position/probes/primary.ts';
import type { PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';
import {
	earthHeliocentric,
	lagrangeSampleTransform
} from '#lib/scene/objects/trail/lagrange-frame.ts';
import { AU_KM } from '#lib/math/units.ts';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { etToTdbJd, jdToEt, tdbToUtc } from '#lib/time/jd.ts';
import { ObjectType } from '#lib/types/objects.ts';
import type { Orientation } from '#lib/math/orientation.ts';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from './probe-trail-harness';
import { kmScene } from './scenarios';
import type { Vec3 } from './synthetic';
import type { Camera, ChunkSource, FixedBody, TrailWorld } from './world';
import type { Truth } from './oracle';

export const DIR = process.env.SPACE_MAP_PROBE_DATA;

const ORIENT: Orientation = {
	pole_ra_0: 317.68143,
	pole_ra_1: -0.1061,
	pole_dec_0: 52.8865,
	pole_dec_1: -0.0609,
	w0: 176.63,
	w1: 350.89198226,
	w2: 0
};

/** One record of a probe in one chunk. */
export interface Rec {
	zone: string;
	idx: number;
	row: number;
	frame: string;
	from: number;
	to: number;
	/** ETs where the method changes between two adjacent sub-chunks. */
	switches: number[];
	cheb: number;
	drift: number;
	pure: number;
	unc: number;
	landed?: { body: number; start: number; end: number; destroyed: boolean };
	sys: { start: number; end: number; sys: number }[];
}

export let params = new Map<string, ProbeZoneParams>();
export const radii = new Map<number, number>();
export const index = new Map<string, Rec[]>();
export let names = new Map<string, { name: string }>();
const fitCenters = new Set<string>();
let gmRef = new Map<number, number>();

export function readChunk(zone: string, idx: number): FetchedProbes | undefined {
	const p = params.get(zone);
	const path = join(DIR!, 'position', zone, `${idx}.bin.gz`);
	if (!p || !existsSync(path)) return undefined;
	const raw = gunzipSync(readFileSync(path));
	const ab = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer;
	const parsed = parsePosition(ab, { probesFloat64: p.float64_coeffs });
	if (parsed.kind !== 'probes') throw new Error(`${zone}/${idx}: ${parsed.kind}`);
	return { ...parsed.chunk, ids: parsed.chunk.probes.map((q) => q.id) };
}

const cache = new Map<string, FetchedProbes | undefined>();
export const source: ChunkSource = {
	get params() {
		return params;
	},
	chunk(zone, idx) {
		const key = `${zone}:${idx}`;
		if (cache.has(key)) {
			const hit = cache.get(key);
			cache.delete(key);
			cache.set(key, hit);
			return hit;
		}
		const chunk = readChunk(zone, idx);
		cache.set(key, chunk);
		if (cache.size > 120) cache.delete(cache.keys().next().value!);
		return chunk;
	}
};

/** UTC JD whose ET is `et`. */
export function jdAtEt(et: number): number {
	let jd = tdbToUtc(etToTdbJd(et));
	jd -= (jdToEt(jd) - et) / 86400;
	return jd;
}

export const frameOf = (probe: Probe, zoneCenter: number): string =>
	probe.fitCenter?.id ?? `naif-${zoneCenter}`;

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

/** Load metadata and index every record. `only` limits the index to some probes. */
export function init(gm: Map<number, number>, only?: Set<string>): void {
	gmRef = gm;
	const meta = JSON.parse(readFileSync(join(DIR!, 'metadata.json'), 'utf8'));
	params = new Map();
	for (const [zone, p] of Object.entries(meta.position.zones as Record<string, ProbeZoneParams>)) {
		if (zone.startsWith('probes/')) params.set(zone, p);
	}
	const global = JSON.parse(readFileSync(join(DIR!, 'systems', 'global.json'), 'utf8'));
	gm.clear();
	for (const [k, v] of Object.entries(global.gm as Record<string, number>)) gm.set(Number(k), v);
	names = parseLabels(gunzipSync(readFileSync(join(DIR!, 'labels', 'en.gz'))).toString('utf8'));
	loadRadii();
	index.clear();
	const saved = process.env.RT_INDEX;
	if (saved && existsSync(saved)) {
		const j = JSON.parse(readFileSync(saved, 'utf8')) as {
			fit: string[];
			index: [string, Rec[]][];
		};
		for (const f of j.fit) fitCenters.add(f);
		for (const [id, recs] of j.index) if (!only || only.has(id)) index.set(id, recs);
		return;
	}
	for (const [zone, p] of params) {
		for (const [lo, hi] of p.present) {
			for (let idx = lo; idx <= hi; idx++) {
				const chunk = readChunk(zone, idx);
				if (!chunk) continue;
				chunk.probes.forEach((probe, row) => {
					if (probe.fitCenter) fitCenters.add(probe.fitCenter.id);
					if (only && !only.has(probe.id)) return;
					const n = probe.subStartEt.length;
					const rec: Rec = {
						zone,
						idx,
						row,
						frame: frameOf(probe, p.fit_center_naif_id),
						from: n ? probe.subStartEt[0] : NaN,
						to: n ? probe.subEndEt[n - 1] : NaN,
						switches: [],
						cheb: 0,
						drift: 0,
						pure: 0,
						unc: 0,
						sys: probe.systemIntervals.map((s) => ({
							start: s.startEt,
							end: s.endEt,
							sys: s.systemNaifId
						}))
					};
					for (let i = 0; i < n; i++) {
						const m = probe.subChunks[i].method;
						if (m === PROBE_METHOD_CHEBYSHEV) rec.cheb++;
						else if (m === PROBE_METHOD_KEPLER_DRIFT) rec.drift++;
						else if (m === PROBE_METHOD_KEPLER_PURE) rec.pure++;
						else rec.unc++;
						if (i > 0 && probe.subChunks[i - 1].method !== m)
							rec.switches.push(probe.subStartEt[i]);
					}
					if (probe.landed) {
						rec.landed = {
							body: probe.landed.bodyNaifId,
							start: probe.landed.startEt,
							end: probe.landed.endEt,
							destroyed: probe.landed.isDestroyed
						};
					}
					let list = index.get(probe.id);
					if (!list) index.set(probe.id, (list = []));
					list.push(rec);
				});
			}
		}
	}
	if (saved && !only) {
		writeFileSync(saved, JSON.stringify({ fit: [...fitCenters], index: [...index] }));
	}
}

/** The data as a store sees it when only `ids` exist: their zones, their rows. */
export function sourceFor(ids: Set<string>): ChunkSource {
	const zones = new Set<string>();
	for (const id of ids) for (const r of index.get(id) ?? []) zones.add(r.zone);
	const own = new Map<string, ProbeZoneParams>();
	for (const [zone, p] of params) if (zones.has(zone)) own.set(zone, p);
	const kept = new Map<string, FetchedProbes | undefined>();
	return {
		params: own,
		chunk(zone, idx) {
			const key = `${zone}:${idx}`;
			if (kept.has(key)) return kept.get(key);
			const full = source.chunk(zone, idx);
			const probes = full?.probes.filter((q) => ids.has(q.id)) ?? [];
			const chunk =
				full && probes.length > 0
					? { ...full, probes, ids: probes.map((q) => q.id) }
					: full && {
							...full,
							probes: [],
							ids: []
						};
			kept.set(key, chunk);
			if (kept.size > 64) kept.delete(kept.keys().next().value!);
			return chunk;
		}
	};
}

export const nameOf = (id: string): string => names.get(id)?.name || id;

/** Every fit centre as a fixed body; Earth on its mean orbit. */
export function fixedBodies(): FixedBody[] {
	const out = new Map<string, FixedBody>();
	const add = (id: string, parentId: string, radiusKm: number, offset: () => Vec3) => {
		if (!out.has(id)) {
			out.set(id, {
				id,
				parentId,
				objectType: ObjectType.PLANET,
				radiusKm,
				offset,
				orientation: radiusKm > 0 ? ORIENT : undefined
			});
		}
	};
	add('naif-10', 'naif-0', radii.get(10) ?? 695700, () => [0, 0, 0]);
	const ids = new Set(fitCenters);
	for (let n = 1; n <= 9; n++) ids.add(`naif-${n}99`);
	for (const recs of index.values()) {
		for (const r of recs) if (r.landed) ids.add(`naif-${r.landed.body}`);
	}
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
			add(id, 'naif-10', isNaif ? (radii.get(naif) ?? 1) : 1, () => kmScene([2.5 * AU_KM, 0, 0]));
		}
	}
	return [...out.values()];
}

export const zoneSystem = (zone: string): string | null => {
	const center = params.get(zone)?.fit_center_naif_id ?? 10;
	return center === 10 ? null : `naif-${Math.floor(center / 100)}`;
};

export const FAR: Camera = {
	around: 'naif-10',
	eye: [0, 0, 1],
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

const sources = new Map<string, ChunkSource>();

/** A world at `jd` holding only `id` (and its carrier), after one frame. */
export async function openFor(
	fixed: FixedBody[],
	id: string,
	jd: number,
	system: string | null,
	opts: { rides?: PassengerGraft[]; camera?: Camera; focusedId?: string } = {}
): Promise<{ world: TrailWorld; trail: ProbeTrail | null }> {
	const ids = new Set([id]);
	for (const r of opts.rides ?? []) ids.add(r.carriedFrom.object_id);
	let src = sources.get([...ids].join());
	if (!src) {
		sources.clear();
		sources.set([...ids].join(), (src = sourceFor(ids)));
	}
	const world = await openTrailWorld(src, fixed, opts.camera ?? FAR, jd, {
		activeSystemId: system,
		focusedId: opts.focusedId ?? id,
		rides: opts.rides,
		visible: false
	});
	const line = world.bodyObjects.get(id)?.trail;
	if (line) line.visible = true;
	await world.settledFrame(jd);
	return { world, trail: readProbeTrail(world, id) };
}

/** Every place the data gives `id` in `frame` at `jd`, one per record that
 *  covers it, whatever the store would rank first. Scene units. */
export function dataPlaces(id: string, frame: string, jd: number, carrier?: string): Vec3[] {
	const out: Vec3[] = [];
	for (const [zone, p] of params) {
		const chunk = source.chunk(zone, chunkIndexForJd(p, jd));
		if (!chunk) continue;
		for (const probe of chunk.probes) {
			if (probe.id !== id && probe.id !== carrier) continue;
			if (frameOf(probe, p.fit_center_naif_id) !== frame) continue;
			const primary = resolveProbePrimary(probe, jd, p.fit_center_naif_id, null, () => true);
			const pos = probePositionScene(probe, jd, primary?.muKm3S2 ?? gmRef.get(0) ?? 0);
			if (pos) out.push(pos);
		}
	}
	return out;
}

/** Truth for the oracle from {@link dataPlaces}: the record nearest to `near`
 *  when several cover the date, else the first. */
export function anyRecordTruth(
	id: string,
	frame: string,
	lagrangeJd?: number,
	carrier?: string
): Truth & { all: (jd: number) => Vec3[] } {
	const turn = lagrangeJd !== undefined ? lagrangeSampleTransform(lagrangeJd) : null;
	const v = new Float64Array(3);
	const all = (jd: number): Vec3[] =>
		dataPlaces(id, frame, jd, carrier).map((p) => {
			if (!turn) return p;
			v.set(p);
			turn(jd, v);
			return [v[0], v[1], v[2]] as Vec3;
		});
	const f = ((jd: number) => all(jd)[0] ?? null) as Truth & { all: (jd: number) => Vec3[] };
	f.all = all;
	return f;
}

export function fmtJd(jd: number): string {
	const d = new Date((jd - 2440587.5) * 86400000);
	return `${jd.toFixed(5)} (${d.toISOString().slice(0, 16)})`;
}

/** Position evaluations since the last reset, over every record of a
 *  {@link counting} source. */
export const evals = { n: 0 };
const counted = new WeakSet<object>();

/** Count one evaluation per read of a record's `subChunks`, as the
 *  synthetic records do. */
export function counting(src: ChunkSource): ChunkSource {
	return {
		params: src.params,
		chunk(zone, idx) {
			const chunk = src.chunk(zone, idx);
			for (const probe of chunk?.probes ?? []) {
				if (counted.has(probe)) continue;
				counted.add(probe);
				const subs = probe.subChunks;
				Object.defineProperty(probe, 'subChunks', {
					get() {
						evals.n++;
						return subs;
					},
					enumerable: true
				});
			}
			return chunk;
		}
	};
}
