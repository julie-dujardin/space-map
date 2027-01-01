import { describe, expect, it } from 'vitest';
import {
	COARSE_SEGS,
	buildGridArrays,
	nestedStepLevel,
	planNestedGrid,
	siteGround
} from './terrain-grid';
import { type PatchRange, chartDirection, chartPoint, patchChart } from './tile-window';

const MAX_LEVEL = 6;
const PIXEL = (2 * Math.PI) / (2048 * 2 ** MAX_LEVEL);
const BAND = 24;
/** Mars: the relief stands about 15 km over a radius of 3,390 km. */
const PEAK = 15 / 3390;

function plan(theta: number, phi: number, altitude: number) {
	const stepLevel = nestedStepLevel(altitude, MAX_LEVEL, BAND);
	return planNestedGrid(theta, phi, altitude, PEAK, MAX_LEVEL, BAND, stepLevel);
}

function steps(at: Float64Array): number[] {
	return Array.from(at.slice(1), (angle, i) => angle - at[i]);
}

describe('nestedStepLevel', () => {
	it('is one pixel of the finest level on the ground', () => {
		expect(nestedStepLevel(1e-6, MAX_LEVEL, BAND)).toBe(0);
	});

	it('rises by one each time the camera is twice as high', () => {
		const at = (altitude: number) => nestedStepLevel(altitude, MAX_LEVEL, BAND);
		expect(at(0.02) - at(0.01)).toBe(1);
		expect(at(0.04) - at(0.02)).toBe(1);
	});

	it('keeps the level in place near the line between two', () => {
		const altitude = BAND * PIXEL * 2 ** 3.1;
		expect(nestedStepLevel(altitude, MAX_LEVEL, BAND)).toBe(4);
		expect(nestedStepLevel(altitude, MAX_LEVEL, BAND, 3)).toBe(3);
	});
});

describe('planNestedGrid', () => {
	it('covers the whole body, from pole to pole and seam to seam', () => {
		const { rows, columns } = plan(1.2, 2, 1e-6);
		expect([rows.at[0], rows.at.at(-1)]).toEqual([0, Math.PI]);
		expect([columns.at[0], columns.at.at(-1)]).toEqual([0, 2 * Math.PI]);
		expect(steps(rows.at).every((step) => step > 0)).toBe(true);
		expect(steps(columns.at).every((step) => step > 0)).toBe(true);
	});

	it('has cells of one pixel under a camera on the ground', () => {
		const { rows, innerRadius } = plan(1.2, 2, 1e-6);
		expect(Math.min(...steps(rows.at))).toBeCloseTo(PIXEL, 12);
		expect(innerRadius).toBeCloseTo(BAND * PIXEL, 12);
	});

	it('has cells that never shrink away from the camera, out to the coarse grid', () => {
		const { rows } = plan(1.2, 2, 1e-6);
		const south = steps(rows.at).filter((_, i) => rows.at[i] >= 1.2);
		for (let i = 1; i < south.length; i++) {
			expect(south[i]).toBeGreaterThan(south[i - 1] * 0.999);
		}
		expect(south.at(-1)).toBeCloseTo(Math.PI / COARSE_SEGS, 12);
	});

	it('doubles its cells from one band to the next', () => {
		const { rows } = plan(1.2, 2, 1e-6);
		const widths = new Set(steps(rows.at).map((step) => Math.round(step / PIXEL)));
		for (const cells of [1, 2, 4, 8, 16, 32, 64]) expect(widths.has(cells)).toBe(true);
	});

	it('names for each row the level whose pixels are as wide as its cells', () => {
		const { rows } = plan(1.2, 2, 1e-6);
		const centre = rows.at.findIndex((angle) => angle >= 1.2);
		expect(rows.level[centre]).toBe(MAX_LEVEL);
		expect(rows.level[0]).toBe(0);
		expect(Math.max(...rows.level)).toBe(MAX_LEVEL);
	});

	it('keeps its vertices in place when it is built around another point', () => {
		const a = plan(1.2, 2, 1e-6);
		const b = plan(1.2 + 7.3 * PIXEL, 2, 1e-6);
		const held = new Set(Array.from(a.rows.at, (angle) => Math.round(angle / PIXEL)));
		const near = Array.from(b.rows.at).filter((angle) => Math.abs(angle - 1.2) < 10 * PIXEL);
		expect(near.length).toBeGreaterThan(10);
		for (const angle of near) {
			expect(angle / PIXEL).toBeCloseTo(Math.round(angle / PIXEL), 6);
			expect(held.has(Math.round(angle / PIXEL))).toBe(true);
		}
	});

	it('reaches past the horizon, to the ground that stands above it', () => {
		const { rows } = plan(1.2, 2, 1e-6);
		const gaps = steps(rows.at);
		const banded = Array.from(rows.at).filter((_, i) => gaps[i] < (0.9 * Math.PI) / COARSE_SEGS);
		expect(banded.at(-1)! - 1.2).toBeGreaterThan(Math.acos(1 / (1 + PEAK)));
	});

	it('goes all the way round near a pole, with no more columns than rows', () => {
		const { rows, columns } = plan(0.001, 2, 1e-6);
		expect(columns.at.length).toBeLessThanOrEqual(rows.at.length * 1.5);
	});

	it('stays under the most vertices close to the ground of the highest mountains', () => {
		// Everest and Olympus Mons, at the most cells between bands.
		for (const [altitude, peak, level, cells] of [
			[8.85 / 6371, 9 / 6371, 8, 32],
			[21.3 / 3390, PEAK, MAX_LEVEL, 32],
			// On a patch, past the pyramid.
			[21.3 / 3390, PEAK, MAX_LEVEL + 6, 16]
		]) {
			const { rows, columns } = planNestedGrid(1.08, 1.5, altitude, peak, level, cells, 0);
			expect(rows.at.length * columns.at.length).toBeLessThan(400_000);
		}
		for (let km = 0.001; km < 100; km *= 1.3) {
			const altitude = km / 3390;
			const step = nestedStepLevel(altitude, MAX_LEVEL + 6, 16, undefined, 6);
			const grid = planNestedGrid(1.08, 1.5, altitude, PEAK, MAX_LEVEL + 6, 16, step, 6);
			expect(grid.rows.at.length * grid.columns.at.length).toBeLessThan(400_000);
		}
	});

	it('keeps the ground of a patch fine from a kilometre up, in few more vertices', () => {
		const [level, cells, metre] = [12, 16, 1 / 6.371e6];
		const size = (altitude: number, theta = 1.25) => {
			const step = nestedStepLevel(altitude, level, cells, undefined, 4);
			const grid = planNestedGrid(theta, 1.5, altitude, 0.0014, level, cells, step, 4);
			return { step, grid, vertices: grid.rows.at.length * grid.columns.at.length };
		};
		const low = size(metre).vertices;
		for (const metres of [100, 300, 900, 2400, 5000, 50_000]) {
			expect(size(metres * metre).vertices).toBeLessThan(1.25 * low);
			expect(size(metres * metre).grid.innerRadius).toBeGreaterThan(metres * metre);
			expect(size(metres * metre, 0.5).vertices).toBeLessThan(400_000);
		}
		// Past the pyramid's own level 8, of 76 m.
		expect(level - size(900 * metre).step).toBe(10);
		expect(level - size(2400 * metre).step).toBe(9);
	});

	it('stays a modest grid at every height and latitude', () => {
		for (const altitude of [1e-6, 1e-3, 0.03, 0.3]) {
			for (const theta of [0.0001, 0.5, 1.5708, 3.1]) {
				const { rows, columns } = plan(theta, 6.2, altitude);
				expect(rows.at.length * columns.at.length).toBeLessThan(300_000);
			}
		}
	});
});

describe('planNestedGrid on the ground of a site', () => {
	const [LEVEL, CELLS, DEEP] = [12, 16, 4];
	const METRE = 1 / 6.371e6;
	const FINEST = (2 * Math.PI) / (2048 * 2 ** LEVEL);
	/** Off the equator, so that a column is narrower than a row. */
	const MIDDLE = { theta: 1.01, phi: 1.2 };
	const SIN = Math.sin(MIDDLE.theta);

	const boxAround = (phi: number, halfKm = 4.5) => {
		const half = halfKm * 1000 * METRE;
		return {
			theta: [MIDDLE.theta - half, MIDDLE.theta + half] as [number, number],
			phi: [phi - half / SIN, phi + half / SIN] as [number, number],
			minLevel: 9
		};
	};

	/** The grid for a camera so many metres south and east of the middle. */
	function around(south: number, east: number, up = 2, site = boxAround(MIDDLE.phi)) {
		const step = nestedStepLevel(up * METRE, LEVEL, CELLS, undefined, DEEP);
		return planNestedGrid(
			MIDDLE.theta + south * METRE,
			MIDDLE.phi + (east * METRE) / SIN,
			(2000 + up) * METRE,
			0.0014,
			LEVEL,
			CELLS,
			step,
			DEEP,
			site,
			up * METRE
		);
	}

	const cellAt = (at: Float64Array, p: number) => {
		const i = at.findIndex((angle) => angle > p);
		return at[i] - at[i - 1];
	};

	it('has fine cells under the meshes, however far the camera', () => {
		// On the slope of a mountain, 77 m of a cell leave the ground 40 m low.
		for (const [away, widest] of [
			[500, 20],
			[1600, 40],
			[3000, 70],
			[6000, 80]
		]) {
			for (const { rows, columns } of [around(away, 0), around(0, away), around(-away, -away)]) {
				expect(cellAt(rows.at, MIDDLE.theta) / METRE).toBeLessThan(widest);
				expect((cellAt(columns.at, MIDDLE.phi) * SIN) / METRE).toBeLessThan(widest);
			}
		}
	});

	it('reads the heights of the patch there, and not those of the map', () => {
		const { rows, columns } = around(12_000, 0);
		const level = (axis: typeof rows, p: number) =>
			axis.level[axis.at.findIndex((angle) => angle >= p)];
		expect(level(rows, MIDDLE.theta)).toBeGreaterThanOrEqual(9);
		expect(level(columns, MIDDLE.phi)).toBeGreaterThanOrEqual(9);
		expect(Math.max(...rows.level, ...columns.level)).toBe(LEVEL);
	});

	it('keeps its vertices in place on the way to the site', () => {
		let held = around(6000, 0).rows.at;
		for (let away = 5900; away > 0; away -= 100) {
			const { at } = around(away, 0).rows;
			const pixels = Array.from(at).filter((angle) => Math.abs(angle - MIDDLE.theta) < 4e-4);
			for (const angle of pixels) expect(angle / FINEST).toBeCloseTo(Math.round(angle / FINEST), 4);
			// Cells split and join: the points of the coarser grid are in both.
			const [few, many] = held.length < at.length ? [held, at] : [at, held];
			const all = new Set(Array.from(many, (angle) => Math.round(angle / FINEST)));
			const near = Array.from(few).filter((angle) => Math.abs(angle - MIDDLE.theta) < 1e-4);
			const kept = near.filter((angle) => all.has(Math.round(angle / FINEST)));
			expect(kept.length).toBeGreaterThan(0.45 * near.length);
			held = at;
		}
	});

	it('finds the site across the seam of the map', () => {
		const at = 1e-4;
		const step = nestedStepLevel(2 * METRE, LEVEL, CELLS, undefined, DEEP);
		const { columns } = planNestedGrid(
			MIDDLE.theta,
			2 * Math.PI - at,
			2002 * METRE,
			0.0014,
			LEVEL,
			CELLS,
			step,
			DEEP,
			{ ...boxAround(0), phi: [at, 10 * at] },
			2 * METRE
		);
		expect((cellAt(columns.at, 3 * at) * SIN) / METRE).toBeLessThan(40);
	});

	it('leaves the grid as it is far from the site', () => {
		const far = around(0, 0, 2, boxAround(MIDDLE.phi + 2));
		const step = nestedStepLevel(2 * METRE, LEVEL, CELLS, undefined, DEEP);
		const { theta, phi } = MIDDLE;
		expect(far).toEqual(planNestedGrid(theta, phi, 2002 * METRE, 0.0014, LEVEL, CELLS, step, DEEP));
	});

	it('stays well under the most vertices', () => {
		for (const up of [2, 100, 400, 1500, 6000, 40_000]) {
			for (const away of [0, 2000, 4500, 9000]) {
				// The widest site is 13.5 km from side to side, and 8.6 from top to bottom.
				const { rows, columns } = around(away, away / 2, up, boxAround(MIDDLE.phi, 5.5));
				expect(rows.at.length * columns.at.length).toBeLessThan(350_000);
			}
		}
	});
});

describe('planNestedGrid on a site of any width', () => {
	it('stays under the most vertices, and as fine near the camera', () => {
		const metre = 1 / 6.371e6;
		for (const km of [15, 25, 60, 200]) {
			const half = (km * 1000 * metre) / 2;
			const site = {
				theta: [1 - half, 1 + half] as [number, number],
				phi: [2 - half * 1.2, 2 + half * 1.2] as [number, number],
				minLevel: 9
			};
			for (const up of [2, 300, 3000]) {
				const step = nestedStepLevel(up * metre, 12, 16, undefined, 4);
				const grid = (ground?: typeof site) =>
					planNestedGrid(1, 2, up * metre, 0.0014, 12, 16, step, 4, ground, up * metre);
				const { rows, columns } = grid(site);
				expect(rows.at.length * columns.at.length).toBeLessThanOrEqual(350_000);
				expect(Math.min(...steps(rows.at))).toBeLessThanOrEqual(
					Math.min(...steps(grid().rows.at)) * 1.001
				);
			}
		}
	});
});

describe('siteGround', () => {
	const RAD = Math.PI / 180;
	const direction = (lat: number, lon: number) =>
		({
			x: Math.cos(lat * RAD) * Math.cos(lon * RAD),
			y: Math.sin(lat * RAD),
			z: -Math.cos(lat * RAD) * Math.sin(lon * RAD)
		}) as const;

	/** Tiles `[-1, 1]` around a place at a level of its chart. */
	function patchAt(cap: PatchRange['cap'], level: number, lat: number, lon: number): PatchRange {
		const chart = patchChart({ cap });
		const { x, y, z } = direction(lat, lon);
		const at = chartPoint(chart, x, y, z);
		const across = chart ? 2 ** (level - 1) : 2 ** (level + 1);
		const down = chart ? across : across / 2;
		const [column, row] = [Math.floor(at.x * across), Math.floor(at.y * down)];
		return { cap, max_level: level, x: [column - 1, column + 1], y: [row - 1, row + 1] };
	}

	const angles = ({ x, y, z }: { x: number; y: number; z: number }) => ({
		theta: Math.acos(y),
		phi: Math.atan2(z, -x)
	});

	it.each([
		['north', 67.85, 20.43],
		['south', -77.85, 166.67],
		// On the seam of the map, and beside the middle line of the cap.
		['north', 68, 179.999],
		['south', -70, -179.999],
		['north', 72, 0.0001],
		['north', 72, 90]
	] as const)('has every point of a site on the %s cap at %d, %d', (cap, lat, lon) => {
		const site = patchAt(cap, 14, lat, lon);
		const ground = siteGround({ max_level: 8, patches: [patchAt(cap, 12, lat, lon)] }, site);
		const count = 2 ** 13;
		const [thetas, phis]: number[][] = [[], []];
		for (let i = 0; i <= 12; i++) {
			for (let j = 0; j <= 12; j++) {
				const at = chartDirection(
					patchChart(site),
					(site.x[0] + i / 4) / count,
					(site.y[0] + j / 4) / count
				);
				const { theta, phi } = angles(at);
				thetas.push(theta);
				const middle = (ground.phi[0] + ground.phi[1]) / 2;
				phis.push(phi + 2 * Math.PI * Math.round((middle - phi) / (2 * Math.PI)));
			}
		}
		// Twelve steps a side miss the nearest point to the pole by a hair.
		expect(ground.theta[0]).toBeCloseTo(Math.min(...thetas), 7);
		expect(ground.theta[1]).toBeCloseTo(Math.max(...thetas), 10);
		expect(ground.phi[0]).toBeCloseTo(Math.min(...phis), 10);
		expect(ground.phi[1]).toBeCloseTo(Math.max(...phis), 10);
		expect(ground.minLevel).toBe(9);
	});

	it('goes all the way round where a site has the pole', () => {
		const site = patchAt('south', 14, -90, 0);
		const { theta, phi } = siteGround({ max_level: 8, patches: [site] }, site);
		expect(theta[1]).toBeCloseTo(Math.PI, 12);
		expect(phi).toEqual([0, 2 * Math.PI]);
	});

	it('is the rectangle of the tiles on the map', () => {
		const site: PatchRange = { max_level: 12, x: [100, 103], y: [900, 901] };
		const { theta, phi } = siteGround({ max_level: 8, patches: [site] }, site);
		const tile = Math.PI / 2 ** 12;
		for (const [is, tiles] of [
			[theta[0], 900],
			[theta[1], 902],
			[phi[0], 100],
			[phi[1], 104]
		]) {
			expect(is).toBeCloseTo(tiles * tile, 10);
		}
	});

	it('counts only heights on the chart of the site', () => {
		const site = patchAt('north', 14, 67.85, 20.43);
		// The same tiles, which on the map or the other cap are another place.
		const patches: PatchRange[] = [
			{ ...site, cap: undefined },
			{ ...site, cap: 'south' }
		];
		expect(siteGround({ max_level: 8, patches }, site).minLevel).toBe(8);
		const own = { ...site, min_level: 10 };
		expect(siteGround({ max_level: 8, patches: [...patches, own] }, site).minLevel).toBe(10);
	});

	it('keeps the horizon round high over a site near a pole', () => {
		const site = patchAt('north', 12, 67.9, 21.1);
		const ground = siteGround({ max_level: 8, patches: [site] }, site);
		const altitude = 200 / 6371;
		const step = nestedStepLevel(altitude, 12, 16, undefined, 4);
		const widest = (under?: typeof ground) => {
			const { at } = planNestedGrid(
				ground.theta[0],
				ground.phi[0],
				altitude,
				0.0014,
				12,
				16,
				step,
				4,
				under,
				altitude
			).columns;
			return Math.max(...at.slice(1).map((phi, i) => phi - at[i]));
		};
		expect(widest(ground)).toBeCloseTo(widest(), 10);
	});

	it('gives fine cells and heights on both sides of the seam', () => {
		const metre = 1 / 6.371e6;
		const site = patchAt('north', 12, 68, 180);
		const ground = siteGround({ max_level: 8, patches: [site] }, site);
		for (const phi of [1e-5, 2 * Math.PI - 1e-5]) {
			const theta = 22 * RAD + 1500 * metre;
			const step = nestedStepLevel(2 * metre, 12, 16, undefined, 4);
			const { columns } = planNestedGrid(
				theta,
				phi,
				500 * metre,
				0.0014,
				12,
				16,
				step,
				4,
				ground,
				2 * metre
			);
			for (const side of [columns.at.slice(0, 4), columns.at.slice(-4)]) {
				expect(((side[3] - side[0]) / 3) * Math.sin(theta)).toBeLessThan(40 * metre);
			}
			expect(columns.level[2]).toBeGreaterThanOrEqual(9);
			expect(columns.level.at(-3)).toBeGreaterThanOrEqual(9);
		}
	});
});

describe('buildGridArrays', () => {
	const thetas = Float64Array.of(0, Math.PI / 2, Math.PI);
	const phis = Float64Array.of(0, Math.PI, 2 * Math.PI);

	it('puts each vertex on the sphere, as SphereGeometry does', () => {
		const { positions, uvs } = buildGridArrays(2, thetas, phis);
		// Row 1, column 0: the equator at φ = 0 is −X.
		expect(Array.from(positions.slice(9, 12))).toEqual([-2, expect.closeTo(0, 6), 0]);
		expect(Array.from(uvs.slice(6, 8))).toEqual([0, 0.5]);
	});

	it('lifts each vertex by its own height', () => {
		const rise = new Float32Array(9).fill(10);
		const { positions } = buildGridArrays(2, thetas, phis, rise, 0.01);
		expect(Math.hypot(positions[9], positions[10], positions[11])).toBeCloseTo(2.1, 6);
	});

	it('leaves out the triangles that close to a point at a pole', () => {
		const { indices } = buildGridArrays(1, thetas, phis);
		expect(indices.length).toBe(4 * 3);
	});
});
