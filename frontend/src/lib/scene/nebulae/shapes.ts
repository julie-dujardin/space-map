/**
 * The 3D shapes of the nebulae (`docs/export-format/extrasolar.md`, "Shapes"):
 * each a set of Gaussians with a share of each band's flux, drawn in the glow
 * (`regions.ts`).
 *
 * A shape sits at its nebula's distance: at the point its header names, else
 * at its nebula's place. Its sky axes scale by that distance over the header's
 * `reference_distance_pc`, its depth only where the header says it scales
 * with distance. A band's light is its total flux seen from the Sun, at the
 * nebula's distance. Only a band that the renderer can light draws
 * (`drawnBands`), and a shape with none never loads again.
 *
 * Where its nebula draws a sprite, the shape takes over from it as the camera
 * nears (`handoverShare`): the sky from the Sun is the sprite's. The sprite
 * fades only while the shape is ready to draw (`ready`), so a shape that does
 * not load leaves its sprite whole. Where the nebula has no sprite, the shape
 * draws once it is a few pixels wide. A shape file loads only while it would
 * draw and is in the view, and a load stops when it no longer would.
 *
 * A split shape draws its coarse file, and an octant's detail file in place of
 * its coarse run where the coarse Gaussians grow to a few pixels in the view.
 * The glow's plan caps the Gaussians drawn at once: the octants that are
 * widest on screen take their detail first. A loaded detail stays while its
 * shape does, so a turn of the camera fetches nothing again.
 */

import { Matrix3 } from 'three';
import {
	ExtrasolarStaleError,
	extrasolarAllowed,
	fetchExtrasolarMetadata,
	type ExtrasolarShapes
} from '#lib/fetch/extrasolar/files.ts';
import { fetchShape, type ShapeFile, type ShapeHeader } from '#lib/fetch/extrasolar/nebulae.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import {
	BANDS,
	HANDOVER_FAR,
	handoverShare,
	type Bands,
	type GaussianSet
} from '#lib/scene/glow/regions.ts';
import { icrsToTree, type Vec3 } from '#lib/scene/starfield/tree.ts';
import { bandLight, drawnBands, spriteBands, type LineTable, type NebulaColour } from './colour';
import { skyAxes } from './geometry';

/** A nebula without a sprite loads its shape once its semi-major axis is this
 *  many pixels. */
const LOAD_PX = 3;
/** A nebula with a sprite loads its shape from this many times the handover's
 *  far end, so the shape is in when the handover starts. */
const PRELOAD = 1.1;
/** An octant's detail draws once its coarse Gaussians are this many pixels. */
const DETAIL_PX = 4;
/** A file stays until its want falls this far past where it loads. */
const KEEP = 1.25;
const FETCHES = 2;
/** A shape's reach for the view test, in catalogue semi-major axes: shapes
 *  reach past their catalogue ellipse. */
const REACH = 3;
/** Flux at 10 pc from flux at the Sun, per pc² of distance: (1/10 pc)². */
const PER_PC2_AT_TEN = 0.01;
const _at: Vec3 = [0, 0, 0];

/** A nebula with a shape, as its row places it. */
export interface ShapedNebula {
	id: number;
	file: string;
	/** Tree axes, pc from the barycentre. */
	at: Vec3;
	/** The semi-major axis of its catalogue ellipse, pc: the handover's scale. */
	scale: number;
	/** Its row draws a sprite. */
	sprite: boolean;
}

/** A shape as the glow draws it: its Gaussians on their own axes, the frame
 *  from those axes to tree axes (pc, with the scale), its origin on tree axes,
 *  and its share of light this frame. */
export interface ShapeDraw {
	key: string;
	set: GaussianSet;
	bands: Bands;
	frame: Matrix3;
	origin: Vec3;
	share: number;
}

/** The view as a cone: its axis (tree axes, unit) and the cosine of its half
 *  angle, to the corners. */
export interface ViewCone {
	axis: Vec3;
	cosHalf: number;
}

/** Whether a ball at `centre` (pc from `cam`) with `radius` pc meets the cone. */
export function meetsCone(cone: ViewCone, cam: Vec3, centre: Vec3, radius: number): boolean {
	const v = [centre[0] - cam[0], centre[1] - cam[1], centre[2] - cam[2]];
	const d = Math.hypot(v[0], v[1], v[2]);
	if (d <= radius) return true;
	const cos = (v[0] * cone.axis[0] + v[1] * cone.axis[1] + v[2] * cone.axis[2]) / d;
	const off = Math.acos(Math.min(Math.max(cos, -1), 1)) - Math.asin(radius / d);
	return off <= Math.acos(cone.cosHalf);
}

/** The share of the shape's light at distance `d` (pc) from its nebula. */
export function shapeShare(d: number, nebula: Pick<ShapedNebula, 'scale' | 'sprite'>): number {
	return nebula.sprite ? 1 - handoverShare(d, nebula.scale) : 1;
}

/**
 * Where a shape sits: its origin on tree axes, its distance from the Sun, and
 * its frame, the matrix from its axes (east, north, away) to tree axes with
 * the scale to that distance. `at` is its nebula's place, which sets the
 * distance; the header's centre, where it names one, sets the direction.
 */
export function shapeFrame(
	header: Pick<ShapeHeader, 'centreIcrsDeg' | 'referenceDistancePc' | 'depthScalesWithDistance'>,
	at: Vec3
): { origin: Vec3; distance: number; frame: Matrix3 } | null {
	const distance = Math.hypot(...at);
	const centre = header.centreIcrsDeg;
	const origin = centre ? icrsToTree(centre[0], centre[1], distance) : at;
	const sky = skyAxes(origin);
	if (!sky) return null;
	const scale = distance / header.referenceDistancePc;
	const depth = header.depthScalesWithDistance ? scale : 1;
	const { east: e, north: n, away: a } = sky;
	// Kept as one matrix row per line, which prettier would break up.
	// prettier-ignore
	const frame = new Matrix3().set(
		e[0] * scale, n[0] * scale, a[0] * depth,
		e[1] * scale, n[1] * scale, a[1] * depth,
		e[2] * scale, n[2] * scale, a[2] * depth
	);
	return { origin, distance, frame };
}

/** A shape's bands: each drawn band its total's light at 10 pc per unit
 *  share, at `distance` pc, the others dark. Null when none draws. */
export function shapeBands(
	header: Pick<ShapeHeader, 'bands'>,
	distance: number,
	table: LineTable,
	mode: NebulaColour
): Bands | null {
	const toTen = distance * distance * PER_PC2_AT_TEN;
	const drawn = drawnBands(header.bands, table);
	if (!drawn.some(Boolean)) return null;
	const bands = header.bands.slice(0, BANDS);
	return {
		colour: bands.map((band, b) => {
			const light = drawn[b] ? bandLight(table, band.lines, mode) : null;
			const flux = band.total?.flux_cgs ?? 0;
			return light ? (light.light.map((c) => c * flux * toTen) as Vec3) : [0, 0, 0];
		}),
		k: bands.map((band, b) => (drawn[b] ? bandLight(table, band.lines, mode)!.k : 0)),
		observed: bands.map((band) => !!band.total?.observed)
	};
}

/**
 * Three axes per Gaussian from its covariance (xx, xy, xz, yy, yz, zz): its
 * eigenvectors, each times the root of its eigenvalue. Their outer products
 * sum to the covariance.
 */
export function principalAxes(covariances: Float32Array): Float32Array {
	const n = covariances.length / 6;
	const out = new Float32Array(9 * n);
	const a = new Float64Array(9);
	const v = new Float64Array(9);
	for (let i = 0; i < n; i++) {
		const [xx, xy, xz, yy, yz, zz] = covariances.subarray(6 * i, 6 * i + 6);
		a.set([xx, xy, xz, xy, yy, yz, xz, yz, zz]);
		jacobi(a, v);
		for (let k = 0; k < 3; k++) {
			const root = Math.sqrt(Math.max(a[4 * k], 0));
			for (let j = 0; j < 3; j++) out[9 * i + 3 * k + j] = v[3 * j + k] * root;
		}
	}
	return out;
}

/** Diagonalise the symmetric `a` (row-major) in place by Jacobi rotations;
 *  `v` gets the eigenvectors as columns. */
function jacobi(a: Float64Array, v: Float64Array): void {
	v.set([1, 0, 0, 0, 1, 0, 0, 0, 1]);
	for (let sweep = 0; sweep < 12; sweep++) {
		const off = a[1] * a[1] + a[2] * a[2] + a[5] * a[5];
		if (off <= 1e-30 * (a[0] * a[0] + a[4] * a[4] + a[8] * a[8])) return;
		for (const [p, q] of [
			[0, 1],
			[0, 2],
			[1, 2]
		]) {
			const apq = a[3 * p + q];
			if (apq === 0) continue;
			const theta = (a[3 * q + q] - a[3 * p + p]) / (2 * apq);
			const t = Math.sign(theta || 1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
			const c = 1 / Math.sqrt(t * t + 1);
			const s = t * c;
			for (let k = 0; k < 3; k++) {
				const akp = a[3 * k + p];
				const akq = a[3 * k + q];
				a[3 * k + p] = c * akp - s * akq;
				a[3 * k + q] = s * akp + c * akq;
			}
			for (let k = 0; k < 3; k++) {
				const apk = a[3 * p + k];
				const aqk = a[3 * q + k];
				a[3 * p + k] = c * apk - s * aqk;
				a[3 * q + k] = s * apk + c * aqk;
			}
			for (let k = 0; k < 3; k++) {
				const vkp = v[3 * k + p];
				const vkq = v[3 * k + q];
				v[3 * k + p] = c * vkp - s * vkq;
				v[3 * k + q] = s * vkp + c * vkq;
			}
		}
	}
}

/** An octant of a coarse file: its run, and the ball and median sigma of the
 *  run's Gaussians, on the shape's axes. */
interface Octant {
	region: number;
	file: string;
	start: number;
	count: number;
	centre: Vec3;
	radius: number;
	sigma: number;
}

/** A file ready to draw. */
interface Prepared {
	header: ShapeHeader;
	at: Float32Array;
	axes: Float32Array;
	weights: Float32Array;
	octants: Octant[];
}

interface Piece {
	file: string;
	loading: AbortController | null;
	data: Prepared | null;
}

type Placed = NonNullable<ReturnType<typeof shapeFrame>>;

interface Shape {
	nebula: ShapedNebula;
	main: Piece;
	details: Map<number, Piece>;
	/** The detail regions in the drawn set. */
	drawn: Set<number>;
	draw: ShapeDraw | null;
	/** `shapeFrame` of its nebula and coarse file, kept while both are. */
	placed: { nebula: ShapedNebula; header: ShapeHeader; at: Placed | null } | null;
	/** It has no band to draw: never loaded again. */
	dark: boolean;
}

/** An octant that may take its detail this frame, and how wide its coarse
 *  Gaussians are on screen. */
interface Candidate {
	shape: Shape;
	octant: Octant;
	px: number;
}

function prepare(file: ShapeFile): Prepared {
	const { header, centres, covariances, shares } = file;
	const n = header.gaussians;
	const b = header.bands.length;
	const axes = principalAxes(covariances);
	const weights = new Float32Array(BANDS * n);
	for (let i = 0; i < n; i++) {
		for (let k = 0; k < Math.min(b, BANDS); k++) weights[BANDS * i + k] = shares[b * i + k];
	}
	const octants = header.regions.map(({ region, file: name, coarse: [start, count] }) => {
		const centre: Vec3 = [0, 0, 0];
		for (let i = start; i < start + count; i++) {
			for (let j = 0; j < 3; j++) centre[j] += centres[3 * i + j] / count;
		}
		let radius = 0;
		const sigmas: number[] = [];
		for (let i = start; i < start + count; i++) {
			const p = centres.subarray(3 * i, 3 * i + 3);
			radius = Math.max(radius, Math.hypot(p[0] - centre[0], p[1] - centre[1], p[2] - centre[2]));
			const a = axes.subarray(9 * i, 9 * i + 9);
			sigmas.push(
				Math.max(
					Math.hypot(a[0], a[1], a[2]),
					Math.hypot(a[3], a[4], a[5]),
					Math.hypot(a[6], a[7], a[8])
				)
			);
		}
		sigmas.sort((x, y) => x - y);
		return {
			region,
			file: name,
			start,
			count,
			centre,
			radius,
			sigma: sigmas[sigmas.length >> 1] ?? 0
		};
	});
	return { header, at: new Float32Array(centres), axes, weights, octants };
}

/** The coarse set with the runs of `details` replaced by their files. */
function assemble(main: Prepared, details: { octant: Octant; data: Prepared }[]): GaussianSet {
	if (details.length === 0) return { at: main.at, axes: main.axes, weights: main.weights };
	// Runs of [data, start, count]: the coarse runs between the replaced ones, then each detail.
	const runs: [Prepared, number, number][] = [];
	let from = 0;
	const replaced = details.map(({ octant }) => octant).sort((a, b) => a.start - b.start);
	for (const { start, count } of replaced) {
		if (start > from) runs.push([main, from, start - from]);
		from = Math.max(from, start + count);
	}
	const coarse = main.at.length / 3;
	if (from < coarse) runs.push([main, from, coarse - from]);
	for (const { data } of details) runs.push([data, 0, data.at.length / 3]);
	const n = runs.reduce((t, [, , count]) => t + count, 0);
	const set = {
		at: new Float32Array(3 * n),
		axes: new Float32Array(9 * n),
		weights: new Float32Array(BANDS * n)
	};
	let o = 0;
	for (const [data, start, count] of runs) {
		const end = start + count;
		set.at.set(data.at.subarray(3 * start, 3 * end), 3 * o);
		set.axes.set(data.axes.subarray(9 * start, 9 * end), 9 * o);
		set.weights.set(data.weights.subarray(BANDS * start, BANDS * end), BANDS * o);
		o += count;
	}
	return set;
}

export class ShapeLayer {
	private section: ExtrasolarShapes | null = null;
	private started = false;
	private stale = false;
	private disposed = false;
	private readonly index = new Map<number, string>();
	private readonly shapes = new Map<number, Shape>();
	private draws: ShapeDraw[] = [];
	private mode: NebulaColour = 'narrowband';
	private loading = 0;
	private readonly retries = new RetryBackoff<string>(() => this.changed());
	/** Rises when the index, the colour or the shapes that are ready change:
	 *  the sprites follow. */
	epoch = 0;

	constructor(private readonly onChange: () => void) {}

	/** The shape file of a nebula, by its ID; undefined for none. */
	fileOf(id: number): string | undefined {
		this.start();
		return this.index.get(id);
	}

	/** Whether the shape of a nebula draws: its sprite hands over to it only then. */
	ready(id: number): boolean {
		return !!this.shapes.get(id)?.draw;
	}

	/** The bands of the nebulae's sprites in this colour; null until the lines
	 *  are in, and where the export has none. */
	spriteBands(): Bands | null {
		const lines = this.section?.lines;
		const ratios = this.section?.sprite_lines;
		return lines && ratios ? spriteBands(lines, ratios, this.mode) : null;
	}

	/** Colour the shapes and the sprites in this mode from now on. */
	setColour(mode: NebulaColour): void {
		if (mode === this.mode) return;
		this.mode = mode;
		for (const shape of this.shapes.values()) {
			const main = shape.main.data;
			const placed = main && shape.draw ? this.placement(shape, main) : null;
			if (!placed || !shape.draw) continue;
			// A drawn band draws in both modes, so a draw stays a draw.
			const bands = shapeBands(main!.header, placed.distance, this.lines(), mode)!;
			shape.draw = { ...shape.draw, bands };
		}
		this.draws = this.drawn();
		this.epoch++;
		this.changed();
	}

	/** The nebulae with a shape whose rows are in. */
	setNebulae(nebulae: readonly ShapedNebula[]): void {
		const given = new Set<number>();
		for (const nebula of nebulae) {
			given.add(nebula.id);
			const shape = this.shapes.get(nebula.id);
			if (shape) shape.nebula = nebula;
			else
				this.shapes.set(nebula.id, {
					nebula,
					main: { file: nebula.file, loading: null, data: null },
					details: new Map(),
					drawn: new Set(),
					draw: null,
					placed: null,
					dark: false
				});
		}
		let dropped = false;
		for (const [id, shape] of this.shapes) {
			if (given.has(id)) continue;
			dropped ||= this.release(shape);
			this.shapes.delete(id);
		}
		if (dropped) {
			this.draws = this.drawn();
			this.epoch++;
			this.changed();
		}
	}

	/**
	 * Per frame, with the camera at `cam` (tree axes, pc from the barycentre),
	 * `pxPerRad` pixels per radian at the view's centre, the view's `cone`, and
	 * at most `budget` Gaussians drawn. Returns what the glow draws; the same
	 * array until a shape comes, goes or changes.
	 */
	update(cam: Vec3, pxPerRad: number, cone: ViewCone, budget: number): readonly ShapeDraw[] {
		let changed = false;
		// A shape began or stopped drawing: its sprite follows.
		let readiness = false;
		let used = 0;
		const candidates: Candidate[] = [];
		const live: { shape: Shape; share: number }[] = [];
		for (const shape of this.shapes.values()) {
			const { nebula } = shape;
			const d = Math.hypot(cam[0] - nebula.at[0], cam[1] - nebula.at[1], cam[2] - nebula.at[2]);
			const px = (nebula.scale / d) * pxPerRad;
			const seen = meetsCone(cone, cam, nebula.at, REACH * nebula.scale);
			const far = HANDOVER_FAR * nebula.scale;
			const near = nebula.sprite ? d < PRELOAD * far : px >= LOAD_PX;
			const kept =
				!shape.dark && nebula.scale > 0 && (nebula.sprite ? d < KEEP * far : px >= LOAD_PX / KEEP);
			if (!kept) {
				const drew = this.release(shape);
				changed ||= drew;
				readiness ||= drew;
				continue;
			}
			if (seen && near && !shape.main.data) this.load(shape.main, shape);
			const main = shape.main.data;
			if (!main) continue;
			const share = shapeShare(d, nebula);
			live.push({ shape, share });
			used += main.at.length / 3;
			if (shape.draw) shape.draw.share = share;
			if (seen) this.octants(shape, main, cam, pxPerRad, cone, candidates);
		}
		// The widest octants take their detail first, while the budget holds.
		const chosen = new Set<Octant>();
		candidates.sort((a, b) => b.px - a.px);
		for (const { shape, octant, px } of candidates) {
			if (px < (shape.drawn.has(octant.region) ? DETAIL_PX / KEEP : DETAIL_PX)) continue;
			const extra = this.detailSize(shape, octant) - octant.count;
			if (used + extra > budget) continue;
			used += extra;
			chosen.add(octant);
		}
		for (const { shape, share } of live) {
			const main = shape.main.data!;
			const ready: { octant: Octant; data: Prepared }[] = [];
			for (const octant of main.octants) {
				let piece = shape.details.get(octant.region);
				if (!chosen.has(octant)) {
					// A load no longer wanted stops; loaded data stays with its shape.
					if (piece?.loading) this.drop(piece);
					continue;
				}
				if (!piece) {
					piece = { file: octant.file, loading: null, data: null };
					shape.details.set(octant.region, piece);
				}
				if (piece.data) ready.push({ octant, data: piece.data });
				else this.load(piece, shape);
			}
			const drew = !!shape.draw;
			changed = this.redraw(shape, main, ready, share) || changed;
			readiness ||= drew !== !!shape.draw;
		}
		if (changed) this.draws = this.drawn();
		if (readiness) {
			this.epoch++;
			this.onChange();
		}
		return this.draws;
	}

	/** Where a shape sits (`shapeFrame`), made again only when its nebula or
	 *  its coarse file changes. */
	private placement(shape: Shape, main: Prepared): Placed | null {
		const { placed, nebula } = shape;
		if (placed?.nebula === nebula && placed.header === main.header) return placed.at;
		const at = shapeFrame(main.header, nebula.at);
		shape.placed = { nebula, header: main.header, at };
		return at;
	}

	/** Add the octants of a loaded shape in the view to `out`, with their coarse
	 *  width on screen. */
	private octants(
		shape: Shape,
		main: Prepared,
		cam: Vec3,
		pxPerRad: number,
		cone: ViewCone,
		out: Candidate[]
	): void {
		const placed = this.placement(shape, main);
		if (!placed) return;
		const e = placed.frame.elements;
		const o = placed.origin;
		const scale = Math.hypot(e[0], e[1], e[2]);
		for (const octant of main.octants) {
			const [cx, cy, cz] = octant.centre;
			_at[0] = o[0] + e[0] * cx + e[3] * cy + e[6] * cz;
			_at[1] = o[1] + e[1] * cx + e[4] * cy + e[7] * cz;
			_at[2] = o[2] + e[2] * cx + e[5] * cy + e[8] * cz;
			if (!meetsCone(cone, cam, _at, octant.radius * scale)) continue;
			const reach = Math.max(
				Math.hypot(cam[0] - _at[0], cam[1] - _at[1], cam[2] - _at[2]) - octant.radius * scale,
				octant.sigma * scale
			);
			out.push({ shape, octant, px: ((octant.sigma * scale) / reach) * pxPerRad });
		}
	}

	/** The Gaussians of an octant's detail: as loaded, else the largest of the
	 *  shape's loaded details, else its coarse file's, as the header gives no
	 *  detail's size. The octants' counts differ: an estimate too low would
	 *  overrun the budget once the file is in. */
	private detailSize(shape: Shape, octant: Octant): number {
		const own = shape.details.get(octant.region)?.data;
		if (own) return own.at.length / 3;
		let largest = 0;
		for (const piece of shape.details.values()) {
			if (piece.data) largest = Math.max(largest, piece.data.at.length / 3);
		}
		return largest || shape.main.data!.header.gaussians;
	}

	/** Make the shape's draw when its set changed, with its detail `ready` and
	 *  its `share` of light. True when the draw changed. */
	private redraw(
		shape: Shape,
		main: Prepared,
		ready: { octant: Octant; data: Prepared }[],
		share: number
	): boolean {
		const same =
			ready.length === shape.drawn.size && ready.every((r) => shape.drawn.has(r.octant.region));
		if (shape.draw && same) return false;
		const placed = this.placement(shape, main);
		const bands = placed && shapeBands(main.header, placed.distance, this.lines(), this.mode);
		if (!placed || !bands) return false;
		shape.drawn = new Set(ready.map((r) => r.octant.region));
		shape.draw = {
			key: shape.main.file,
			set: assemble(main, ready),
			bands,
			frame: placed.frame,
			origin: placed.origin,
			share
		};
		return true;
	}

	/** Drop a shape's files and draw. True when it drew. */
	private release(shape: Shape): boolean {
		const drew = shape.draw !== null;
		this.drop(shape.main);
		for (const piece of shape.details.values()) this.drop(piece);
		shape.details.clear();
		shape.draw = null;
		shape.drawn = new Set();
		return drew;
	}

	private drawn(): ShapeDraw[] {
		return [...this.shapes.values()].flatMap((s) => (s.draw ? [s.draw] : []));
	}

	private lines(): LineTable {
		return this.section?.lines ?? {};
	}

	/** True while a shape file loads. */
	busy(): boolean {
		return this.loading > 0;
	}

	dispose(): void {
		this.disposed = true;
		for (const shape of this.shapes.values()) this.release(shape);
		this.shapes.clear();
		this.draws = [];
	}

	private changed(): void {
		if (!this.disposed) this.onChange();
	}

	private start(): void {
		if (this.started) return;
		this.started = true;
		fetchExtrasolarMetadata().then(
			(meta) => {
				const shapes = meta?.shapes;
				if (this.disposed || !shapes || !extrasolarAllowed(shapes)) return;
				this.section = shapes;
				for (const { id, file } of shapes.index ?? []) this.index.set(id, file);
				this.epoch++;
				this.onChange();
			},
			(err) => console.warn('[nebulae] the shapes did not load:', err)
		);
	}

	private load(piece: Piece, shape: Shape): void {
		if (
			piece.loading ||
			this.stale ||
			this.disposed ||
			this.loading >= FETCHES ||
			this.retries.waiting(piece.file)
		) {
			return;
		}
		const abort = new AbortController();
		piece.loading = abort;
		this.loading++;
		this.retries.trying(piece.file);
		fetchShape(piece.file, abort.signal)
			.then((file) => {
				this.retries.clear(piece.file);
				if (piece.loading !== abort) return;
				piece.data = file ? prepare(file) : null;
				if (!file || !drawnBands(file.header.bands, this.lines()).some(Boolean)) {
					shape.dark = true;
				}
			})
			.catch((err) => {
				if (abort.signal.aborted) return;
				if (err instanceof ExtrasolarStaleError) this.stale = true;
				else {
					this.retries.fail(piece.file);
					console.warn(`[nebulae] shape ${piece.file} did not load:`, err);
				}
			})
			.finally(() => {
				this.loading--;
				if (piece.loading === abort) piece.loading = null;
				this.changed();
			});
	}

	private drop(piece: Piece): void {
		piece.loading?.abort();
		piece.loading = null;
		piece.data = null;
	}
}
