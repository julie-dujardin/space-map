/**
 * The nebulae of their render trees (`tree.ts`), the Galaxy's and the
 * Magellanic Clouds': their sprites in the glow, their 3D shapes
 * (`shapes.ts`), their labels and their picking. Each is the Gaussian of its
 * catalogue ellipse (`geometry.ts`).
 *
 * A nebula with a render brightness draws a sprite; the export gives one only
 * where a measured flux is corrected for extinction. The glow draws the rest
 * already, or nothing does. A nebula with a 3D shape hands its sprite over to
 * the shape as the camera nears it, once the shape draws. Every nebula with a
 * size takes a label once its ellipse is a few pixels across, also when it is
 * the focus, and a click where no star takes it. A cloud, dark or molecular,
 * takes its label only as the focus: thousands of them are named by catalogue
 * number alone. A nebula that draws light
 * takes its label under the ellipse once the ellipse is taller than it, off
 * its brightest part.
 *
 * Sprites and shapes draw only through a glow that draws them, so with none no
 * shape loads. Their colour follows the mode of the map's pill, which shows
 * while a change of colour would show in the view (`seen.ts`).
 */

import { Group, MathUtils, Matrix3, Vector3, type PerspectiveCamera, type Scene } from 'three';
import { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { host } from '#lib/host.ts';
import {
	acceptedBodyLabelRects,
	dimmedHaloRects,
	isScreenOccluded
} from '#lib/scene/label/culling.ts';
import { attachCanvasForwarders } from '#lib/scene/label/forward.ts';
import { onLinkTap } from '#lib/scene/objects/tap-not-drag.ts';
import {
	cullLabels,
	LABEL_CLICK_SHARE,
	LABEL_MIN_SHARE,
	UNMEASURED_LABEL_PX,
	type LabelBox
} from '#lib/scene/constellations/constellations.ts';
import { BANDS, handoverShare, type Bands, type GaussianSet } from '#lib/scene/glow/regions.ts';
import type { MilkyWayGlow } from '#lib/scene/glow/milky-way.ts';
import { PC_SCENE, sceneToTree, treeToScene } from '#lib/scene/starfield/tree.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { liveScreenOccluders } from '#lib/scene/visibility/update.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { insideEllipse, nebulaAxes, planeCovariance, principal, type Covariance } from './geometry';
import type { NebulaNode, NebulaTree } from './tree';
import type { ShapeDraw, ShapeLayer, ShapedNebula } from './shapes';
import { inEachColour, type NebulaColour } from './colour';
import { shapeShows, spriteShows, type SeenView } from './seen';
import '#lib/scene/label/label.css';

/** The classes whose rows take a label only as the focus. */
const FOCUS_LABEL_CLASSES = ['dark_nebula', 'molecular_cloud'];
/** A label shows once the catalogue's ellipse is this wide on screen. */
const LABEL_MIN_PX = 8;
/** The largest ellipses on screen that may take a label. */
const MAX_LABELS = 40;
/** The text box of an 11px label. */
const LABEL_HALF_HEIGHT_PX = 7;
/** Between an ellipse's lower edge and the label under it. */
const LABEL_GAP_PX = 2;
/** The catalogue's ellipse is two sigma. */
const ELLIPSE_SIGMA = 2;
/** Inside this many sigma the camera is in the nebula, which then takes no click. */
const INSIDE_SIGMA = 1;

/** The rows of the loaded nodes, on scene axes in scene units from the barycentre. */
interface Rows {
	nodes: readonly NebulaNode[];
	node: Uint16Array;
	row: Uint32Array;
	at: Float64Array;
	/** Three axes per row, each the unit axis times its sigma. */
	axes: Float64Array;
	sized: Uint8Array;
	/** 1 where it draws light: a sprite, or a shape that draws. */
	drawn: Uint8Array;
	/** The largest sigma. */
	sigma: Float64Array;
	/** The sprite's display flux at 10 pc, 0 for none. */
	light: Float64Array;
	/** The sprite's handover scale, pc, 0 for none. */
	handover: Float64Array;
	/** Past this distance it neither shows nor takes a click. */
	range: Float64Array;
	/** 1 where it takes a label only as the focus. */
	focusLabel: Uint8Array;
}

/** A row as the camera sees it. */
interface SeenRow {
	index: number;
	/** Pixels from the top left of the view. */
	x: number;
	y: number;
	/** In pixels², null with no size. */
	covariance: Covariance | null;
	/** Width of the catalogue's ellipse along its major axis, px. */
	widthPx: number;
	/** The camera is inside the ellipsoid. */
	inside: boolean;
	/** From the camera, pc. */
	distance: number;
}

interface NebulaLabel {
	object: CSS2DObject;
	box: LabelBox;
	width: number;
}

/** Takes the ID of a picked nebula, once its ID file is in. */
export type NebulaSelect = (id: Promise<number>) => void;

const NO_ROWS: Rows = {
	nodes: [],
	node: new Uint16Array(0),
	row: new Uint32Array(0),
	at: new Float64Array(0),
	axes: new Float64Array(0),
	sized: new Uint8Array(0),
	drawn: new Uint8Array(0),
	sigma: new Float64Array(0),
	light: new Float64Array(0),
	handover: new Float64Array(0),
	range: new Float64Array(0),
	focusLabel: new Uint8Array(0)
};

const ZERO_AXES: readonly number[] = new Array(9).fill(0);
const NO_DRAWS: readonly ShapeDraw[] = [];
const _rotation = new Matrix3();
const _v = new Vector3();
const _a = new Vector3();

/** How far under the centre of its ellipse a label's centre sits, px: under
 *  the ellipse's lower edge where the nebula draws light and the ellipse is
 *  taller than the label, else 0. Unlit, the centre marks it best. */
export function labelDrop(covariance: Covariance | null, drawn: boolean): number {
	const half = drawn && covariance ? ELLIPSE_SIGMA * Math.sqrt(covariance[2]) : 0;
	return half > LABEL_HALF_HEIGHT_PX ? half + LABEL_GAP_PX + LABEL_HALF_HEIGHT_PX : 0;
}

export class NebulaLayer {
	private rows: Rows = NO_ROWS;
	private seen: SeenRow[] = [];
	/** The seen rows that may take a label, widest first. */
	private labelled: SeenRow[] = [];
	private epochs: number[] = [];
	private shapesEpoch = -1;
	/** What the last `see` saw from; it runs again only when this changes. */
	private readonly seenFrom = new Float64Array(36);
	private readonly viewNow = new Float64Array(36);
	private sprites: GaussianSet | null = null;
	/** The sprites' bands in each colour; null where they take the glow's. */
	private spriteColours: Record<NebulaColour, Bands> | null = null;
	private spritesSentTo: unknown = null;
	private shapeDraws: readonly ShapeDraw[] = [];
	private shapesSentTo: unknown = null;
	private readonly labels = new Map<string, NebulaLabel>();
	private readonly group = new Group();

	constructor(
		private readonly ctx: ContextManager,
		scene: Scene,
		private readonly mapLayer: number,
		private readonly canvas: HTMLCanvasElement,
		private readonly trees: readonly NebulaTree[],
		private readonly shapes: ShapeLayer,
		private readonly glow: () => MilkyWayGlow | null,
		private readonly onSelect: NebulaSelect
	) {
		this.group.name = 'nebula-labels';
		scene.add(this.group);
	}

	/**
	 * Per drawn frame. `focus` is the focus in scene units from the
	 * barycentre and `focusId` its scene ID. `selectable` says whether a click
	 * may take a nebula.
	 */
	update(
		camera: PerspectiveCamera,
		focus: Vec3,
		focusId: string | undefined,
		share: number,
		viewportH: number,
		selectable: boolean,
		nowMs: number
	): void {
		const cam: Vec3 = [
			camera.position.x + focus[0],
			camera.position.y + focus[1],
			camera.position.z + focus[2]
		];
		const at = sceneToTree(...cam);
		if (share > 0) for (const tree of this.trees) tree.update(at, nowMs);
		let changed = this.refresh();
		const glow = this.glow();
		const drawn = share > 0 ? (glow?.nebulaGlow() ?? null) : null;
		const p = camera.projectionMatrix.elements;
		// Pixels per radian at the view's centre, and the view's cone to its corners.
		const pxPerRad = (p[5] * viewportH) / 2;
		camera.getWorldDirection(_v);
		const axis = sceneToTree(_v.x, _v.y, _v.z);
		const length = Math.hypot(...axis);
		const corner = Math.hypot(1 / p[0], 1 / p[5]);
		const cone = {
			axis: axis.map((c) => c / length) as Vec3,
			cosHalf: 1 / Math.hypot(1, corner)
		};
		const draws = drawn ? this.shapes.update(at, pxPerRad, cone, drawn.shapes) : NO_DRAWS;
		// A shape began or stopped drawing: its sprite hands over, or takes back.
		changed = this.refresh() || changed;
		if (glow !== this.spritesSentTo) {
			glow?.setNebulae(
				this.sprites ? { set: this.sprites, bands: this.shapes.spriteBands() } : null
			);
			this.spritesSentTo = glow;
		}
		if (draws !== this.shapeDraws || glow !== this.shapesSentTo) {
			glow?.setShapes(draws);
			this.shapeDraws = draws;
			this.shapesSentTo = glow;
		}
		if (share <= 0) {
			this.seen = [];
			this.labelled = [];
			this.seenFrom.fill(NaN);
		} else if (this.moved(camera, cam, viewportH) || changed) {
			this.see(camera, cam, viewportH);
		}
		const view: SeenView | null = drawn && { cam: at, cone, pxPerRad, glow: drawn };
		const shown =
			!!view &&
			(draws.some((draw) => shapeShows(draw, view)) ||
				this.spriteSeen(view, viewportH * camera.aspect, viewportH));
		if (this.ctx.nebulaColoursShown !== shown) this.ctx.nebulaColoursShown = shown;
		const labelShare = this.ctx.layers.isVisible('labels') ? share : 0;
		this.placeLabels(camera, cam, viewportH, labelShare, selectable, focusId);
	}

	/**
	 * The nebula under a click, in pixels from the top left of the view: the
	 * nearest centre within `radiusPx`, else the smallest ellipse that holds the
	 * click. A centre wins over an ellipse, so a small nebula in a large one
	 * stays reachable. Null for none.
	 */
	pick(x: number, y: number, radiusPx: number): Promise<number> | null {
		let near: SeenRow | null = null;
		let nearest = radiusPx;
		let holding: SeenRow | null = null;
		let smallest = Infinity;
		for (const seen of this.seen) {
			if (seen.inside) continue;
			const dx = x - seen.x;
			const dy = y - seen.y;
			const off = Math.hypot(dx, dy);
			if (off <= nearest) {
				near = seen;
				nearest = off;
			}
			const { covariance } = seen;
			if (!covariance || !insideEllipse(covariance, dx, dy, ELLIPSE_SIGMA)) continue;
			const [major, minor] = principal(covariance);
			const area = major * minor;
			if (area < smallest) {
				holding = seen;
				smallest = area;
			}
		}
		const best = near ?? holding;
		if (!best) return null;
		const node = this.rows.nodes[this.rows.node[best.index]];
		return node.tree.id(node.name, this.rows.row[best.index]);
	}

	/** True while a node or an ID file loads. */
	busy(): boolean {
		return this.trees.some((tree) => tree.busy());
	}

	dispose(): void {
		for (const tree of this.trees) tree.dispose();
		this.glow()?.setNebulae(null);
		this.glow()?.setShapes(NO_DRAWS);
		this.shapes.dispose();
		for (const label of this.labels.values()) label.object.element.remove();
		this.labels.clear();
		this.group.removeFromParent();
	}

	/** Read the rows again when the trees' nodes or the shapes' index, colour
	 *  or readiness change. True when they did. */
	private refresh(): boolean {
		const loaded = this.trees.map((tree) => tree.loaded());
		const shapesEpoch = this.shapes.epoch;
		const same = loaded.every(({ epoch }, t) => epoch === this.epochs[t]);
		if (same && shapesEpoch === this.shapesEpoch) return false;
		this.epochs = loaded.map(({ epoch }) => epoch);
		this.shapesEpoch = shapesEpoch;
		const nodes = loaded.flatMap((tree) => tree.nodes);
		let n = 0;
		for (const node of nodes) n += node.container.rows;
		const rows: Rows = {
			nodes,
			node: new Uint16Array(n),
			row: new Uint32Array(n),
			at: new Float64Array(3 * n),
			axes: new Float64Array(9 * n),
			sized: new Uint8Array(n),
			drawn: new Uint8Array(n),
			sigma: new Float64Array(n),
			light: new Float64Array(n),
			handover: new Float64Array(n),
			range: new Float64Array(n),
			focusLabel: new Uint8Array(n)
		};
		const at: number[] = [];
		const axes: number[] = [];
		const light: number[] = [];
		const handover: number[] = [];
		const shaped: ShapedNebula[] = [];
		let i = 0;
		for (const [k, { tree, container, origin, pcPerUnit, ids }] of nodes.entries()) {
			const classes = container.uint8('class');
			const focusOnly = tree.classCodes(FOCUS_LABEL_CLASSES);
			const [x, y, z, size, minor, angle, mag, range] = [
				'x',
				'y',
				'z',
				'size',
				'minor',
				'angle',
				'mag',
				'range'
			].map((c) => container.float32(c));
			const [ox, oy, oz] = origin;
			const u = pcPerUnit;
			for (let r = 0; r < container.rows; r++, i++) {
				const place: Vec3 = [ox + x[r] * u, oy + y[r] * u, oz + z[r] * u];
				const id = ids?.id[r];
				const file = id ? this.shapes.fileOf(id) : undefined;
				const lit = Number.isFinite(mag[r]);
				rows.drawn[i] = lit || (id && file && this.shapes.ready(id)) ? 1 : 0;
				// The handover's scale is the catalogue's semi-major axis.
				if (id && file) shaped.push({ id, file, at: place, scale: size[r] * u, sprite: lit });
				const shape = nebulaAxes(place, size[r] * u, minor[r] * u, angle[r]);
				rows.node[i] = k;
				rows.row[i] = r;
				rows.focusLabel[i] = focusOnly.has(classes[r]) ? 1 : 0;
				rows.range[i] = range[r] * u * PC_SCENE;
				treeToScene(place[0], place[1], place[2], _a).toArray(rows.at, 3 * i);
				const sprite = shape ? [...shape.a, ...shape.b, ...shape.c] : ZERO_AXES;
				if (shape) {
					rows.sized[i] = 1;
					for (let j = 0; j < 3; j++) {
						treeToScene(sprite[3 * j], sprite[3 * j + 1], sprite[3 * j + 2], _a);
						_a.toArray(rows.axes, 9 * i + 3 * j);
						rows.sigma[i] = Math.max(rows.sigma[i], _a.length());
					}
				}
				if (!lit) continue;
				rows.light[i] = 10 ** (-0.4 * mag[r]);
				rows.handover[i] = id && this.shapes.ready(id) ? size[r] * u : 0;
				at.push(...place);
				axes.push(...sprite);
				light.push(rows.light[i]);
				handover.push(rows.handover[i]);
			}
		}
		this.rows = rows;
		this.spriteColours = inEachColour((mode) => this.shapes.spriteBands(mode));
		this.shapes.setNebulae(shaped);
		// The glow's sprites are on tree axes, in pc, each its light in every band.
		const weights = new Float32Array(BANDS * light.length);
		light.forEach((l, j) => weights.fill(l, BANDS * j, BANDS * j + BANDS));
		this.sprites = light.length
			? {
					at: new Float32Array(at),
					axes: new Float32Array(axes),
					weights,
					handover: new Float32Array(handover)
				}
			: null;
		this.spritesSentTo = null;
		return true;
	}

	/** Whether the view changed since the last `see`. */
	private moved(camera: PerspectiveCamera, cam: Vec3, viewportH: number): boolean {
		const now = this.viewNow;
		now.set(cam);
		now[3] = viewportH;
		now.set(camera.matrixWorldInverse.elements, 4);
		now.set(camera.projectionMatrix.elements, 20);
		let same = true;
		for (let k = 0; k < now.length; k++) {
			if (this.seenFrom[k] !== now[k]) {
				same = false;
				this.seenFrom[k] = now[k];
			}
		}
		return !same;
	}

	/** Each row in range and in front of the camera, on screen, and those of
	 *  them that may take a label. */
	private see(camera: PerspectiveCamera, cam: Vec3, viewportH: number): void {
		const { rows } = this;
		_rotation.setFromMatrix4(camera.matrixWorldInverse);
		const p = camera.projectionMatrix.elements;
		const width = viewportH * camera.aspect;
		const sx = (p[0] * width) / 2;
		const sy = (p[5] * viewportH) / 2;
		const out: SeenRow[] = [];
		const view: Vec3[] = [
			[0, 0, 0],
			[0, 0, 0],
			[0, 0, 0]
		];
		const n = rows.range.length;
		for (let i = 0; i < n; i++) {
			const dx = rows.at[3 * i] - cam[0];
			const dy = rows.at[3 * i + 1] - cam[1];
			const dz = rows.at[3 * i + 2] - cam[2];
			const distance = Math.hypot(dx, dy, dz);
			if (distance > rows.range[i]) continue;
			_v.set(dx, dy, dz).applyMatrix3(_rotation);
			if (_v.z >= 0) continue;
			const ux = _v.x / -_v.z;
			const uy = _v.y / -_v.z;
			const px = ((p[0] * ux - p[8] + 1) / 2) * width;
			const py = ((1 - (p[5] * uy - p[9])) / 2) * viewportH;
			// Far off the view's axis the projected ellipse is no longer the
			// nebula's: it grows without bound and would take clicks across the view.
			if (px < -width || px > 2 * width || py < -viewportH || py > 2 * viewportH) continue;
			let covariance: Covariance | null = null;
			let widthPx = 0;
			if (rows.sized[i]) {
				for (let j = 0; j < 3; j++) {
					_a.fromArray(rows.axes, 9 * i + 3 * j).applyMatrix3(_rotation);
					view[j][0] = _a.x;
					view[j][1] = _a.y;
					view[j][2] = _a.z;
				}
				const [xx, xy, yy] = planeCovariance([_v.x, _v.y, _v.z], view);
				// On screen, y grows down.
				covariance = [xx * sx * sx, -xy * sx * sy, yy * sy * sy];
				widthPx = 2 * ELLIPSE_SIGMA * Math.sqrt(principal(covariance)[0]);
			}
			const inside = distance < INSIDE_SIGMA * rows.sigma[i];
			out.push({
				index: i,
				x: px,
				y: py,
				covariance,
				widthPx,
				inside,
				distance: distance / PC_SCENE
			});
		}
		this.seen = out;
		this.labelled = out
			.filter(
				(seen) =>
					!seen.inside &&
					seen.widthPx >= LABEL_MIN_PX &&
					seen.x >= 0 &&
					seen.x <= width &&
					seen.y >= 0 &&
					seen.y <= viewportH
			)
			.sort((a, b) => b.widthPx - a.widthPx);
	}

	/** Whether a sprite on screen shows (`spriteShows`). */
	private spriteSeen(view: SeenView, width: number, height: number): boolean {
		const { rows, spriteColours } = this;
		if (!spriteColours) return false;
		for (const seen of this.seen) {
			const i = seen.index;
			const light = rows.light[i];
			const onScreen = seen.x >= 0 && seen.x <= width && seen.y >= 0 && seen.y <= height;
			if (!light || seen.inside || !onScreen || !seen.covariance) continue;
			const d = seen.distance;
			// The fades of regions.ts: near the camera, and as its shape takes over.
			const kept =
				MathUtils.smoothstep(d / (rows.sigma[i] / PC_SCENE), 1, 3) *
				handoverShare(d, rows.handover[i]);
			const place = sceneToTree(rows.at[3 * i], rows.at[3 * i + 1], rows.at[3 * i + 2]);
			const variances = principal(seen.covariance);
			if (spriteShows(spriteColours, light, place, d, variances, kept, view)) return true;
		}
		return false;
	}

	private placeLabels(
		camera: PerspectiveCamera,
		cam: Vec3,
		viewportH: number,
		share: number,
		selectable: boolean,
		focusId: string | undefined
	): void {
		this.group.visible = share >= LABEL_MIN_SHARE;
		const width = viewportH * camera.aspect;
		const wanted = this.group.visible ? this.labelled : [];
		const kept = new Map<string, NebulaLabel>();
		const boxes: LabelBox[] = [];
		const order: NebulaLabel[] = [];
		const reach = Math.sqrt(camera.near * camera.far);
		const opacity = share.toFixed(2);
		// A faint label, or one where clicks may not take a nebula, lets the click through.
		const pointerEvents = selectable && share >= LABEL_CLICK_SHARE ? '' : 'none';
		const { rows } = this;
		for (const seen of wanted) {
			if (kept.size >= MAX_LABELS) break;
			const node = rows.nodes[rows.node[seen.index]];
			const row = rows.row[seen.index];
			const name = node.ids?.name.get(row);
			const id = node.ids?.id[row];
			if (!name || !id) continue;
			if (rows.focusLabel[seen.index] && extrasolarObjectId(id) !== focusId) continue;
			const key = `${node.tree.name}/${node.name}:${row}`;
			const label = this.labels.get(key) ?? this.makeLabel(name, id);
			kept.set(key, label);
			const drop = labelDrop(seen.covariance, rows.drawn[seen.index] === 1);
			const { style } = label.object.element;
			style.opacity = opacity;
			style.pointerEvents = pointerEvents;
			style.marginTop = `${drop}px`;
			_a.fromArray(rows.at, 3 * seen.index)
				.sub(_v.set(...cam))
				.normalize();
			label.object.position.copy(camera.position).addScaledVector(_a, reach);
			label.width ||= label.object.element.offsetWidth;
			const half = (label.width || UNMEASURED_LABEL_PX) / 2;
			const y = seen.y + drop;
			const box = label.box;
			box.left = seen.x - half;
			box.right = seen.x + half;
			box.top = y - LABEL_HALF_HEIGHT_PX;
			box.bottom = y + LABEL_HALF_HEIGHT_PX;
			box.inView = box.right > 0 && box.left < width && box.bottom > 0 && box.top < viewportH;
			box.occluded = behindBody(box);
			boxes.push(box);
			order.push(label);
		}
		for (const [key, label] of this.labels) {
			if (kept.has(key)) continue;
			label.object.removeFromParent();
			label.object.element.remove();
		}
		this.labels.clear();
		for (const [key, label] of kept) this.labels.set(key, label);
		cullLabels(boxes, [acceptedBodyLabelRects, dimmedHaloRects]);
		for (const label of order) {
			const { box, width } = label;
			// Laid out once whatever it meets, or a hidden label is never measured.
			label.object.visible = box.shown || (box.inView && !box.occluded && width === 0);
		}
	}

	private makeLabel(name: string, id: number): NebulaLabel {
		const element = document.createElement('a');
		element.className = 'scene-nebula-label';
		element.dir = 'auto';
		element.textContent = name;
		element.draggable = false;
		element.tabIndex = -1;
		const href = host().bodyHref(extrasolarObjectId(id), name);
		if (href) element.href = href;
		attachCanvasForwarders(element, this.canvas, false);
		onLinkTap(element, () => this.onSelect(Promise.resolve(id)));
		const object = new CSS2DObject(element);
		object.layers.set(this.mapLayer);
		this.group.add(object);
		return {
			object,
			width: 0,
			box: {
				left: 0,
				right: 0,
				top: 0,
				bottom: 0,
				inView: false,
				occluded: false,
				shown: false
			}
		};
	}
}

/** A label lies past every body, so any corner of its text can reach a limb. */
function behindBody({ left, right, top, bottom }: LabelBox): boolean {
	const hides = (x: number, y: number) => isScreenOccluded(x, y, Infinity, '', liveScreenOccluders);
	return hides(left, top) || hides(right, top) || hides(left, bottom) || hides(right, bottom);
}
