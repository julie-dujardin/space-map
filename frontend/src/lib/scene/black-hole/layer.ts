/**
 * The black hole that the scene draws, one at a time (`nearestHole`): it gets
 * the shadow quad, and the starfield gets its lens. The camera often stays by
 * a hole once the focus has moved on, so the layer keeps the hole it drew
 * last (`KeptHole`). A hole on a drawn pair is given while the camera is in
 * its lens range anyway (`FocusedStarSystem`): this keeps one with no pair.
 *
 * The quad fades a shadow under a pixel by its area, and the starfield turns
 * the lens off under a quarter pixel of Einstein angle, so the range has no
 * edge to see. A neutron star draws as a hole with a surface (`surface.ts`).
 * With no measured light it is a star point of its surface at any distance,
 * as a disk is. With measured light the starfield draws its point as an
 * exact star (`hasStarPoint`), which fades while the quad draws the star.
 *
 * The Milky Way's glow behind the hole draws lensed too, through the quad
 * (`updateSky`, `glow/lensed.ts`), with its H II regions and nebulae
 * (`glow/held-regions.ts`). Nothing else of the sky does.
 */
import { type Object3D, type PerspectiveCamera, Vector3 } from 'three';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { pixelAngle, type StarLens } from '#lib/scene/starfield/lens.ts';
import type { StarUniforms } from '#lib/scene/starfield/material.ts';
import { HOLE_RENDER_ORDER } from '#lib/scene/starfield/starfield.ts';
import type { BodyIndex } from '#lib/scene/state/bodies.svelte.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import type { DrawnSky } from './background.ts';
import type { DeflectionFormat } from './deflection-table.ts';
import { type DiskModel, diskDraws, diskModel, type DiskRecord } from './disk.ts';
import { lensRange } from './hole.ts';
import { hasStarPoint, type NeutronStar } from './compact.ts';
import { BlackHoleQuad, type DiskOrders } from './hole-quad.ts';
import { imageTexture } from './image-glsl.ts';
import { SurfaceModel } from './surface.ts';

/** Camera distance (Schwarzschild radii) under which the image table is
 *  built, ahead of the 10,400 where a 1 mrad pixel starts to read it. */
const TABLE_AHEAD_RS = 1e5;

/** Where the disk of a kept hole starts to dim at the nearest, in its lens
 *  ranges. */
const KEPT_DIM_FROM = 0.5;

/** The hole drawn last from inside its lens range. Its disk dims out from
 *  `dimFrom` lens ranges, the farther of where it was let go and
 *  `KEPT_DIM_FROM`, so that its light goes on from what it was. */
export interface KeptHole {
	hole: StarAnchor;
	dimFrom: number;
}

/** A hole that draws: its centre in the scene (barycentre origin), its
 *  distance from the camera and its lens range (scene units), the share of
 *  its disk's light that draws, and whether it was given or kept. */
export interface FoundHole {
	hole: StarAnchor;
	at: Readonly<Vec3>;
	distance: number;
	range: number;
	light: number;
	given: boolean;
}

/**
 * The hole to draw from `camera` (floating-origin scene, as `focus` is its
 * origin), or null. A hole of `holes` or `kept` that the camera is inside the
 * lens range of draws: `focused` first, else the nearest. With none, a hole
 * of `holes` whose disk draws, or a neutron star with no starfield point, is
 * a star point at any distance: `focused` first, else the nearest.
 */
export function nearestHole(
	holes: readonly StarAnchor[],
	camera: Vector3,
	focus: Readonly<Vec3>,
	pixel: number,
	{ focused, kept }: { focused?: StarAnchor; kept?: KeptHole | null } = {}
): FoundHole | null {
	const reach = (hole: StarAnchor, given: boolean): FoundHole | null => {
		const at = hole.drawnAt ?? hole.scene;
		if (!hole.lensRsKm || !at) return null;
		const distance = Math.hypot(
			at[0] - focus[0] - camera.x,
			at[1] - focus[1] - camera.y,
			at[2] - focus[2] - camera.z
		);
		const range = lensRange(kmToScene(hole.lensRsKm), pixel);
		const point =
			given &&
			((!!hole.neutronStar && !hasStarPoint(hole)) ||
				(hole.holeDisk && diskDraws(hole.holeDisk, hole.lensRsKm)));
		if (distance > range && !point) return null;
		return { hole, at, distance, range, light: hole.light ?? 1, given };
	};
	const rank = (found: FoundHole) =>
		(found.distance > found.range ? 2 : 0) + (found.hole === focused ? 0 : 1);
	const better = (found: FoundHole | null, than: FoundHole | null): FoundHole | null => {
		if (!found || !than) return found ?? than;
		const ahead = rank(found) - rank(than);
		return ahead < 0 || (ahead === 0 && found.distance < than.distance) ? found : than;
	};
	let best: FoundHole | null = null;
	for (const hole of holes) best = better(reach(hole, true), best);
	// Last, so that a kept hole that is given too draws as given.
	if (kept) best = better(reach(kept.hole, false), best);
	if (best && !best.given) {
		const t = Math.max(best.distance / best.range - kept!.dimFrom, 0) / (1 - kept!.dimFrom);
		best.light *= 1 - t * t * (3 - 2 * t);
	}
	return best;
}

const eye = new Vector3();

export class BlackHoleLayer {
	private quad: BlackHoleQuad | null = null;
	/** The lens that the starfield has, or null. Its position is the quad's. */
	private lens: StarLens | null = null;
	private kept: KeptHole | null = null;
	private readonly disks = new WeakMap<DiskRecord, { rsKm: number; model: DiskModel | null }>();
	private readonly surfaces = new WeakMap<NeutronStar, SurfaceModel>();

	constructor(
		private readonly parent: Object3D,
		private readonly starfield: {
			setLens(lens: StarLens | null): void;
			drawsExact(id: number): boolean;
			readonly pointUniforms: StarUniforms;
			readonly glow: { lensed(past: number): DrawnSky | null } | null;
		},
		private readonly format: DeflectionFormat,
		private readonly bodies: Pick<BodyIndex, 'pinExtrasolarFor'>
	) {}

	private disk(hole: StarAnchor, at: Readonly<Vec3>): DiskModel | null {
		const record = hole.holeDisk;
		if (!record) return null;
		const rsKm = hole.lensRsKm!;
		const held = this.disks.get(record);
		if (held?.rsKm === rsKm) return held.model;
		const model = diskModel(record, rsKm, hole.scene ?? at);
		this.disks.set(record, { rsKm, model });
		return model;
	}

	private surface(hole: StarAnchor): SurfaceModel | null {
		const star = hole.neutronStar;
		if (!star) return null;
		let model = this.surfaces.get(star);
		if (!model) {
			model = new SurfaceModel(star.drawnKm, hole.lensRsKm!, star.kelvin);
			this.surfaces.set(star, model);
		}
		return model;
	}

	/** The hole drawn this frame: its centre in the floating-origin scene and
	 *  its Schwarzschild radius in scene units. Null for none. */
	get drawn(): Readonly<StarLens> | null {
		return this.lens;
	}

	/**
	 * Per frame, before the starfield's update. `holes`: the black holes with
	 * a body. `focused`: the focused object's anchor, whose disk stays marked
	 * at any range. `focus`: the floating origin. `heightPx`: the drawing
	 * buffer's height. `secondImages`, `diskOrders`: the graphics options'.
	 */
	update(
		holes: readonly StarAnchor[],
		focused: StarAnchor | undefined,
		camera: PerspectiveCamera,
		focus: Readonly<Vec3>,
		heightPx: number,
		secondImages: boolean,
		diskOrders: DiskOrders
	): void {
		const pixel = pixelAngle(camera, heightPx);
		const found = nearestHole(holes, camera.getWorldPosition(eye), focus, pixel, {
			focused,
			kept: this.kept
		});
		this.keep(found);
		if (!found) {
			if (this.quad) this.quad.mesh.visible = false;
			if (this.lens) this.starfield.setLens((this.lens = null));
			return;
		}
		const rsScene = kmToScene(found.hole.lensRsKm!);
		if (!this.quad) {
			this.quad = new BlackHoleQuad(rsScene, null, this.format);
			this.quad.mesh.renderOrder = HOLE_RENDER_ORDER;
			this.parent.add(this.quad.mesh);
		}
		const quad = this.quad;
		quad.rsScene = rsScene;
		quad.mesh.visible = true;
		quad.mesh.position.set(found.at[0] - focus[0], found.at[1] - focus[1], found.at[2] - focus[2]);
		quad.mesh.updateMatrixWorld();
		quad.setSurface(this.surface(found.hole));
		quad.setDisk(this.disk(found.hole, found.at), diskOrders, {
			uniforms: this.starfield.pointUniforms,
			focused: found.hole === focused,
			elsewhere: this.starfield.drawsExact(found.hole.id)
		});
		quad.update(camera, heightPx, found.light);
		if (found.distance < TABLE_AHEAD_RS * rsScene) imageTexture();
		if (!this.lens) {
			this.lens = { position: quad.mesh.position, rsScene, secondImages, id: found.hole.id };
			this.starfield.setLens(this.lens);
		}
		this.lens.rsScene = rsScene;
		this.lens.id = found.hole.id;
		this.lens.secondImages = secondImages;
	}

	/** Keep the hole that `found` draws from inside its lens range. A far disk
	 *  point draws only with the kept hole out of its range, which lets it go. */
	private keep(found: FoundHole | null): void {
		const reach = found ? found.distance / found.range : Infinity;
		let kept = reach > 1 ? null : this.kept;
		// Strictly inside: a kept hole dims over (dimFrom, 1].
		if (found?.given && reach < 1) {
			const dimFrom = Math.max(KEPT_DIM_FROM, reach);
			if (kept?.hole === found.hole) kept.dimFrom = dimFrom;
			else kept = { hole: found.hole, dimFrom };
		}
		if (kept?.hole !== this.kept?.hole) {
			this.bodies.pinExtrasolarFor('hole', kept ? [extrasolarObjectId(kept.hole.id)] : []);
		}
		this.kept = kept;
	}

	/** The glow's lensed image for the hole that `update` drew. Per frame,
	 *  after the starfield's update: the glow it shows is then this frame's,
	 *  and one taken before can be freed by the render. */
	updateSky(camera: PerspectiveCamera, heightPx: number): void {
		if (this.quad?.mesh.visible) this.quad.updateSky(camera, heightPx, this.starfield.glow);
	}

	dispose(): void {
		if (this.lens) this.starfield.setLens(null);
		this.lens = null;
		this.keep(null);
		this.quad?.mesh.removeFromParent();
		this.quad?.dispose();
		this.quad = null;
	}
}
