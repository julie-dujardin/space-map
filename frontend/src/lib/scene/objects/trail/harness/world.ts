/**
 * A headless scene for the probe trail harness: the real `ProbeStore`,
 * `Placer`, `updatePositions` and trail refresh, with no WebGL. Planets and
 * moons stand on analytic offsets served through a stub ephemeris. The probe
 * store serves seeded chunks, and a test can hold a chunk to make it arrive
 * late.
 *
 * The world does not build probe trails itself: the adapter in
 * `probe-trail-harness.ts` does.
 */

import { ProbeStore, type ProbeZoneParams } from '#lib/fetch/position/probes/store.ts';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import { chunkKey } from '#lib/fetch/position/chunk-window.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { Placer } from '#lib/scene/position/placer.ts';
import { PositionDiagnostics } from '#lib/scene/position/diagnostics.ts';
import { refreshDeferredTrails, updatePositions } from '#lib/scene/position/update-positions.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { FocusState } from '#lib/scene/animation/focus.ts';
import type { OutOfRangeNotifier } from '#lib/scene/out-of-range-notice.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { TrailView } from '#lib/scene/objects/trail/refresh.ts';
import type { Orientation } from '#lib/math/orientation.ts';
import { ObjectType, type BodyData, type PositionedBody } from '#lib/types/objects.ts';
import type { Line, Mesh } from 'three';
import type { Vec3 } from './synthetic';

/** Where the store's chunks come from. */
export interface ChunkSource {
	params: Map<string, ProbeZoneParams>;
	chunk(zone: string, idx: number): FetchedProbes | undefined;
}

/** A planet or moon on an analytic offset from its parent, in scene units. */
export interface FixedBody {
	id: string;
	parentId: string;
	objectType: ObjectType;
	radiusKm: number;
	offset: (jd: number) => Vec3;
	orientation?: Orientation;
}

/** A pinhole camera placed relative to the body `around`, in scene units. */
export interface Camera {
	around: string;
	eye: Vec3;
	target: Vec3;
	fovDeg: number;
	heightPx: number;
}

/** On-screen drift the renderer lets a trail gather before a rewrite. */
export const TRAIL_DRIFT_PX = 0.25;

/** Probe store over seeded chunks. A held chunk stays in flight until released. */
export class SeededProbeStore extends ProbeStore {
	private readonly holds = new Map<string, (() => void) | null>();

	constructor(private readonly source: ChunkSource) {
		super(source.params);
	}

	hold(zone: string, idx: number): void {
		this.holds.set(chunkKey(zone, idx), null);
	}

	release(zone: string, idx: number): void {
		const key = chunkKey(zone, idx);
		const resolve = this.holds.get(key);
		this.holds.delete(key);
		resolve?.();
	}

	isHeld(zone: string, idx: number): boolean {
		return this.holds.has(chunkKey(zone, idx));
	}

	/** Put a chunk in the trip planner's cache. */
	warm(zone: string, idx: number): void {
		const chunk = this.source.chunk(zone, idx);
		if (!chunk) throw new Error(`no chunk ${zone}/${idx}`);
		(this as unknown as { warmed: Map<string, FetchedProbes> }).warmed.set(
			chunkKey(zone, idx),
			chunk
		);
	}

	/** A load is in flight that no hold stops. */
	get busy(): boolean {
		for (const key of this.inflight.keys()) if (!this.holds.has(key)) return true;
		return false;
	}

	/** Indices of the resident chunks of `zone`. */
	residentIndices(zone: string): number[] {
		return [...(this.chunks.get(zone)?.keys() ?? [])].sort((a, b) => a - b);
	}

	protected fetchChunk(
		zone: string,
		_params: ProbeZoneParams,
		idx: number
	): Promise<FetchedProbes> {
		const chunk = this.source.chunk(zone, idx);
		if (!chunk) return Promise.reject(new Error(`no chunk ${zone}/${idx}`));
		const key = chunkKey(zone, idx);
		if (this.holds.has(key)) {
			return new Promise((resolve) => this.holds.set(key, () => resolve(chunk)));
		}
		return Promise.resolve(chunk);
	}
}

function fixedData(f: FixedBody): BodyData {
	return {
		id: f.id,
		name: f.id,
		objectType: f.objectType,
		parentId: f.parentId,
		radiusKm: f.radiusKm,
		hasLocalized: false,
		a: 0,
		e: 0,
		i: 0,
		om: 0,
		w: 0,
		ma: 0,
		n: 0,
		epoch: 0,
		validityStart: -Infinity,
		validityEnd: Infinity,
		orbitalSource: OrbitalSource.SBDB
	};
}

function focusState(): FocusState {
	return {
		focusTruePos: [0, 0, 0],
		focusOriginWorld: [0, 0, 0],
		focusTargetWorld: [0, 0, 0],
		camOriginWorld: null,
		camTargetWorld: null,
		camTargetOffset: null,
		camOriginOffset: null,
		groundSpun: null,
		flight: null,
		focusStartTime: -Infinity,
		focusDurationMs: 0
	} as unknown as FocusState;
}

export class TrailWorld {
	jd = NaN;
	frameNo = 0;
	activeSystemId: string | null = null;
	focusedId: string | undefined;
	readonly bodies = new Map<string, PositionedBody>();
	readonly bodyObjects = new Map<string, BodyObjects>();
	readonly fixed = new Map<string, FixedBody>();
	readonly store: SeededProbeStore;
	readonly ctx: ContextManager;
	readonly placer: Placer;
	readonly focus = focusState();
	private readonly pendingVisible = new Map<string, boolean>();

	constructor(
		readonly data: ChunkSource,
		fixed: FixedBody[],
		public camera: Camera
	) {
		this.store = new SeededProbeStore(data);
		for (const f of fixed) {
			this.fixed.set(f.id, f);
			this.bodies.set(f.id, { data: fixedData(f), position: null, orientation: f.orientation });
		}
		const active = () => this.activeSystemId;
		const cheb = {
			has: (id: string) => this.fixed.has(id),
			positionScene: (id: string, jd: number) => this.fixed.get(id)?.offset(jd) ?? null,
			coverage: () => undefined,
			zoneCoverage: () => undefined,
			isAwaited: () => false,
			body: () => null,
			ensure: () => {}
		};
		this.ctx = {
			getBody: (id: string) => this.bodies.get(id),
			bodies: {
				bodiesById: this.bodies,
				isInSystem: (id: string, sys: string | null) =>
					sys !== null && (id === sys || this.bodies.get(id)?.data.parentId === sys),
				elementRow: () => undefined
			},
			chebStore: cheb,
			probeStore: this.store,
			visibility: {
				get activeSystemId() {
					return active();
				},
				focusedSystemId: null
			}
		} as unknown as ContextManager;
		this.placer = new Placer(this.ctx, this.bodyObjects, new PositionDiagnostics());
	}

	/** Scene position of a fixed body from its analytic chain, not the placer. */
	fixedWorld(id: string, jd: number): Vec3 {
		const out: Vec3 = [0, 0, 0];
		let cur = this.fixed.get(id);
		while (cur) {
			const o = cur.offset(jd);
			out[0] += o[0];
			out[1] += o[1];
			out[2] += o[2];
			cur = this.fixed.get(cur.parentId);
		}
		return out;
	}

	/** Wait for every chunk load that no hold stops. */
	async settle(): Promise<void> {
		for (let k = 0; k < 50; k++) {
			await new Promise((r) => setImmediate(r));
			if (!this.store.busy) {
				await new Promise((r) => setImmediate(r));
				if (!this.store.busy) return;
			}
		}
		throw new Error('chunk loads did not settle');
	}

	addProbe(body: PositionedBody, trail: Line | Mesh | null): void {
		this.bodies.set(body.data.id, body);
		this.bodyObjects.set(body.data.id, {
			body,
			root: { visible: true },
			group: null,
			mesh: null,
			model: null,
			label: null,
			labelHalo: null,
			labelStack: null,
			loadingEl: null,
			corona: null,
			starPoint: null,
			trail,
			radiusScene: 0
		} as unknown as BodyObjects);
	}

	/** Show or hide a trail. It applies inside the next frame, between the
	 *  position pass and the deferred refresh, as the renderer does. */
	setTrailVisible(id: string, visible: boolean): void {
		this.pendingVisible.set(id, visible);
	}

	trailView(jd: number, basis: Readonly<Vec3>): TrailView {
		const c = this.camera;
		const at = this.fixedWorld(c.around, jd);
		const pxPerRad = c.heightPx / 2 / Math.tan((c.fovDeg * Math.PI) / 360);
		return {
			camX: at[0] + c.eye[0] - basis[0],
			camY: at[1] + c.eye[1] - basis[1],
			camZ: at[2] + c.eye[2] - basis[2],
			tolAngle: TRAIL_DRIFT_PX / pxPerRad
		};
	}

	/** The camera of a pass, read when a trail asks for it: relative to the
	 *  basis the pass has moved to by then, as the renderer's camera is. */
	private liveTrailView(jd: number): TrailView {
		const view = () => this.trailView(jd, this.focus.focusTruePos);
		return {
			get camX() {
				return view().camX;
			},
			get camY() {
				return view().camY;
			},
			get camZ() {
				return view().camZ;
			},
			tolAngle: view().tolAngle
		};
	}

	/** One frame at `jd`: position pass, visibility, deferred refresh. */
	async frame(jd: number): Promise<void> {
		this.jd = jd;
		this.frameNo++;
		const focusedBody = this.focusedId ? this.bodies.get(this.focusedId) : undefined;
		updatePositions({
			jd,
			ctx: this.ctx,
			bodyObjects: this.bodyObjects,
			focus: this.focus,
			focusedBody,
			placer: this.placer,
			trailView: this.liveTrailView(jd),
			frame: this.frameNo,
			outOfRange: { update: () => {} } as unknown as OutOfRangeNotifier
		});
		for (const [id, visible] of this.pendingVisible) {
			const line = this.bodyObjects.get(id)?.trail;
			if (line) line.visible = visible;
		}
		this.pendingVisible.clear();
		refreshDeferredTrails(
			this.bodyObjects,
			this.focus,
			jd,
			this.trailView(jd, this.focus.focusTruePos)
		);
		await this.settle();
	}

	/** Frames at `jd` until no chunk comes or goes. A trail draws from the
	 *  chunks its last frame asked for on the frame after they arrive. */
	async settledFrame(jd: number): Promise<void> {
		for (let k = 0; k < 6; k++) {
			const version = this.store.version;
			await this.frame(jd);
			if (this.store.version === version) return;
		}
		throw new Error('chunks still come and go after six frames');
	}

	/** A frame on a paused clock: no position pass, as the renderer skips it
	 *  when nothing but the camera changed. */
	pausedFrame(): void {
		refreshDeferredTrails(
			this.bodyObjects,
			this.focus,
			this.jd,
			this.trailView(this.jd, this.focus.focusTruePos)
		);
	}

	/** Scene position of `id` at the last frame, from the placer. */
	placed(id: string): Vec3 | null {
		return this.placer.at(id, this.jd);
	}
}
