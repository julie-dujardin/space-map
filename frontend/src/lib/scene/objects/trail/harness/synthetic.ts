/**
 * Synthetic probe ephemerides for the trail harness. Builds parsed probe
 * chunks the way the export lays them out: TDB chunk windows, a fixed
 * sub-chunk grid per zone, Kepler or Chebyshev sub-chunks, an optional landed
 * record. Coefficients are fitted at the writer's Gauss-Lobatto nodes, and
 * rounded to float32 where the zone is float32.
 *
 * Every record counts its evaluations in {@link evals}: one count per read of
 * `subChunks`, which the propagator does once per position.
 */

import {
	IdType,
	PROBE_METHOD_CHEBYSHEV,
	PROBE_METHOD_KEPLER_DRIFT,
	PROBE_METHOD_UNCOVERABLE
} from '#lib/fetch/position/format.ts';
import type {
	ChebyshevSub,
	KeplerDriftElts,
	LandedRecord,
	Probe,
	SubChunk
} from '#lib/fetch/position/probes/parse.ts';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import type { ProbeZoneParams } from '#lib/fetch/position/probes/store.ts';
import { ObjectType } from '#lib/types/objects.ts';
import { SECONDS_PER_DAY, etToTdbJd, tdbJdToEt } from '#lib/time/jd.ts';

export type Vec3 = [number, number, number];
/** Parent-relative ECLIPJ2000 km at an ET. */
export type KmAt = (et: number) => Vec3;
/** {@link KmAt} that may also read the index of the fit segment it fills. */
export type KmAtSeg = (et: number, seg: number) => Vec3;

/** Position evaluations since the last reset, over every synthetic record. */
export const evals = { n: 0 };

const DEG = Math.PI / 180;

/** A conic about a primary. `tPeriEt` is the periapsis time. */
export interface Conic {
	qKm: number;
	e: number;
	iDeg: number;
	omDeg: number;
	wDeg: number;
	tPeriEt: number;
	mu: number;
}

function rotate(x: number, y: number, c: Conic): Vec3 {
	const om = c.omDeg * DEG;
	const i = c.iDeg * DEG;
	const w = c.wDeg * DEG;
	const cO = Math.cos(om);
	const sO = Math.sin(om);
	const cI = Math.cos(i);
	const sI = Math.sin(i);
	const cW = Math.cos(w);
	const sW = Math.sin(w);
	return [
		(cO * cW - sO * sW * cI) * x + (-cO * sW - sO * cW * cI) * y,
		(sO * cW + cO * sW * cI) * x + (-sO * sW + cO * cW * cI) * y,
		sW * sI * x + cW * sI * y
	];
}

/** Conic position in km at `et`, for any eccentricity. */
export function conicKm(c: Conic, et: number): Vec3 {
	const dt = et - c.tPeriEt;
	const { qKm: q, e, mu } = c;
	if (Math.abs(e - 1) < 1e-9) {
		const w = 1.5 * Math.sqrt(mu / (2 * q * q * q)) * dt;
		const s = Math.cbrt(w + Math.sqrt(w * w + 1));
		const d = s - 1 / s;
		const nu = 2 * Math.atan(d);
		const r = q * (1 + d * d);
		return rotate(r * Math.cos(nu), r * Math.sin(nu), c);
	}
	const a = q / (1 - e);
	if (e < 1) {
		const n = Math.sqrt(mu / (a * a * a));
		const M = (((n * dt) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
		let E = e < 0.8 ? M : Math.PI;
		for (let k = 0; k < 60; k++) {
			const f = E - e * Math.sin(E) - M;
			const step = f / (1 - e * Math.cos(E));
			E -= step;
			if (Math.abs(step) < 1e-14) break;
		}
		const b = a * Math.sqrt(1 - e * e);
		return rotate(a * (Math.cos(E) - e), b * Math.sin(E), c);
	}
	const aa = -a;
	const n = Math.sqrt(mu / (aa * aa * aa));
	const M = n * dt;
	let H = Math.asinh(M / e);
	for (let k = 0; k < 80; k++) {
		const f = e * Math.sinh(H) - H - M;
		const step = f / (e * Math.cosh(H) - 1);
		H -= step;
		if (Math.abs(step) < 1e-14) break;
	}
	const b = aa * Math.sqrt(e * e - 1);
	return rotate(aa * (e - Math.cosh(H)), b * Math.sinh(H), c);
}

/** Exact Kepler sub-chunk for an ellipse, anchored at the sub-chunk start. */
export function keplerSub(c: Conic, startEt: number, phaseShiftRad = 0): KeplerDriftElts {
	const a = c.qKm / (1 - c.e);
	const n = Math.sqrt(c.mu / (a * a * a));
	return {
		method: PROBE_METHOD_KEPLER_DRIFT,
		aKm: a,
		e: c.e,
		iRad: c.iDeg * DEG,
		om0: c.omDeg * DEG,
		w0: c.wDeg * DEG,
		m0: n * (startEt - c.tPeriEt) + phaseShiftRad,
		omDot: 0,
		wDot: 0,
		nMeanRadS: n,
		tAnchorOffsetS: 0
	};
}

const CHEB_N = 12;

/** Chebyshev sub-chunk interpolating `fn` at the writer's Gauss-Lobatto nodes
 *  on `nSeg` uniform segments. */
export function chebyshevSub(
	fn: KmAtSeg,
	startEt: number,
	endEt: number,
	nSeg: number,
	float32: boolean
): ChebyshevSub {
	const N = CHEB_N - 1;
	const coeffs = new (float32 ? Float32Array : Float64Array)(nSeg * 3 * CHEB_N);
	const segDt = (endEt - startEt) / nSeg;
	const nodes: number[] = [];
	for (let k = 0; k <= N; k++) nodes.push(Math.cos((Math.PI * k) / N));
	for (let s = 0; s < nSeg; s++) {
		const t0 = startEt + s * segDt;
		const values = nodes.map((x) => fn(t0 + ((x + 1) / 2) * segDt, s));
		for (let axis = 0; axis < 3; axis++) {
			for (let j = 0; j <= N; j++) {
				let sum = 0;
				for (let k = 0; k <= N; k++) {
					const w = k === 0 || k === N ? 0.5 : 1;
					sum += w * values[k][axis] * Math.cos((Math.PI * j * k) / N);
				}
				const scale = j === 0 || j === N ? 1 / N : 2 / N;
				coeffs[s * 3 * CHEB_N + axis * CHEB_N + j] = sum * scale;
			}
		}
	}
	return { method: PROBE_METHOD_CHEBYSHEV, coeffsPerAxis: CHEB_N, nSeg, coeffs };
}

export const UNCOVERABLE: SubChunk = { method: PROBE_METHOD_UNCOVERABLE };

export interface ZoneSpec {
	name: string;
	fitCenterNaif: number;
	/** TDB JD of chunk 0. */
	startJd: number;
	chunkDays: number;
	subDays: number;
	chunks: number;
	float64: boolean;
}

/** One probe record stream in a zone. `sub` builds the sub-chunk on
 *  `[startEt, endEt)`; it covers `[fromJd, toJd)` (TDB, on the grid). */
export interface RecordSpec {
	zone: string;
	id: string;
	fromJd: number;
	toJd: number;
	sub: (startEt: number, endEt: number) => SubChunk;
	/** Stamped fit centre, e.g. `naif-301`. */
	fitCenter?: string;
	landed?: LandedRecord;
}

export function zoneParams(z: ZoneSpec, present: [number, number][]): ProbeZoneParams {
	return {
		chunks: z.chunks,
		chunk_days: z.chunkDays,
		start_jd: z.startJd,
		end_jd: z.startJd + z.chunks * z.chunkDays,
		float64_coeffs: z.float64,
		fit_center_naif_id: z.fitCenterNaif,
		present
	};
}

function countingProbe(probe: Probe): Probe {
	const subs = probe.subChunks;
	Object.defineProperty(probe, 'subChunks', {
		get() {
			evals.n++;
			return subs;
		},
		enumerable: true
	});
	return probe;
}

function probeRecord(r: RecordSpec, chunkStartEt: number, chunkEndEt: number, z: ZoneSpec): Probe {
	const subS = z.subDays * SECONDS_PER_DAY;
	const fromEt = Math.max(tdbJdToEt(r.fromJd), chunkStartEt);
	const toEt = Math.min(tdbJdToEt(r.toJd), chunkEndEt);
	const subStartEt: number[] = [];
	const subEndEt: number[] = [];
	const subChunks: SubChunk[] = [];
	for (let s = chunkStartEt; s < chunkEndEt - 1e-6; s += subS) {
		const e = s + subS;
		if (e <= fromEt + 1e-6 || s >= toEt - 1e-6) continue;
		subStartEt.push(s);
		subEndEt.push(e);
		subChunks.push(r.sub(s, e));
	}
	const value = Number(r.id.slice('probe-'.length));
	const fc = r.fitCenter;
	return countingProbe({
		id: r.id,
		probeId: value,
		hasLocalized: false,
		objectType: ObjectType.SPACECRAFT,
		fitCenter: fc ? { id: fc, idType: IdType.NAIF, idValue: Number(fc.slice(5)) } : null,
		subStartEt,
		subEndEt,
		subChunks,
		landed: r.landed,
		systemIntervals: []
	});
}

/** Parsed chunks per zone, and the zone params with `present` filled in. */
export interface SyntheticData {
	params: Map<string, ProbeZoneParams>;
	chunks: Map<string, Map<number, FetchedProbes>>;
	chunk(zone: string, idx: number): FetchedProbes | undefined;
}

export function buildChunks(zones: ZoneSpec[], records: RecordSpec[]): SyntheticData {
	const params = new Map<string, ProbeZoneParams>();
	const chunks = new Map<string, Map<number, FetchedProbes>>();
	for (const z of zones) {
		const byIdx = new Map<number, FetchedProbes>();
		for (let k = 0; k < z.chunks; k++) {
			const startJd = z.startJd + k * z.chunkDays;
			const endJd = startJd + z.chunkDays;
			const probes: Probe[] = [];
			for (const r of records) {
				if (r.zone !== z.name || r.toJd <= startJd || r.fromJd >= endJd) continue;
				probes.push(probeRecord(r, tdbJdToEt(startJd), tdbJdToEt(endJd), z));
			}
			if (probes.length === 0) continue;
			byIdx.set(k, {
				startJd,
				endJd,
				subchunkDays: z.subDays,
				probes,
				ids: probes.map((p) => p.id)
			});
		}
		const idx = [...byIdx.keys()].sort((a, b) => a - b);
		const present: [number, number][] = [];
		for (const i of idx) {
			const last = present[present.length - 1];
			if (last && last[1] === i - 1) last[1] = i;
			else present.push([i, i]);
		}
		params.set(z.name, zoneParams(z, present));
		chunks.set(z.name, byIdx);
	}
	return { params, chunks, chunk: (zone, idx) => chunks.get(zone)?.get(idx) };
}

/** ET of the start of the sub-chunk grid cell holding `tdbJd`. */
export function gridEt(z: ZoneSpec, tdbJd: number): number {
	const w = z.subDays;
	return tdbJdToEt(z.startJd + Math.floor((tdbJd - z.startJd) / w) * w);
}

export { etToTdbJd, tdbJdToEt };
