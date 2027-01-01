/**
 * The terrain window's grid as numbers, apart from the mesh so that the
 * relief worker can build it and it can be tested.
 *
 * The grid is one lat/lon grid over the whole body, which avoids seams and
 * z-fighting and keeps raycasting and probe seating on one geometry. Around
 * the point under the camera it is cut finer, in bands: each band's cells are
 * twice as wide as those of the band inside it, so a cell looks about as wide
 * from the camera wherever it is. Every row and column sits on a multiple of
 * its own step, and the steps are powers of two of one pixel of the height
 * pyramid: a grid rebuilt around another point has its vertices in the same
 * places, and the ground does not swim.
 *
 * Under the buildings and trees of a site the cells stay finer than that: the
 * meshes stand on the finest heights of the patch at every distance.
 */

import {
	MAP,
	type PatchRange,
	chartColumns,
	chartDirection,
	chartRows,
	patchAwayRad,
	patchChart
} from './tile-window.ts';

/** Global grid density outside the window (matches the top sphere-LOD tier). */
export const COARSE_SEGS = 128;

/** Window reach past the horizon: covers peaks visible from beyond it. */
export const MARGIN = 1.25;

/** sin(lat) floor for the longitude half-width; keeps polar windows bounded. */
export const SIN_FLOOR = 0.05;

/** Width of the pyramid's coarsest level, in pixels. */
export const BASE_WIDTH_PX = 2048;

export interface GridAxis {
	/** Angles of the rows or columns, ascending, both ends of the axis included. */
	at: Float64Array;
	/** Per angle: the pyramid level whose pixels are as wide as the cells there. */
	level: Int8Array;
}

export interface NestedGrid {
	/** Rows, as angles θ from the +Y pole (0..π). */
	rows: GridAxis;
	/** Columns, as angles φ (0..2π, the seam at both ends). */
	columns: GridAxis;
	/** The finest cells are `2^stepLevel` pixels of the finest level wide. */
	stepLevel: number;
	/** Angle from the centre to the edge of the finest band. */
	innerRadius: number;
}

/** The ground under a site's meshes, as a box of the map. */
export interface SiteGround {
	/** First and last θ, then first and last φ. A box across the seam of the map
	 *  starts below 0 or ends past 2π. */
	theta: [number, number];
	phi: [number, number];
	/** Coarsest level of the patch that has the ground. */
	minLevel: number;
}

/** The ground of a patch with meshes. Where the heights have no patch, the meshes
 *  stand on the finest level of the pyramid. */
export function siteGround(
	{ max_level, patches }: { max_level: number; patches?: readonly PatchRange[] },
	site: PatchRange
): SiteGround {
	const chart = patchChart(site);
	const columns = chartColumns(chart, site.max_level);
	const rows = chartRows(chart, site.max_level);
	const [west, east] = [site.x[0] / columns, (site.x[1] + 1) / columns];
	const [north, south] = [site.y[0] / rows, (site.y[1] + 1) / rows];
	const [x, y] = [(west + east) / 2, (north + south) / 2];
	// The heights can have a gap in the middle of a site.
	const ground = patches?.find(
		(patch) => !patchAwayRad({ ...patch, rows: undefined }, chart, x, y)
	);

	const turn = 2 * Math.PI;
	const angles = (atX: number, atY: number) => {
		const dir = chartDirection(chart, atX, atY);
		return { theta: Math.acos(dir.y), phi: Math.atan2(dir.z, -dir.x) };
	};
	const middle = angles(x, y).phi;
	const start = middle < 0 ? middle + turn : middle;
	const corners = [
		angles(west, north),
		angles(east, north),
		angles(west, south),
		angles(east, south)
	];
	const phis = corners.map(({ phi }) => {
		const off = phi - middle;
		return start + off - turn * Math.round(off / turn);
	});
	// On a cap a side can come nearer to the pole than its two corners do.
	const inner = [Math.min(Math.max(0.5, west), east), Math.min(Math.max(0.5, north), south)];
	const thetas = [...corners, angles(inner[0], inner[1])].map(({ theta }) => theta);
	const hasPole = chart !== MAP && inner[0] === 0.5 && inner[1] === 0.5;
	return {
		theta: [Math.min(...thetas), Math.max(...thetas)],
		phi: hasPole ? [0, turn] : [Math.min(...phis), Math.max(...phis)],
		minLevel: ground ? (ground.min_level ?? max_level + 1) : max_level
	};
}

interface Band {
	intervals: [number, number][];
	step: number;
	level: number;
}

/**
 * One axis: the coarse grid, with the points of each band in place of it over
 * that band's intervals. `bands` are finest first. Where none is, one in
 * `sparse` of the coarse points stays.
 */
function mergeBands(max: number, bands: Band[], coarseStep: number, sparse: number): GridAxis {
	const covers = ({ intervals }: Band, p: number) =>
		intervals.some(([lo, hi]) => p > lo + 1e-9 && p < hi - 1e-9);
	/** Whether one of the first `count` bands has the point. */
	const finer = (count: number, p: number) => bands.some((band, i) => i < count && covers(band, p));
	const points: { p: number; level: number }[] = [];
	const segments = Math.round(max / coarseStep);
	for (let j = 0; j <= segments; j++) {
		const p = j === segments ? max : j * coarseStep;
		if (j % sparse === 0 && (j === 0 || j === segments || !finer(bands.length, p))) {
			points.push({ p, level: 0 });
		}
	}
	bands.forEach((band, i) => {
		for (const [lo, hi] of band.intervals) {
			const n0 = Math.ceil(Math.max(lo, 0) / band.step - 1e-9);
			const n1 = Math.floor(Math.min(hi, max) / band.step + 1e-9);
			for (let n = n0; n <= n1; n++) {
				const p = n * band.step;
				if (!finer(i, p)) points.push({ p, level: band.level });
			}
		}
	});
	points.sort((a, b) => a.p - b.p || b.level - a.level);
	// Two bands share the points on the line between them.
	const tolerance = (bands[0]?.step ?? coarseStep) * 0.25;
	const kept: { p: number; level: number }[] = [];
	for (const point of points) {
		const last = kept[kept.length - 1];
		if (last && point.p - last.p < tolerance) last.level = Math.max(last.level, point.level);
		else kept.push(point);
	}
	// A point within the tolerance of an end takes the end's place.
	kept[0].p = 0;
	kept[kept.length - 1].p = max;
	return {
		at: Float64Array.from(kept, (point) => point.p),
		level: Int8Array.from(kept, (point) => point.level)
	};
}

/** `[centre − half, centre + half]` on a circle of `2π`, cut at the seam. */
function arcIntervals(centre: number, half: number): [number, number][] {
	const full = 2 * Math.PI;
	if (half >= Math.PI) return [[0, full]];
	const lo = centre - half;
	const hi = centre + half;
	if (lo < 0)
		return [
			[0, hi],
			[lo + full, full]
		];
	if (hi > full)
		return [
			[0, hi - full],
			[lo, full]
		];
	return [[lo, hi]];
}

/** Angle that one pixel of the finest level of a pyramid spans on the map. */
function finestPixel(maxLevel: number): number {
	return (2 * Math.PI) / (BASE_WIDTH_PX * 2 ** maxLevel);
}

/** Bands whose cells the finest one can get. With more, the grid of a high
 *  mountain has too many vertices. */
const MAX_WIDER = 3;

/**
 * Cells from the centre to the edge of the finest band. A grid that starts
 * coarser has fewer bands. On a patch, of `deep` levels past the pyramid's own,
 * the finest band gets their cells: buildings stand on the heights of the
 * patch, and the pyramid's can be tens of metres off.
 */
function innerCells(bandCells: number, stepLevel: number, deep: number): number {
	return bandCells * (1 + Math.min(stepLevel, deep, MAX_WIDER));
}

/**
 * How far from the camera cells of `step` serve under meshes, all in radians.
 * Over cells of c metres the ground of a mountain falls short of its heights by
 * up to c^1.5 / 60 m or so: from here on, about a pixel.
 */
function siteReach(step: number): number {
	const radiusM = 6.371e6;
	return (SITE_REACH * (step * radiusM) ** 1.5) / radiusM;
}
const SITE_REACH = 13;

/** Levels past that of its cells that a vertex under meshes reads: a pixel as
 *  wide as a cell is a mean that cuts off summits. */
export const SITE_SHARPER = 2;

/** Of the coarse rows and columns beyond every band, how many a grid with a site
 *  keeps: one in this, where the bands reach the horizon. */
const SITE_SPARSE = 4;

/** With more vertices than this the fine cells of a site reach less far: a very
 *  wide site would pass what a grid may have. */
const SITE_MAX_VERTS = 350_000;

/** The part of `[lo, hi]` that is within `reach` of the camera, which is at 0
 *  and `aside` of it across the axis. */
function within(
	[lo, hi]: [number, number],
	reach: number,
	aside: number
): [number, number] | undefined {
	const half = Math.sqrt(Math.max(reach * reach - aside * aside, 0));
	const from = Math.max(lo, -half);
	const to = Math.min(hi, half);
	return from < to ? [from, to] : undefined;
}

/** How far 0 is outside `[lo, hi]`. */
function outside([lo, hi]: [number, number]): number {
	return Math.max(lo, -hi, 0);
}

/** Raise the levels of the axis over the ground of the site. */
function sharpen(axis: GridAxis, [lo, hi]: [number, number], least: number, most: number): void {
	axis.at.forEach((p, i) => {
		const turns = Math.ceil((lo - p) / (2 * Math.PI)) * 2 * Math.PI;
		if (p + turns > hi) return;
		axis.level[i] = Math.min(Math.max(axis.level[i] + SITE_SHARPER, least), most);
	});
}

/**
 * How wide the finest cells are for a camera at `altitude` above what is
 * under it, in body radii: `2^level` pixels of the pyramid's finest level. The
 * finest band then reaches as far out as the camera is high. `previous` is the
 * level of the grid in place, kept near the line between two.
 */
export function nestedStepLevel(
	altitude: number,
	maxLevel: number,
	bandCells: number,
	previous?: number,
	deep = 0
): number {
	const pixels = altitude / finestPixel(maxLevel);
	let level = 0;
	while (pixels > innerCells(bandCells, level, deep) * 2 ** level * (1 + 1e-9)) level++;
	if (previous !== level - 1) return level;
	const reach = innerCells(bandCells, previous, deep) * 2 ** previous;
	return pixels < reach * 2 ** 0.15 ? previous : level;
}

/**
 * The grid for a camera over `(centreTheta, centrePhi)` at `altitude` above
 * the mean sphere, in body radii. `peak` is how far the relief stands above
 * the sphere, in radii: ground that high shows from beyond the horizon.
 * `bandCells` is the cells from one band's edge to the next, and `stepLevel`
 * what `nestedStepLevel` gave for the same `deep`. `clearance` is what that got
 * as its altitude; it is for the cells under a `site`.
 */
export function planNestedGrid(
	centreTheta: number,
	centrePhi: number,
	altitude: number,
	peak: number,
	maxLevel: number,
	bandCells: number,
	stepLevel: number,
	deep = 0,
	site?: SiteGround,
	clearance = 0
): NestedGrid {
	const pixel = finestPixel(maxLevel);

	const rowStep = Math.PI / COARSE_SEGS;
	const columnStep = (2 * Math.PI) / COARSE_SEGS;
	const horizon = (height: number) => Math.acos(1 / (1 + Math.max(height, 0)));
	const reach = MARGIN * (horizon(altitude) + horizon(peak));
	const sinTheta = Math.max(Math.sin(centreTheta), SIN_FLOOR);
	// A column is narrower on the ground than a row by sin θ.
	const widen = Math.round(Math.log2(1 / sinTheta));

	const rowBands: Band[] = [];
	const columnBands: Band[] = [];
	const inner = innerCells(bandCells, stepLevel, deep);
	let radius = 0;
	// What the radius is where the finest band is no wider than the others.
	let plain = 0;
	// Whether the bands of the columns go as far as the horizon.
	let columnsReach = true;
	for (let exponent = stepLevel; radius < reach; exponent++) {
		const step = pixel * 2 ** exponent;
		if (step >= rowStep) break;
		radius += (exponent === stepLevel ? inner : bandCells) * step;
		plain += bandCells * step;
		const level = Math.max(maxLevel - exponent, 0);
		rowBands.push({
			intervals: [[Math.max(centreTheta - radius, 0), Math.min(centreTheta + radius, Math.PI)]],
			step,
			level
		});
		// Near a pole a band goes all the way round: its columns are then as
		// many as its rows, however narrow that makes them at the pole.
		const half = Math.min(radius / sinTheta, Math.PI);
		const fit = Math.ceil(Math.log2((half * (plain / radius)) / (2 * bandCells) / pixel) - 1e-9);
		const columnExponent = Math.max(exponent + widen, fit);
		const columnWidth = pixel * 2 ** columnExponent;
		if (columnWidth >= columnStep) {
			columnsReach = false;
			continue;
		}
		columnBands.push({
			intervals: arcIntervals(centrePhi, half),
			step: columnWidth,
			level: Math.max(maxLevel - (columnExponent - widen), 0)
		});
	}

	const rowsReach = radius >= reach;
	const finish = (rows: Band[], columns: Band[], sparse: number) => ({
		rows: mergeBands(Math.PI, rows, rowStep, rowsReach ? sparse : 1),
		columns: mergeBands(2 * Math.PI, columns, columnStep, rowsReach && columnsReach ? sparse : 1),
		stepLevel,
		innerRadius: inner * pixel * 2 ** stepLevel
	});
	if (!site) return finish(rowBands, columnBands, 1);

	// The way around the globe on which the site is nearer.
	const turn = 2 * Math.PI;
	const turns = turn * Math.round(((site.phi[0] + site.phi[1]) / 2 - centrePhi) / turn);
	const across = site.phi.map((phi) => (phi - turns - centrePhi) * sinTheta) as [number, number];
	const down = site.theta.map((theta) => theta - centreTheta) as [number, number];
	if (Math.hypot(outside(across), outside(down)) >= reach) return finish(rowBands, columnBands, 1);
	const rowAside = Math.hypot(outside(across), clearance);
	const columnAside = Math.hypot(outside(down), clearance);
	const least = Math.min(site.minLevel, maxLevel);
	for (let share = 1; ; share *= 0.85) {
		const siteRows: Band[] = [];
		const siteColumns: Band[] = [];
		for (let exponent = 0; pixel * 2 ** exponent < rowStep / 2; exponent++) {
			const level = Math.max(maxLevel - exponent, 0);
			const step = pixel * 2 ** exponent;
			const rows = within(down, share * siteReach(step), rowAside);
			if (rows) {
				const intervals: [number, number][] = [[centreTheta + rows[0], centreTheta + rows[1]]];
				siteRows.push({ intervals, step, level });
			}
			const width = step * 2 ** widen;
			const columns = within(across, share * siteReach(width * sinTheta), columnAside);
			if (columns) {
				const half = (columns[1] - columns[0]) / 2 / sinTheta;
				const middle = centrePhi + (columns[0] + columns[1]) / 2 / sinTheta;
				siteColumns.push({
					intervals: arcIntervals((middle + turn) % turn, half),
					step: width,
					level
				});
			}
		}
		const byStep = (a: Band, b: Band) => a.step - b.step;
		const grid = finish(
			[...rowBands, ...siteRows].sort(byStep),
			[...columnBands, ...siteColumns].sort(byStep),
			SITE_SPARSE
		);
		if (grid.rows.at.length * grid.columns.at.length > SITE_MAX_VERTS && share > 0.1) continue;
		sharpen(grid.rows, site.theta, least, maxLevel);
		sharpen(grid.columns, site.phi, least, maxLevel);
		return grid;
	}
}

export interface GridArrays {
	positions: Float32Array;
	normals: Float32Array;
	uvs: Float32Array;
	indices: Uint32Array;
}

/**
 * Vertices and triangles of a lat/lon grid that mirrors `SphereGeometry`'s
 * parametrization, so maps, self-shadow and probe-triangle interpolation
 * carry over unchanged. `riseKm`, when given, is each vertex's height above
 * the sphere of `radius`, row by row, and `unitsPerKm` puts it in the units
 * of `radius`.
 */
export function buildGridArrays(
	radius: number,
	thetas: Float64Array,
	phis: Float64Array,
	riseKm?: Float32Array,
	unitsPerKm = 1
): GridArrays {
	const rows = thetas.length;
	const cols = phis.length;
	const positions = new Float32Array(rows * cols * 3);
	const normals = new Float32Array(rows * cols * 3);
	const uvs = new Float32Array(rows * cols * 2);
	const sinPhi = Float64Array.from(phis, Math.sin);
	const cosPhi = Float64Array.from(phis, Math.cos);
	for (let iy = 0; iy < rows; iy++) {
		const theta = thetas[iy];
		const sinT = Math.sin(theta);
		const cosT = Math.cos(theta);
		for (let ix = 0; ix < cols; ix++) {
			const vertex = iy * cols + ix;
			const nx = -cosPhi[ix] * sinT;
			const ny = cosT;
			const nz = sinPhi[ix] * sinT;
			const r = radius + (riseKm ? riseKm[vertex] * unitsPerKm : 0);
			const i3 = vertex * 3;
			positions[i3] = r * nx;
			positions[i3 + 1] = r * ny;
			positions[i3 + 2] = r * nz;
			normals[i3] = nx;
			normals[i3 + 1] = ny;
			normals[i3 + 2] = nz;
			const i2 = vertex * 2;
			uvs[i2] = phis[ix] / (2 * Math.PI);
			uvs[i2 + 1] = 1 - theta / Math.PI;
		}
	}
	const indices = new Uint32Array((rows - 1) * (cols - 1) * 6);
	let k = 0;
	for (let iy = 0; iy < rows - 1; iy++) {
		const topPole = thetas[iy] <= 0;
		const bottomPole = thetas[iy + 1] >= Math.PI;
		for (let ix = 0; ix < cols - 1; ix++) {
			const a = iy * cols + ix + 1;
			const b = iy * cols + ix;
			const c = (iy + 1) * cols + ix;
			const d = (iy + 1) * cols + ix + 1;
			if (!topPole) {
				indices[k++] = a;
				indices[k++] = b;
				indices[k++] = d;
			}
			if (!bottomPole) {
				indices[k++] = b;
				indices[k++] = c;
				indices[k++] = d;
			}
		}
	}
	return { positions, normals, uvs, indices: indices.subarray(0, k) };
}
