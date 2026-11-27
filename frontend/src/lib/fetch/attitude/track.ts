/**
 * Per-probe attitude: a lazily chunk-loaded keyframe stream + optional spin
 * baseline, evaluated per frame to a scene-frame body→world quaternion.
 * Coverage spans years, so only the chunk under the playhead is resident.
 * Stored quaternions are `pxform("J2000", frame)` (J2000→body); eval
 * conjugates for body→world, then rotates into the scene via `EQ_TO_SCENE`.
 */

import { Matrix4, Quaternion, Vector3 } from 'three';
import { dataBase } from '#lib/fetch/data-base.ts';
import type { ProbeAttitude } from '#lib/fetch/objects/object-data.ts';
import { equatorialToScene } from '#lib/math/units.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { parseAttitudeChunk, type AttitudeChunk } from './parse';
import { utcToTdb } from '#lib/time/jd.ts';

const SECONDS_PER_DAY = 86400;

/** Equatorial-J2000 → scene rotation; the basis columns are the scene images of
 *  the equatorial axes. */
const EQ_TO_SCENE = new Quaternion().setFromRotationMatrix(
	new Matrix4().makeBasis(
		equatorialToScene(1, 0, 0, new Vector3()),
		equatorialToScene(0, 1, 0, new Vector3()),
		equatorialToScene(0, 0, 1, new Vector3())
	)
);

// Per-frame scratch — the evaluator runs once per focused probe per frame.
const _qa = new Quaternion();
const _qb = new Quaternion();
const _qBaseline = new Quaternion();
const _baselineAxis = new Vector3();

/** Load a flat `[w,x,y,z]` keyframe at index `i` into `out` (three.js xyzw). */
function loadQuat(quats: Float32Array, i: number, out: Quaternion): Quaternion {
	const b = i * 4;
	return out.set(quats[b + 1], quats[b + 2], quats[b + 3], quats[b]);
}

export class AttitudeTrack {
	private readonly startJd: number;
	private readonly endJd: number;
	private readonly baselines: ProbeAttitude['baselines'];
	private readonly files: ProbeAttitude['files'];
	private readonly holes: [number, number][];
	private readonly chunks = new Map<number, AttitudeChunk>();
	private readonly inflight = new Set<number>();
	private readonly retries = new RetryBackoff<number>();

	constructor(
		private readonly probeId: string,
		manifest: ProbeAttitude
	) {
		// Derive coverage from the chunk files, not manifest start/end_jd —
		// those echo CK-claimed windows that can start years before the first
		// real keyframe (Spitzer claims 2000, first keyframe 2005).
		this.startJd = manifest.files.length ? manifest.files[0].start_jd : 0;
		this.endJd = manifest.files.length ? manifest.files[manifest.files.length - 1].end_jd : 0;
		this.baselines = manifest.baselines;
		this.files = manifest.files;
		this.holes = manifest.holes ?? [];
	}

	/** True when app (UTC) `jd` is inside the track's keyframe coverage. */
	covers(jd: number): boolean {
		return this.coversTdb(utcToTdb(jd));
	}

	/** Keyframes and file windows are TDB. */
	private coversTdb(tdb: number): boolean {
		return tdb >= this.startJd && tdb <= this.endJd && this.files.length > 0 && !this.inHole(tdb);
	}

	/** The CKs hold nothing in a hole, so a SLERP across it would invent motion. */
	private inHole(tdb: number): boolean {
		const holes = this.holes;
		let lo = 0;
		let hi = holes.length;
		while (lo < hi) {
			const mid = (lo + hi) >> 1;
			if (holes[mid][1] <= tdb) lo = mid + 1;
			else hi = mid;
		}
		return lo < holes.length && holes[lo][0] < tdb;
	}

	/**
	 * Write the scene-frame body→world orientation at app (UTC) `jd` into `out`.
	 * False when `jd` is outside coverage or its chunk is not loaded yet. The
	 * fetch then starts, and the caller uses pointing or nadir until it lands.
	 */
	orientationAt(jd: number, out: Quaternion): boolean {
		const tdb = utcToTdb(jd);
		if (!this.coversTdb(tdb)) return false;
		const ci = this.fileIndexFor(tdb);
		const chunk = this.ensure(ci);
		if (!chunk) return false;
		// Warm neighbours so scrubbing across a chunk edge doesn't stall.
		this.ensure(ci - 1);
		this.ensure(ci + 1);

		this.sampleChunk(tdb, ci, chunk);

		// Recompose this chunk's spin baseline (if any): q_full =
		// spin(rate·(t−anchor_jd))·anchor·residual. A spinner that changes rate
		// across phases carries one baseline per phase, picked by baseline_index.
		const baseline = this.baselines?.[this.files[ci].baseline_index ?? 0];
		if (baseline) {
			const { axis, rate_rad_s, anchor, anchor_jd } = baseline;
			const tSeconds = (tdb - anchor_jd) * SECONDS_PER_DAY;
			_baselineAxis.set(axis[0], axis[1], axis[2]);
			_qBaseline.setFromAxisAngle(_baselineAxis, rate_rad_s * tSeconds);
			_qb.set(anchor[1], anchor[2], anchor[3], anchor[0]);
			_qBaseline.multiply(_qb);
			_qa.copy(_qBaseline.multiply(_qa));
		}

		// J2000→body; invert for body→world, then rotate into scene.
		_qa.conjugate();
		out.copy(EQ_TO_SCENE).multiply(_qa);
		return true;
	}

	/** Index of the last file whose window starts at or before `jd` (clamped). */
	private fileIndexFor(jd: number): number {
		const files = this.files;
		if (jd <= files[0].start_jd) return 0;
		let lo = 0;
		let hi = files.length - 1;
		while (hi - lo > 1) {
			const mid = (lo + hi) >> 1;
			if (files[mid].start_jd <= jd) lo = mid;
			else hi = mid;
		}
		return files[hi].start_jd <= jd ? hi : lo;
	}

	/** SLERP the keyframe quaternion at `jd` into `_qa`, bridging to the next
	 *  chunk's leading keyframe across a chunk boundary when it's resident. */
	private sampleChunk(jd: number, ci: number, chunk: AttitudeChunk): void {
		const { times, quats } = chunk;
		const n = times.length;
		if (jd <= times[0]) {
			loadQuat(quats, 0, _qa);
			return;
		}
		if (jd >= times[n - 1]) {
			const next = this.chunks.get(ci + 1);
			// Only bridge within a baseline span — residuals in different spin
			// frames aren't SLERP-compatible. At a span boundary both spans carry
			// the boundary attitude, so clamping here recomposes correctly.
			const sameSpan = this.files[ci + 1]?.baseline_index === this.files[ci].baseline_index;
			if (sameSpan && next && next.times.length > 0 && next.times[0] > times[n - 1]) {
				const span = next.times[0] - times[n - 1];
				const t = Math.min(1, (jd - times[n - 1]) / span);
				loadQuat(quats, n - 1, _qa);
				loadQuat(next.quats, 0, _qb);
				_qa.slerpQuaternions(_qa, _qb, t);
			} else {
				loadQuat(quats, n - 1, _qa); // clamp until the next chunk arrives
			}
			return;
		}
		let lo = 0;
		let hi = n - 1;
		while (hi - lo > 1) {
			const mid = (lo + hi) >> 1;
			if (times[mid] <= jd) lo = mid;
			else hi = mid;
		}
		const span = times[hi] - times[lo];
		const t = span > 0 ? (jd - times[lo]) / span : 0;
		loadQuat(quats, lo, _qa);
		loadQuat(quats, hi, _qb);
		// Handles antipodal pairs — smallest-three can flip sign between keyframes.
		_qa.slerpQuaternions(_qa, _qb, t);
	}

	/** Decoded chunk `i` if resident; otherwise kick off its fetch and return
	 *  undefined so the caller falls back this frame. */
	private ensure(i: number): AttitudeChunk | undefined {
		if (i < 0 || i >= this.files.length) return undefined;
		const have = this.chunks.get(i);
		if (have) return have;
		if (this.inflight.has(i) || this.retries.waiting(i)) return undefined;
		this.inflight.add(i);
		void this.load(i);
		return undefined;
	}

	private async load(i: number): Promise<void> {
		const file = this.files[i];
		try {
			const res = await fetch(`${dataBase()}/v1/attitude/${this.probeId}/${file.name}`);
			if (!res.ok) throw new Error(`${res.status}`);
			const ds = new DecompressionStream('gzip');
			const buf = await new Response(res.body!.pipeThrough(ds)).arrayBuffer();
			this.chunks.set(i, parseAttitudeChunk(buf));
			this.retries.clear(i);
		} catch (e) {
			this.retries.fail(i);
			console.warn(`attitude: chunk ${this.probeId}/${file.name} failed to load:`, e);
		} finally {
			this.inflight.delete(i);
		}
	}
}

/** Build a lazily chunk-loaded attitude track. No network here — chunks fetch
 *  on demand as `orientationAt` reaches them. `probeId` is the bare id (no
 *  `probe-` prefix) = the export directory. */
export function createAttitudeTrack(probeId: string, manifest: ProbeAttitude): AttitudeTrack {
	return new AttitudeTrack(probeId, manifest);
}
