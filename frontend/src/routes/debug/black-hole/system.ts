/**
 * The system mode of the black hole debug page: the star system of the
 * fixture `gaia-bh1.ts` (TEST DATA), held and drawn by the classes that the
 * app's renderer drives, in the order it drives them. The hole is the focus.
 * The context has only what those classes read.
 */
import {
	BufferGeometry,
	CircleGeometry,
	Float32BufferAttribute,
	LineBasicMaterial,
	LineLoop,
	Mesh,
	MeshBasicMaterial,
	type PerspectiveCamera,
	type Scene,
	Vector3
} from 'three';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { elementsOffset } from '#lib/math/orbit/offset.ts';
import { kmToScene } from '#lib/math/units.ts';
import type { DeflectionFormat } from '#lib/scene/black-hole/deflection-table.ts';
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';
import { shadowAngle } from '#lib/scene/black-hole/geodesic.ts';
import type { DiskOrders } from '#lib/scene/black-hole/hole-quad.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import {
	BH1,
	BH1_HOLE,
	BH1_STAR,
	gaiaBh1Lookup
} from '#lib/scene/black-hole/__fixtures__/gaia-bh1.ts';
import { BlackHoleLayer } from '#lib/scene/black-hole/layer.ts';
import { holdStarSystem, loadStarSystem } from '#lib/scene/exoplanets/star-system.ts';
import { ExoplanetStore } from '#lib/scene/exoplanets/store.ts';
import { ExoplanetSystems } from '#lib/scene/exoplanets/systems.ts';
import type { PromotionRegistry } from '#lib/scene/focus/promotion.ts';
import { PickRegistry } from '#lib/scene/interaction/pick-registry.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import { pixelAngle } from '#lib/scene/starfield/lens.ts';
import { StarfieldSystem } from '#lib/scene/starfield/starfield.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { minCameraDistance } from '#lib/scene/visibility/camera-limits.ts';
import type { PositionedBody } from '#lib/types/objects.ts';

const MB = 1024 * 1024;
/** Points of the line that stands in for the companion's orbit line. */
const ORBIT_POINTS = 720;
/** Half-angle of the marker from the camera, in shadow radii of a far hole. */
const MARKER_SHADOWS = 0.6;
/** The page holds its bodies itself, with no LRU to keep them from. */
const NO_PINS = { pinExtrasolarFor() {} };

/** A disc on the camera's side of the hole, or on the far side. */
export type Marker = 'none' | 'front' | 'behind';

const _toHole = new Vector3();
const _side = new Vector3();

export interface SystemView {
	/** Orbit phase from periastron, 0 to 1. */
	phase: number;
	secondImages: boolean;
	/** The hole's disk (test data), null for none, and its images. */
	disk: DiskRecord | null;
	diskOrders: DiskOrders;
	marker: Marker;
	/** The canvas height in CSS pixels. */
	heightPx: number;
	pixelRatio: number;
	nowMs: number;
	dtMs: number;
}

export class DebugSystem {
	private readonly bodies = new Map<string, PositionedBody>();
	private readonly systems: ExoplanetSystems;
	private layer: BlackHoleLayer;
	readonly starfield: StarfieldSystem;
	/** Stands in for the orbit line of the app, to show the depth order. */
	private readonly orbit: LineLoop<BufferGeometry, LineBasicMaterial>;
	/** An opaque disc over the shadow's edge, half inside it. */
	private readonly marker: Mesh<CircleGeometry, MeshBasicMaterial>;
	private loaded = false;
	/** The hole from the barycentre: the floating origin. */
	private focus: Vec3 = [0, 0, 0];

	/** `holeMass`: solar masses, in place of the fixture's. */
	constructor(
		private readonly scene: Scene,
		starPoints: number,
		format: DeflectionFormat,
		holeMass?: number
	) {
		const lookup = gaiaBh1Lookup(holeMass);
		const ctx = {
			getBody: (id: string) => this.bodies.get(id),
			place: (body: PositionedBody, jd: number) => this.place(body, jd),
			exoplanets: {
				index: null,
				// The fixture has no planets.
				loadIndex: () => new Promise<void>(() => {}),
				ensureStarSystem: async (root: number) =>
					holdStarSystem(ctx, await loadStarSystem(root, lookup), null, lookup),
				heldHostOf: () => undefined,
				held: () => null,
				planetHostOf: ExoplanetStore.prototype.planetHostOf
			},
			bodies: {
				addExtrasolar: (body: PositionedBody) => this.bodies.set(body.data.id, body),
				notifyBodiesAdded() {},
				pinExtrasolar() {}
			},
			layers: { skipped: new Set<string>(), isVisible: () => true },
			credits: { setStars() {}, setGalaxies() {}, setGalaxyModel() {} },
			visibility: { systemShare: 0 }
		} as unknown as ContextManager;
		const promotion = { syncSystemBodies() {} } as unknown as PromotionRegistry;
		this.systems = new ExoplanetSystems(ctx, promotion, () => {});
		this.starfield = new StarfieldSystem(
			ctx,
			scene,
			{ points: starPoints, bytes: 400 * MB, fetches: 6 },
			() => {},
			new PickRegistry()
		);
		this.layer = new BlackHoleLayer(scene, this.starfield, format, NO_PINS);
		this.orbit = new LineLoop(
			new BufferGeometry(),
			new LineBasicMaterial({ color: 0x3f7fbf, transparent: true, opacity: 0.6 })
		);
		this.orbit.frustumCulled = false;
		this.orbit.visible = false;
		scene.add(this.orbit);
		this.marker = new Mesh(new CircleGeometry(1, 48), new MeshBasicMaterial({ color: 0xbf5f1f }));
		this.marker.visible = false;
		scene.add(this.marker);
		// As a page of the hole does: its body first, and the system follows the focus.
		ensureExtrasolarBody(ctx, extrasolarObjectId(BH1_HOLE), lookup).then(
			() => (this.loaded = true),
			(error) => console.warn('[bh-debug] the fixture did not load:', error)
		);
	}

	/** Draw with the lens table `format`, which the layer takes when it is built. */
	setFormat(format: DeflectionFormat): void {
		this.layer.dispose();
		this.layer = new BlackHoleLayer(this.scene, this.starfield, format, NO_PINS);
	}

	private get hole(): PositionedBody | undefined {
		return this.loaded ? this.bodies.get(extrasolarObjectId(BH1_HOLE)) : undefined;
	}

	private get star(): PositionedBody | undefined {
		return this.bodies.get(extrasolarObjectId(BH1_STAR));
	}

	/** The Schwarzschild radius of the hole, km, once its body is in. */
	get rsKm(): number | null {
		return this.hole?.extrasolar?.holeRsKm ?? null;
	}

	/** The direction of the hole from the Sun, scene axes, as its disk's model
	 *  takes it. Null until its body is in. */
	get sight(): Vec3 | null {
		const hole = this.hole;
		return hole ? (hole.extrasolar?.scene ?? this.focus) : null;
	}

	/** The app's closest approach to the hole, in its Schwarzschild radii. */
	get limit(): number | null {
		const hole = this.hole;
		return hole && this.rsKm ? minCameraDistance(hole) / kmToScene(this.rsKm) : null;
	}

	/** A body on a drawn orbit: its parent's place and its Kepler offset. */
	private place(body: PositionedBody, jd: number): Vec3 | null {
		const parent = body.orbitCenterId ? this.bodies.get(body.orbitCenterId) : undefined;
		if (!body.orbitElements || !parent) {
			const at = body.extrasolar?.scene;
			return at ? [at[0], at[1], at[2]] : null;
		}
		const base = this.place(parent, jd);
		const offset = elementsOffset(body.data, jd);
		if (!base || typeof offset === 'string') return null;
		return [base[0] + offset[0], base[1] + offset[1], base[2] + offset[2]];
	}

	private jd(phase: number): number {
		return BH1.periastron + phase * BH1.period;
	}

	/** The companion from the hole at `phase`, scene units. Null until it is on its orbit. */
	companion(phase: number): Vec3 | null {
		const [hole, star] = [this.hole, this.star];
		if (!hole || !star?.orbitElements) return null;
		const [a, b] = [this.place(hole, this.jd(phase)), this.place(star, this.jd(phase))];
		return a && b && [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
	}

	/**
	 * The unit direction from the camera to the hole that puts the companion's
	 * centre `off` of its radii from that line, behind the hole. Null until
	 * the companion is on its orbit.
	 */
	lineOfSight(phase: number, off: number): Vec3 | null {
		const to = this.companion(phase);
		const radius = kmToScene(this.star?.extrasolar?.radiusKm ?? 0);
		if (!to) return null;
		const range = Math.hypot(...to);
		const d = _toHole.set(...to).divideScalar(range);
		_side.set(0, 1, 0).cross(d).normalize();
		const angle = Math.asin(Math.min((off * radius) / range, 1));
		d.multiplyScalar(Math.cos(angle)).addScaledVector(_side, Math.sin(angle));
		return [d.x, d.y, d.z];
	}

	/** One frame, as `SceneRenderer.frame` orders it. The camera's place is from the hole. */
	update(camera: PerspectiveCamera, view: SystemView): void {
		const hole = this.hole;
		if (!hole) return;
		const jd = this.jd(view.phase);
		const { x, y, z } = camera.position;
		const at = this.place(hole, jd);
		if (at) this.focus = at;
		const focus = this.focus;
		this.systems.update({
			jd,
			camera: [focus[0] + x, focus[1] + y, focus[2] + z],
			viewportPx: view.heightPx,
			fovDeg: camera.fov,
			dtMs: view.dtMs,
			outside: 1,
			lensPixel: pixelAngle(camera, view.heightPx * view.pixelRatio),
			focused: hole
		});
		// The pair's fade put the hole on its orbit.
		this.focus = this.place(hole, jd) ?? focus;
		if (view.disk) hole.extrasolar!.holeDisk = view.disk;
		else delete hole.extrasolar!.holeDisk;
		const exact = this.systems.exactStars(hole);
		this.starfield.setExactStars(exact, this.systems.companions(exact));
		this.layer.update(
			this.systems.holes(hole),
			hole.extrasolar,
			camera,
			this.focus,
			view.heightPx * view.pixelRatio,
			view.secondImages,
			view.diskOrders
		);
		this.starfield.update(camera, this.focus, view.pixelRatio, 1, view.nowMs, view.heightPx);
		this.layer.updateSky(camera, view.heightPx * view.pixelRatio);
		this.drawOrbit(jd);
		this.placeMarker(camera, view.marker);
	}

	/** At half or twice the hole's distance, with its centre on the shadow's edge. */
	private placeMarker(camera: PerspectiveCamera, where: Marker): void {
		const lens = this.layer.drawn;
		this.marker.visible = where !== 'none' && lens !== null;
		if (!lens || where === 'none') return;
		const toHole = _toHole.copy(lens.position).sub(camera.position);
		const range = toHole.length();
		const edge = shadowAngle(range / lens.rsScene);
		const at = (where === 'front' ? 0.5 : 2) * range;
		_side.set(0, 1, 0).cross(toHole).normalize();
		this.marker.position
			.copy(camera.position)
			.addScaledVector(toHole.normalize(), at * Math.cos(edge))
			.addScaledVector(_side, at * Math.sin(edge));
		this.marker.scale.setScalar(at * Math.tan(MARKER_SHADOWS * edge));
		this.marker.quaternion.copy(camera.quaternion);
	}

	private drawOrbit(jd: number): void {
		const star = this.star;
		const centre = star?.orbitCenterId ? this.bodies.get(star.orbitCenterId) : undefined;
		const from = centre && this.place(centre, jd);
		if (!star?.orbitElements || !from) return;
		if (!this.orbit.visible) {
			const points: number[] = [];
			for (let k = 0; k < ORBIT_POINTS; k++) {
				const offset = elementsOffset(star.data, this.jd(k / ORBIT_POINTS));
				if (typeof offset !== 'string') points.push(...offset);
			}
			this.orbit.geometry.setAttribute('position', new Float32BufferAttribute(points, 3));
			this.orbit.visible = true;
		}
		this.orbit.position.set(
			from[0] - this.focus[0],
			from[1] - this.focus[1],
			from[2] - this.focus[2]
		);
	}

	/** True when nothing loads or fades: a screenshot shows the final frame. */
	get settled(): boolean {
		const loading = this.starfield.stats().loading > 0 || this.starfield.busy();
		return !!this.star?.orbitElements && !this.systems.fading && !loading;
	}

	/** What draws, for the page's readout. */
	get state(): string {
		const stats = this.starfield.stats();
		return [
			this.layer.drawn ? 'hole drawn' : 'no hole drawn',
			this.star?.orbitElements ? 'companion on its orbit' : 'companion not placed',
			`${stats.drawnPoints.toLocaleString('en')} stars`
		].join(' · ');
	}

	dispose(): void {
		this.layer.dispose();
		this.starfield.dispose();
		this.orbit.removeFromParent();
		this.orbit.geometry.dispose();
		this.orbit.material.dispose();
		this.marker.removeFromParent();
		this.marker.geometry.dispose();
		this.marker.material.dispose();
	}
}
