/**
 * The black hole that the scene draws: of the holes it is given, the nearest
 * one whose lens shows. It gets the shadow quad, and the starfield gets its
 * lens. Farther than `lensRange` a hole draws nothing, but one with a disk
 * draws at any distance: its disk is then a star point.
 *
 * The quad fades a shadow under a pixel by its area, and the starfield turns
 * the lens off under a quarter pixel of Einstein angle, so the range has no
 * edge to see.
 *
 * The Milky Way's glow behind the hole draws lensed too, through the quad
 * (`updateSky`, `glow/lensed.ts`). Nothing else of the sky does.
 */
import { type Object3D, type PerspectiveCamera, Vector3 } from 'three';
import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { EDGE_SHIFT_PX, pixelAngle, type StarLens } from '#lib/scene/starfield/lens.ts';
import type { StarUniforms } from '#lib/scene/starfield/material.ts';
import { HOLE_RENDER_ORDER } from '#lib/scene/starfield/starfield.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import type { DrawnSky } from './background.ts';
import type { DeflectionFormat } from './deflection-table.ts';
import { type DiskModel, diskModel, type DiskRecord } from './disk.ts';
import { BlackHoleQuad, type DiskOrders } from './hole-quad.ts';
import { imageTexture } from './image-glsl.ts';

/** Camera distance (Schwarzschild radii) under which the image table is
 *  built, ahead of the 10,400 where a 1 mrad pixel starts to read it. */
const TABLE_AHEAD_RS = 1e5;

/** The farthest (scene units) that the lens of a hole of `rsScene` shows on a
 *  view of `pixel` rad a device pixel: its Einstein angle `√(2 r_s / D)` is
 *  `EDGE_SHIFT_PX` pixels. */
export function lensRange(rsScene: number, pixel: number): number {
	return (2 * rsScene) / (EDGE_SHIFT_PX * pixel) ** 2;
}

/** The hole of `holes` to draw from `camera` (floating-origin scene, as
 *  `focus` is its origin): the nearest that has a disk or is inside its lens
 *  range, or null. */
export function nearestHole(
	holes: readonly StarAnchor[],
	camera: Vector3,
	focus: Readonly<Vec3>,
	pixel: number
): { hole: StarAnchor; at: Readonly<Vec3>; distance: number } | null {
	let best: { hole: StarAnchor; at: Readonly<Vec3>; distance: number } | null = null;
	for (const hole of holes) {
		const at = hole.drawnAt ?? hole.scene;
		if (!hole.holeRsKm || !at) continue;
		const distance = Math.hypot(
			at[0] - focus[0] - camera.x,
			at[1] - focus[1] - camera.y,
			at[2] - focus[2] - camera.z
		);
		if (!hole.holeDisk && distance > lensRange(kmToScene(hole.holeRsKm), pixel)) continue;
		if (!best || distance < best.distance) best = { hole, at, distance };
	}
	return best;
}

const eye = new Vector3();

export class BlackHoleLayer {
	private quad: BlackHoleQuad | null = null;
	/** The lens that the starfield has, or null. Its position is the quad's. */
	private lens: StarLens | null = null;
	private readonly disks = new WeakMap<DiskRecord, { rsKm: number; model: DiskModel | null }>();

	constructor(
		private readonly parent: Object3D,
		private readonly starfield: {
			setLens(lens: StarLens | null): void;
			readonly pointUniforms: StarUniforms;
			readonly glow: { lensed(past: number): DrawnSky | null } | null;
		},
		private readonly format: DeflectionFormat
	) {}

	private readonly glow = (past: number): DrawnSky | null =>
		this.starfield.glow?.lensed(past) ?? null;

	private disk(hole: StarAnchor, at: Readonly<Vec3>): DiskModel | null {
		const record = hole.holeDisk;
		if (!record) return null;
		const rsKm = hole.holeRsKm!;
		const held = this.disks.get(record);
		if (held?.rsKm === rsKm) return held.model;
		const model = diskModel(record, rsKm, hole.scene ?? at);
		this.disks.set(record, { rsKm, model });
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
	 * buffer's height. `secondImages`, `diskOrders`: the render tier's.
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
		const found = nearestHole(holes, camera.getWorldPosition(eye), focus, pixel);
		if (!found) {
			if (this.quad) this.quad.mesh.visible = false;
			if (this.lens) this.starfield.setLens((this.lens = null));
			return;
		}
		const rsScene = kmToScene(found.hole.holeRsKm!);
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
		quad.setDisk(this.disk(found.hole, found.at), diskOrders, {
			uniforms: this.starfield.pointUniforms,
			focused: found.hole === focused
		});
		quad.update(camera, heightPx, found.hole.light ?? 1);
		if (found.distance < TABLE_AHEAD_RS * rsScene) imageTexture();
		if (!this.lens) {
			this.lens = { position: quad.mesh.position, rsScene, secondImages };
			this.starfield.setLens(this.lens);
		}
		this.lens.rsScene = rsScene;
		this.lens.secondImages = secondImages;
	}

	/** The glow's lensed image for the hole that `update` drew. Per frame,
	 *  after the starfield's update: the glow it shows is then this frame's,
	 *  and one taken before can be freed by the render. */
	updateSky(camera: PerspectiveCamera, heightPx: number): void {
		if (this.quad?.mesh.visible) this.quad.updateSky(camera, heightPx, this.glow);
	}

	dispose(): void {
		if (this.lens) this.starfield.setLens(null);
		this.lens = null;
		this.quad?.mesh.removeFromParent();
		this.quad?.dispose();
		this.quad = null;
	}
}
