/**
 * The stars, star clusters and galaxies that the view can pick for a halo
 * (`focus/view-promotion.ts`), from the name trees (`mw/label`, `gx/label`).
 * A name row is a candidate while its render row draws a dot under the drawn
 * limit of its render tree. It stands out by its apparent brightness from the
 * camera: its visibility range over its distance. An IAU name counts as
 * brighter than it is. A row of rank `name` (no IAU name and no object entry)
 * counts below every other row, so it fills only the places that they leave.
 * A halo is made from its row alone: its ID, its name in the reader's language
 * (`labels/x/{lang}`), its place and the radius of that place. A click on it
 * loads its object.
 */

import { Matrix4, Sphere } from 'three';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { GALAXY_TREE, MILKY_WAY_TREE } from '#lib/fetch/extrasolar/files.ts';
import { fetchLabels, type LabelMap } from '#lib/fetch/position/labels.ts';
import { getLocale } from '#lib/host.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { extrasolarData } from '#lib/scene/focus/star-focus.ts';
import type { ViewCandidate, ViewCone, ViewSource } from '#lib/scene/focus/view-promotion.ts';
import type { RowNode, RowTree } from './row-tree';
import type { StarfieldSystem } from './starfield';
import { PC_SCENE, boxDistance, sceneToTree, treeMatrixElements, treeToScene } from './tree';

/** Each name tree, and the render tree whose dots it names. */
export const LABEL_TREES: Readonly<Record<string, string>> = {
	'mw/label': MILKY_WAY_TREE,
	'gx/label': GALAXY_TREE
};

/** How many times brighter an IAU name counts: 3 mag. A score is a ratio of
 *  distances, so a magnitude is a fifth of its log. */
const IAU_BONUS = 10 ** (3 / 5);
/** A row of rank `name` scores this share of its ratio, which puts it under every other row. */
const NAME_ONLY = 1e-30;
/** No candidate is more than this many magnitudes fainter than the
 *  brightest in sight of its kind (`name` rank, or other): a halo marks
 *  what stands out. */
const DEPTH_MAG = 13;
const DEPTH = 10 ** (DEPTH_MAG / 5);
const NO_NAMES: LabelMap = new Map();

interface Row {
	key: string;
	name: string;
	score: number;
	scene: Vec3;
	/** The radius of the place, pc; 0 for none. */
	size: number;
	/** 1 for a row of rank `name`, else 0. */
	kind: number;
}

/** A loaded node in sight, and what prunes its rows. */
interface NodeInSight {
	node: RowNode;
	/** The camera in the tree's unit. */
	cam: Vec3;
	/** The camera's distance from the node's box, 0 inside it. */
	near: number;
	/** The largest score a row of the node can have. */
	bound: number;
	/** The least ratio of range to distance of a row that draws. */
	least: number;
	/** The rank of an IAU name, and of a name alone. */
	iau: number | undefined;
	plain: number | undefined;
}

const _scene = { x: 0, y: 0, z: 0 };
const _sphere = new Sphere();
const _clip = new Matrix4();
const _tree = new Matrix4();
const _elements: number[] = [];
/** The floor of each kind of row: a fraction of the brightest of the kind. */
const _depth = [0, 0];

export class RenderTreeCandidates implements ViewSource {
	/** The names in the reader's language. Null while they load. */
	private local: LabelMap | null = getLocale() === 'en' ? NO_NAMES : null;
	private readonly rows: Row[] = [];
	private readonly nodes: NodeInSight[] = [];

	constructor(
		private readonly starfield: Pick<StarfieldSystem, 'drawnLimit'>,
		/** The name trees, by their names in `LABEL_TREES`. */
		private readonly trees: readonly RowTree[]
	) {
		if (this.local) return;
		void fetchLabels('x')
			.catch((e: unknown) => {
				console.warn('[view] the extrasolar names did not load:', e);
				return NO_NAMES;
			})
			.then((names) => {
				this.local = names;
			});
	}

	candidates(cone: ViewCone, count: number, out: ViewCandidate[]): void {
		const nowMs = performance.now();
		const nodes = this.nodes;
		nodes.length = 0;
		const at = sceneToTree(...cone.camera);
		for (const tree of this.trees) {
			const limit = this.starfield.drawnLimit(LABEL_TREES[tree.name]);
			if (limit === null) continue;
			const entry = tree.entry;
			if (!entry) {
				// The first update fetches the entry.
				tree.update(at, nowMs);
				continue;
			}
			if (entry.range_limit_mag === undefined) continue;
			// A row draws while its range, scaled to the drawn limit, reaches the camera.
			const least = 10 ** ((entry.range_limit_mag - limit) / 5);
			tree.update(at, nowMs, 1 / least);
			const iau = entry.ranks?.iau;
			const plain = entry.ranks?.name;
			for (const node of tree.loaded().nodes) {
				const unit = node.pcPerUnit;
				const { centre, half, maxRange } = node.info;
				const c = treeToScene(...centre, _scene, unit);
				_sphere.center.set(c.x - cone.basis[0], c.y - cone.basis[1], c.z - cone.basis[2]);
				_sphere.radius = half * Math.sqrt(3) * PC_SCENE * unit;
				if (!cone.frustum.intersectsSphere(_sphere)) continue;
				const cam = sceneToTree(cone.camera[0], cone.camera[1], cone.camera[2], unit);
				const near = boxDistance(cam, centre, half);
				const bound = near > 0 ? (maxRange / near) * IAU_BONUS : Infinity;
				if (bound < least) continue;
				nodes.push({ node, cam, near, bound, least, iau, plain });
			}
		}
		// The brightest nodes first, so that the floor rises early and prunes the rest.
		nodes.sort((a, b) => b.bound - a.bound);

		const rows = this.rows;
		rows.length = 0;
		let floor = 0;
		_depth[0] = _depth[1] = 0;
		for (const { node, cam, near, bound, least, iau, plain } of nodes) {
			if (bound < floor) break;
			const unit = node.pcPerUnit;
			// Tree to clip space, through the floating-origin scene.
			const m = _clip.multiplyMatrices(
				cone.clip,
				_tree.fromArray(treeMatrixElements(cone.basis as Vec3, _elements, unit))
			).elements;
			const { container, ids } = node;
			if (!ids) continue;
			const xs = container.float32('x');
			const ys = container.float32('y');
			const zs = container.float32('z');
			const ranges = container.float32('range');
			const sizes = container.float32('size');
			const ranks = container.uint8('rank');
			const ox = node.origin[0] / unit;
			const oy = node.origin[1] / unit;
			const oz = node.origin[2] / unit;
			for (let row = 0; row < container.rows; row++) {
				const range = ranges[row];
				// Rows come by range, the largest first: none after this one is brighter from here.
				const most = range / near;
				if (
					near > 0 &&
					(most < least ||
						(most * IAU_BONUS < Math.max(floor, _depth[0]) &&
							most * NAME_ONLY < Math.max(floor, _depth[1])))
				)
					break;
				const x = ox + xs[row];
				const y = oy + ys[row];
				const z = oz + zs[row];
				const dx = x - cam[0];
				const dy = y - cam[1];
				const dz = z - cam[2];
				const ratio = range / Math.max(Math.sqrt(dx * dx + dy * dy + dz * dz), 1e-12);
				if (ratio < least) continue;
				const kind = ranks[row] === plain ? 1 : 0;
				const score = ratio * (kind ? NAME_ONLY : ranks[row] === iau ? IAU_BONUS : 1);
				if (score < Math.max(floor, _depth[kind])) continue;
				const w = m[3] * x + m[7] * y + m[11] * z + m[15];
				if (w <= 0) continue;
				const cx = m[0] * x + m[4] * y + m[8] * z + m[12];
				const cy = m[1] * x + m[5] * y + m[9] * z + m[13];
				if (cx < -w || cx > w || cy < -w || cy > w) continue;
				if (score / DEPTH > _depth[kind]) _depth[kind] = score / DEPTH;
				const s = treeToScene(x, y, z, _scene, unit);
				rows.push({
					key: extrasolarObjectId(ids.id[row]),
					name: ids.name.get(row) ?? '',
					score,
					scene: [s.x, s.y, s.z],
					size: sizes[row],
					kind
				});
				if (rows.length >= 2 * count) {
					rows.sort((a, b) => b.score - a.score);
					rows.length = count;
					floor = Math.max(floor, rows[count - 1].score);
				}
			}
		}
		rows.sort((a, b) => b.score - a.score);
		if (rows.length > count) rows.length = count;
		// The floors rose as the pass went: the first rows found can be below them.
		let kept = 0;
		for (const row of rows) if (row.score >= _depth[row.kind]) rows[kept++] = row;
		rows.length = kept;
		// A halo shows its name in the reader's language from the start.
		const local = this.local;
		if (!local) return;
		for (const { key, name, score, scene, size } of rows) {
			const data = extrasolarData(key, local.get(key)?.name || name);
			const body = {
				data,
				position: null,
				rowPlace: scene,
				...(size > 0 && { placeRadiusPc: size })
			};
			out.push({ body, scene, score });
		}
	}
}
