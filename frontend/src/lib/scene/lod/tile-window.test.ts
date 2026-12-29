import { describe, expect, it } from 'vitest';
import {
	type Chart,
	FIRST_TILE_LEVEL,
	MAP,
	NORTH,
	type PatchRange,
	SOUTH,
	WINDOW_TILES,
	type WindowPlacement,
	cameraChart,
	chartColumns,
	chartDirection,
	chartPoint,
	chartRows,
	deepestLevel,
	neededLevel,
	patchAwayRad,
	patchOfTile,
	placeWindow,
	onChart,
	slotTile,
	patchesInTile,
	tileVersion,
	windowChain,
	windowHome
} from './tile-window';

/** Unit direction of a latitude and an east longitude, as the sphere mesh has it. */
function direction(latDeg: number, lonDeg: number): [number, number, number] {
	const lat = (latDeg * Math.PI) / 180;
	const lon = (lonDeg * Math.PI) / 180;
	return [Math.cos(lat) * Math.cos(lon), Math.sin(lat), -Math.cos(lat) * Math.sin(lon)];
}

function sinDeg(latDeg: number): number {
	return Math.sin((latDeg * Math.PI) / 180);
}

describe('neededLevel', () => {
	const projScale = 935; // 1080 px tall at a 60° field of view

	it('is negative far away, where two tiles already outdo the screen', () => {
		expect(neededLevel(1, 99, projScale, 6)).toBeLessThan(1);
	});

	it('rises by one each time the distance to the ground halves', () => {
		const at = (range: number) => neededLevel(1, range, projScale, 20);
		expect(at(0.01) - at(0.02)).toBe(1);
		expect(at(0.005) - at(0.01)).toBe(1);
	});

	it('stops at the finest level the pyramid has', () => {
		expect(neededLevel(1, 0.000001, projScale, 6)).toBe(6);
	});
});

describe('chart grids', () => {
	it('gives the map two columns for each row', () => {
		expect([chartColumns(MAP, 4), chartRows(MAP, 4)]).toEqual([32, 16]);
	});

	it('gives a cap a square that is one tile at the first tile level, one window at level 3', () => {
		expect(chartColumns(NORTH, FIRST_TILE_LEVEL)).toBe(1);
		expect(chartColumns(NORTH, 3)).toBe(WINDOW_TILES);
		expect(chartRows(SOUTH, 3)).toBe(WINDOW_TILES);
		expect(chartColumns(NORTH, 6)).toBe(32);
	});
});

describe('chartPoint', () => {
	it('counts the map east from 180°W and south from the north pole', () => {
		const origin = chartPoint(MAP, ...direction(0, 0));
		expect(origin.x).toBeCloseTo(0.5);
		expect(origin.y).toBeCloseTo(0.5);
		expect(chartPoint(MAP, ...direction(45, 90)).x).toBeCloseTo(0.75);
		expect(chartPoint(MAP, ...direction(45, 90)).y).toBeCloseTo(0.25);
		expect(chartPoint(MAP, ...direction(0, -179)).x).toBeCloseTo(1 / 360);
	});

	it('puts a pole at the middle of its cap', () => {
		for (const [chart, lat] of [
			[NORTH, 90],
			[SOUTH, -90]
		] as [Chart, number][]) {
			const pole = chartPoint(chart, ...direction(lat, 0));
			expect(pole.x).toBeCloseTo(0.5);
			expect(pole.y).toBeCloseTo(0.5);
		}
	});

	it('touches latitude 45° at the middle of a cap side, the prime meridian to the right', () => {
		const right = chartPoint(NORTH, ...direction(45, 0));
		expect(right.x).toBeCloseTo(1);
		expect(right.y).toBeCloseTo(0.5);
		expect(chartPoint(SOUTH, ...direction(-45, 0)).x).toBeCloseTo(1);
	});

	it('turns east counter-clockwise in the north and clockwise in the south', () => {
		// 90°E is up the north cap and down the south one.
		expect(chartPoint(NORTH, ...direction(45, 90)).y).toBeCloseTo(0);
		expect(chartPoint(SOUTH, ...direction(-45, 90)).y).toBeCloseTo(1);
	});

	it('places latitude 60° at the stereographic distance from the pole', () => {
		const at = chartPoint(NORTH, ...direction(60, 0));
		const reach = Math.tan((15 * Math.PI) / 180) / Math.tan(Math.PI / 8);
		expect(at.x).toBeCloseTo(0.5 + reach / 2);
	});
});

describe('chartDirection', () => {
	it.each<Chart>([MAP, NORTH, SOUTH])('undoes chartPoint on chart %i', (chart) => {
		for (const [lat, lon] of [
			[58.27, 26.47],
			[67.84, 20.41],
			[-75.1, -123.35],
			[-60.5, 170]
		]) {
			const [x, y, z] = direction(lat, lon);
			const at = chartPoint(chart, x, y, z);
			const back = chartDirection(chart, at.x, at.y);
			expect(Math.hypot(back.x - x, back.y - y, back.z - z)).toBeLessThan(1e-12);
		}
	});
});

describe('cameraChart', () => {
	const bare = { max_level: 9 };
	const over = (lat: number, lon = 26) => {
		const [x, y, z] = direction(lat, lon);
		return { x, y, z };
	};
	/** A pyramid with one sharp patch, of a few tiles, around a place. */
	const withPatch = (chart: Chart, lat: number, lon = 26) => {
		const at = chartPoint(chart, ...direction(lat, lon));
		const x = Math.floor(at.x * chartColumns(chart, 16));
		const y = Math.floor(at.y * chartRows(chart, 16));
		const patch: PatchRange = {
			...(chart !== MAP && { cap: chart === NORTH ? 'north' : 'south' }),
			max_level: 16,
			x: [x - 2, x + 2],
			y: [y - 2, y + 2]
		};
		return { max_level: 9, patches: [patch] };
	};

	it('is the map at low latitudes and the cap of the hemisphere near a pole', () => {
		expect(cameraChart(over(30), bare)).toBe(MAP);
		expect(cameraChart(over(80), bare)).toBe(NORTH);
		expect(cameraChart(over(-80), bare)).toBe(SOUTH);
	});

	it('keeps the chart it had near the line between two', () => {
		expect(cameraChart(over(60), bare, MAP)).toBe(MAP);
		expect(cameraChart(over(60), bare, NORTH)).toBe(NORTH);
		expect(cameraChart(over(-60), bare, SOUTH)).toBe(SOUTH);
	});

	it('does not keep the cap of the other pole', () => {
		expect(cameraChart(over(60), bare, SOUTH)).toBe(MAP);
	});

	it('is that of a patch near the camera, whichever way it came', () => {
		for (const previous of [undefined, MAP, NORTH] as (Chart | undefined)[]) {
			expect(cameraChart(over(59.7), withPatch(MAP, 59.7), previous)).toBe(MAP);
			expect(cameraChart(over(60.3), withPatch(NORTH, 60.3), previous)).toBe(NORTH);
		}
		expect(cameraChart(over(-60.3), withPatch(SOUTH, -60.3), MAP)).toBe(SOUTH);
	});

	it('takes the chart of a patch before its first tiles are in reach', () => {
		const tiles = withPatch(NORTH, 60.3);
		let chart: Chart = MAP;
		for (let lat = 58; lat < 60.3; lat += 0.01) {
			chart = cameraChart(over(lat), tiles, chart);
			const { x, y } = chartPoint(NORTH, ...direction(lat, 26));
			if (deepestLevel(9, tiles.patches, NORTH, x, y) > 9) expect(chart).toBe(NORTH);
		}
		expect(chart).toBe(NORTH);
	});

	it('leaves the chart to the latitude away from a patch', () => {
		const tiles = withPatch(NORTH, 60.3);
		expect(cameraChart(over(60.3, 40), tiles, MAP)).toBe(MAP);
		expect(cameraChart(over(59.7, 40), withPatch(MAP, 59.7), NORTH)).toBe(NORTH);
	});
});

describe('windowChain', () => {
	it('lists a window per level, finest first, on the camera chart', () => {
		expect(windowChain(6, 3, MAP, 0, 6)).toEqual([
			{ chart: MAP, level: 6 },
			{ chart: MAP, level: 5 },
			{ chart: MAP, level: 4 }
		]);
	});

	it('stops at the first tile level', () => {
		expect(windowChain(4, 6, MAP, 0, 6).map((link) => link.level)).toEqual([4, 3, 2, 1]);
	});

	it('is empty below the first tile level', () => {
		expect(windowChain(FIRST_TILE_LEVEL - 1, 6, MAP, 0, 6)).toEqual([]);
	});

	it('holds the map past the side of the camera cap where it shows', () => {
		const horizon = Math.cos((42 * Math.PI) / 180);
		expect(windowChain(6, 6, NORTH, sinDeg(60), 6, false, horizon)).toEqual([
			{ chart: NORTH, level: 6 },
			{ chart: NORTH, level: 5 },
			{ chart: NORTH, level: 4 },
			{ chart: NORTH, level: 3 },
			{ chart: NORTH, level: 2 },
			{ chart: MAP, level: 3 }
		]);
		// Near the pole and close, the side is well past the horizon.
		const close = Math.cos((13 * Math.PI) / 180);
		const charts = windowChain(8, 6, NORTH, sinDeg(85), 8, false, close).map((l) => l.chart);
		expect(charts).not.toContain(MAP);
	});

	it('gives a place left for one cap to the nearer pole', () => {
		const far = Math.cos((85 * Math.PI) / 180);
		expect(windowChain(2, 2, MAP, sinDeg(-10), 6, false, far)).toEqual([
			{ chart: MAP, level: 2 },
			{ chart: SOUTH, level: 2 }
		]);
	});

	it('keeps a cap it holds a little past where it would take one', () => {
		// The pole is 90° away, the horizon 68°: 2° past the reach.
		const horizon = Math.cos((68 * Math.PI) / 180);
		expect(windowChain(3, 6, MAP, 0, 6, false, horizon)).toHaveLength(3);
		expect(windowChain(3, 6, MAP, 0, 6, false, horizon, [MAP, NORTH])).toContainEqual({
			chart: NORTH,
			level: 3
		});
	});

	it('gives a reader of one window after another its caps only in the places left', () => {
		const far = Math.cos((85 * Math.PI) / 180);
		const levels = (count: number) =>
			windowChain(2, count, MAP, 0, 6, true, far).map((l) => `${l.chart}:${l.level}`);
		expect(levels(2)).toEqual(['0:2', '0:1']);
		expect(levels(4)).toEqual(['0:2', '0:1', '1:2', '2:2']);
	});

	it('does not add it far from the caps, or with no place left', () => {
		expect(windowChain(4, 6, MAP, sinDeg(30), 6)).toHaveLength(4);
		expect(windowChain(4, 2, MAP, sinDeg(50), 6)).toHaveLength(2);
		// The chain did not reach the coarsest level.
		expect(windowChain(6, 3, NORTH, sinDeg(80), 6)).toHaveLength(3);
	});

	it('gives each pole in view from the map a cap at the camera level', () => {
		// Far off: the horizon is nearly a quarter turn from the point under the camera.
		const far = Math.cos((85 * Math.PI) / 180);
		expect(windowChain(2, 6, MAP, 0, 6, false, far)).toEqual([
			{ chart: MAP, level: 2 },
			{ chart: MAP, level: 1 },
			{ chart: NORTH, level: 2 },
			{ chart: SOUTH, level: 2 }
		]);
		// A cap of this level is one window, and shows the whole cap.
		expect(windowChain(5, 6, MAP, sinDeg(40), 6, false, far).at(-1)).toEqual({
			chart: NORTH,
			level: 3
		});
	});

	it('gives the caps their places before the coarse levels of the map', () => {
		const far = Math.cos((85 * Math.PI) / 180);
		expect(windowChain(3, 3, MAP, 0, 6, false, far)).toEqual([
			{ chart: MAP, level: 3 },
			{ chart: NORTH, level: 3 },
			{ chart: SOUTH, level: 3 }
		]);
		// One place stays on the map.
		expect(windowChain(3, 2, MAP, 0, 6, false, far)).toEqual([
			{ chart: MAP, level: 3 },
			{ chart: NORTH, level: 3 }
		]);
	});

	it('gives no cap to a pole well past the horizon', () => {
		const near = Math.cos((30 * Math.PI) / 180);
		const charts = windowChain(4, 6, MAP, sinDeg(20), 6, false, near).map((link) => link.chart);
		expect(charts).not.toContain(NORTH);
		expect(charts).not.toContain(SOUTH);
	});

	it('keeps its last places for the levels of the pyramid, past its finest', () => {
		const levels = (count: number) => windowChain(16, count, MAP, 0, 10).map((link) => link.level);
		expect(levels(6)).toEqual([16, 15, 14, 13, 10, 9]);
		expect(levels(4)).toEqual([16, 15, 14, 10]);
		expect(levels(3)).toEqual([16, 15, 10]);
	});

	it('gives the first of those places to the wider patch that holds the ground around', () => {
		const levels = (level: number, count: number) =>
			windowChain(level, count, MAP, 0, 9, false, 1, [], 11).map((link) => link.level);
		expect(levels(16, 6)).toEqual([16, 15, 14, 13, 11, 9]);
		expect(levels(16, 4)).toEqual([16, 15, 11, 9]);
		expect(levels(16, 3)).toEqual([16, 11, 9]);
		expect(levels(13, 6)).toEqual([13, 12, 11, 10, 9, 8]);
		expect(levels(11, 4)).toEqual([11, 10, 9, 8]);
	});

	it('skips no level while the chain reaches the pyramid by itself', () => {
		const levels = windowChain(13, 6, MAP, 0, 10).map((link) => link.level);
		expect(levels).toEqual([13, 12, 11, 10, 9, 8]);
	});

	it('goes from a patch to its pyramid at even steps for a reader of one window after another', () => {
		const levels = (count: number) =>
			windowChain(14, count, MAP, 0, 6, true).map((link) => link.level);
		expect(levels(4)).toEqual([14, 11, 9, 6]);
		expect(levels(3)).toEqual([14, 10, 6]);
	});

	it('gives the first of two places the level half-way to the pyramid', () => {
		const levels = (level: number) =>
			windowChain(level, 2, MAP, 0, 6, true).map((link) => link.level);
		expect(levels(14)).toEqual([10, 6]);
		expect(levels(9)).toEqual([8, 6]);
		expect(levels(7)).toEqual([7, 6]);
	});

	it('keeps every level where the chain has a place for each', () => {
		const levels = windowChain(8, 4, MAP, 0, 6, true).map((link) => link.level);
		expect(levels).toEqual([8, 7, 6, 5]);
	});
});

describe('placeWindow', () => {
	it('centres on the point under the camera', () => {
		// Level 4: 32 columns, 16 rows. The map centre is tile (16, 8).
		expect(placeWindow(MAP, 4, 0.5, 0.5)).toEqual({ chart: MAP, level: 4, tx0: 14, ty0: 6 });
	});

	it('wraps the map across the 180° meridian', () => {
		expect(placeWindow(MAP, 4, 0.01, 0.5).tx0).toBe(chartColumns(MAP, 4) - 2);
	});

	it('stops at the poles instead of leaving the map', () => {
		expect(placeWindow(MAP, 4, 0.5, 0.001).ty0).toBe(0);
		expect(placeWindow(MAP, 4, 0.5, 0.999).ty0).toBe(chartRows(MAP, 4) - WINDOW_TILES);
	});

	it('stops at the sides of a cap, also for a camera past them', () => {
		const last = chartColumns(NORTH, 5) - WINDOW_TILES;
		expect(placeWindow(NORTH, 5, 0.99, 0.5).tx0).toBe(last);
		expect(placeWindow(NORTH, 5, 1.4, -0.3)).toEqual({ chart: NORTH, level: 5, tx0: last, ty0: 0 });
	});

	it('covers the whole cap at level 3', () => {
		expect(placeWindow(SOUTH, 3, 0.9, 0.1)).toMatchObject({ tx0: 0, ty0: 0 });
	});

	it('holds still while the camera stays near its middle', () => {
		const first = placeWindow(MAP, 4, 0.5, 0.5);
		const nudged = placeWindow(MAP, 4, 0.5 + 0.5 / chartColumns(MAP, 4), 0.5, first);
		expect(nudged).toBe(first);
	});

	it('follows once the camera is most of a tile off centre', () => {
		const first = placeWindow(MAP, 4, 0.5, 0.5);
		const moved = placeWindow(MAP, 4, 0.5 + 1 / chartColumns(MAP, 4), 0.5, first);
		expect(moved.tx0).toBe(first.tx0 + 1);
	});

	it('does not chase a camera that sits past the last row at a pole', () => {
		const first = placeWindow(MAP, 4, 0.5, 0.001);
		expect(placeWindow(MAP, 4, 0.5, 0.0001, first)).toBe(first);
	});

	it('holds across the 180° meridian', () => {
		const first = placeWindow(MAP, 4, 0.999, 0.5);
		expect(placeWindow(MAP, 4, 0.001, 0.5, first)).toBe(first);
	});

	it('starts afresh on another chart or level', () => {
		const first = placeWindow(MAP, 5, 0.5, 0.5);
		expect(placeWindow(NORTH, 5, 0.5, 0.5, first).chart).toBe(NORTH);
		expect(placeWindow(MAP, 4, 0.5, 0.5, first).level).toBe(4);
	});
});

describe('onChart', () => {
	it('leaves out what lies past a chart narrower than a window', () => {
		expect(onChart(NORTH, 1, 0, 0)).toBe(true);
		expect(onChart(NORTH, 1, 1, 0)).toBe(false);
		expect(onChart(SOUTH, 2, 1, 2)).toBe(false);
		expect(onChart(MAP, 1, 3, 1)).toBe(true);
		expect(onChart(MAP, 1, 3, 2)).toBe(false);
	});

	it('keeps every slot of a cap one window wide', () => {
		const placement = placeWindow(NORTH, 1, 0.5, 0.5);
		const tiles = [];
		for (let slot = 0; slot < WINDOW_TILES * WINDOW_TILES; slot++) {
			const { x, y } = slotTile(placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
			if (onChart(NORTH, 1, x, y)) tiles.push(`${x}/${y}`);
		}
		expect(tiles).toEqual(['0/0']);
	});
});

describe('slotTile', () => {
	it('gives every slot a different tile of the window', () => {
		for (const placement of [
			placeWindow(MAP, 5, 0.37, 0.61),
			placeWindow(MAP, 4, 0.999, 0.5),
			placeWindow(NORTH, 6, 0.8, 0.3)
		]) {
			const seen = new Set<string>();
			for (let sy = 0; sy < WINDOW_TILES; sy++) {
				for (let sx = 0; sx < WINDOW_TILES; sx++) {
					const { x, y } = slotTile(placement, sx, sy);
					expect(x % WINDOW_TILES).toBe(sx);
					expect(y % WINDOW_TILES).toBe(sy);
					expect(x).toBeLessThan(chartColumns(placement.chart, placement.level));
					expect(y - placement.ty0).toBeGreaterThanOrEqual(0);
					expect(y - placement.ty0).toBeLessThan(WINDOW_TILES);
					seen.add(`${x}/${y}`);
				}
			}
			expect(seen.size).toBe(WINDOW_TILES * WINDOW_TILES);
		}
	});

	it('keeps a tile in its slot when the window moves', () => {
		const first = placeWindow(MAP, 5, 0.5, 0.5);
		const moved = placeWindow(MAP, 5, 0.5 + 1 / chartColumns(MAP, 5), 0.5);
		let kept = 0;
		for (let sy = 0; sy < WINDOW_TILES; sy++) {
			for (let sx = 0; sx < WINDOW_TILES; sx++) {
				const a = slotTile(first, sx, sy);
				const b = slotTile(moved, sx, sy);
				if (a.x === b.x && a.y === b.y) kept++;
			}
		}
		expect(kept).toBe(WINDOW_TILES * (WINDOW_TILES - 1));
	});
});

describe('patches', () => {
	// Jezero's: levels 11 to 16 of the Mars pyramid.
	const patches: PatchRange[] = [{ max_level: 16, x: [93652, 93783], y: [25970, 26102] }];
	const inside = { x: 93700 / chartColumns(MAP, 16), y: 26000 / chartRows(MAP, 16) };

	it('has the tiles of its range at its own level', () => {
		expect(patchOfTile(patches, MAP, 16, 93652, 25970)).toBe(patches[0]);
		expect(patchOfTile(patches, MAP, 16, 93783, 26102)).toBe(patches[0]);
		expect(patchOfTile(patches, MAP, 16, 93651, 25970)).toBeUndefined();
		expect(patchOfTile(patches, MAP, 16, 93652, 26103)).toBeUndefined();
	});

	it('has the tiles above those at each coarser level', () => {
		expect(patchOfTile(patches, MAP, 11, 2926, 811)).toBe(patches[0]);
		expect(patchOfTile(patches, MAP, 11, 2930, 815)).toBe(patches[0]);
		expect(patchOfTile(patches, MAP, 11, 2925, 811)).toBeUndefined();
		expect(patchOfTile(patches, MAP, 11, 2931, 815)).toBeUndefined();
	});

	it('has no tile past its finest level', () => {
		expect(patchOfTile(patches, MAP, 17, 93700 * 2, 26000 * 2)).toBeUndefined();
	});

	it('takes a camera over it deeper than the pyramid goes', () => {
		expect(deepestLevel(10, patches, MAP, inside.x, inside.y)).toBe(16);
		expect(deepestLevel(10, patches, MAP, inside.x + 0.01, inside.y)).toBe(10);
		expect(deepestLevel(10, undefined, MAP, inside.x, inside.y)).toBe(10);
	});

	it('takes a camera beside it as deep as a window still reaches it', () => {
		// Tiles of level 16 east of the last column.
		const east = (tiles: number) => (93784 + tiles) / chartColumns(MAP, 16);
		expect(deepestLevel(10, patches, MAP, east(1), inside.y)).toBe(16);
		expect(deepestLevel(10, patches, MAP, east(2.5), inside.y)).toBe(15);
		expect(deepestLevel(10, patches, MAP, east(20), inside.y)).toBe(12);
		expect(deepestLevel(10, patches, MAP, east(100), inside.y)).toBe(10);
	});

	it('counts the reach the short way around the globe', () => {
		const first: PatchRange[] = [{ max_level: 16, x: [0, 99], y: [25970, 26102] }];
		const west = 1 - 1 / chartColumns(MAP, 16);
		expect(deepestLevel(10, first, MAP, west, inside.y)).toBe(16);
	});

	describe('in the levels of the map', () => {
		// The last four levels of the pyramid show the patch: 10 down to 7.
		const pyramid = {
			version: 'map',
			max_level: 10,
			patches: [{ ...patches[0], version: 'jezero', map_levels: 4 }]
		};

		it('gives its token to the tiles of the map under it', () => {
			expect(tileVersion(pyramid, MAP, 10, 1463, 405)).toBe('jezero');
			expect(tileVersion(pyramid, MAP, 7, 182, 50)).toBe('jezero');
		});

		it('is in those tiles and in its own', () => {
			expect(patchesInTile(pyramid, MAP, 7, 182, 50)).toEqual(pyramid.patches);
			expect(patchesInTile(pyramid, MAP, 6, 91, 25)).toEqual([]);
			expect(patchesInTile(pyramid, MAP, 16, 93700, 26000)).toEqual(pyramid.patches);
			expect(patchesInTile(pyramid, MAP, 16, 90000, 26000)).toEqual([]);
		});

		it('leaves the pyramid its token beside it and above its levels', () => {
			expect(tileVersion(pyramid, MAP, 10, 1462, 405)).toBe('map');
			expect(tileVersion(pyramid, MAP, 6, 91, 25)).toBe('map');
		});

		it('leaves a pyramid whose patches stay out of the map its token', () => {
			const plain = { ...pyramid, patches: [{ ...patches[0], version: 'jezero' }] };
			expect(tileVersion(plain, MAP, 10, 1463, 405)).toBe('map');
			expect(tileVersion({ version: 'map', max_level: 10 }, MAP, 10, 1463, 405)).toBe('map');
		});

		it('names each patch on a tile that two share', () => {
			const beside: PatchRange = { max_level: 16, x: [93900, 94000], y: [25970, 26102] };
			const both = {
				...pyramid,
				patches: [...pyramid.patches, { ...beside, version: 'beside', map_levels: 4 }]
			};
			expect(tileVersion(both, MAP, 7, 183, 50)).toBe('jezero.beside');
			expect(tileVersion(both, MAP, 10, 1467, 405)).toBe('beside');
		});
	});
});

describe('patches on a cap', () => {
	// Phoenix's: levels 11 to 16 of the north cap, at u 0.362 and v 0.690.
	const patches: PatchRange[] = [
		{ cap: 'north', max_level: 16, x: [11860, 11935], y: [22610, 22685] }
	];
	const inside = { x: 11900 / chartColumns(NORTH, 16), y: 22650 / chartRows(NORTH, 16) };

	it('has tiles of its own cap only', () => {
		expect(patchOfTile(patches, NORTH, 16, 11860, 22610)).toBe(patches[0]);
		expect(patchOfTile(patches, NORTH, 13, 11860 >> 3, 22610 >> 3)).toBe(patches[0]);
		expect(patchOfTile(patches, MAP, 16, 11860, 22610)).toBeUndefined();
		expect(patchOfTile(patches, SOUTH, 16, 11860, 22610)).toBeUndefined();
	});

	it('takes a camera over it deeper on its cap only', () => {
		expect(deepestLevel(10, patches, NORTH, inside.x, inside.y)).toBe(16);
		expect(deepestLevel(10, patches, MAP, inside.x, inside.y)).toBe(10);
		expect(deepestLevel(10, patches, SOUTH, inside.x, inside.y)).toBe(10);
	});

	it('gives its token to the tiles of the cap under it', () => {
		const pyramid = {
			version: 'map',
			max_level: 10,
			patches: [{ ...patches[0], version: 'phoenix', map_levels: 4 }]
		};
		expect(tileVersion(pyramid, NORTH, 10, 11900 >> 6, 22650 >> 6)).toBe('phoenix');
		expect(tileVersion(pyramid, MAP, 10, 11900 >> 6, 22650 >> 6)).toBe('map');
	});
});

describe('windowHome', () => {
	it('is the camera point counted from the window corner, in tiles', () => {
		const placement = placeWindow(MAP, 16, 0.7148, 0.3967);
		const home = windowHome(placement, 0.7148, 0.3967);
		expect(home.x).toBeCloseTo(0.7148 * chartColumns(MAP, 16) - placement.tx0, 6);
		expect(home.y).toBeCloseTo(0.3967 * chartRows(MAP, 16) - placement.ty0, 6);
		expect(home.x).toBeGreaterThan(0);
		expect(home.x).toBeLessThan(WINDOW_TILES);
	});

	it('does not wrap on a cap, which ends at its sides', () => {
		const placement: WindowPlacement = { chart: NORTH, level: 3, tx0: 0, ty0: 0 };
		const home = windowHome(placement, 0.8, 0.3);
		expect(home.x).toBeCloseTo(3.2, 9);
		expect(home.y).toBeCloseTo(1.2, 9);
	});

	it('goes the short way around for a window across the 180° meridian', () => {
		// Its west corner is three tiles before the east edge of the map.
		const placement: WindowPlacement = {
			chart: MAP,
			level: 5,
			tx0: chartColumns(MAP, 5) - 3,
			ty0: 14
		};
		const home = windowHome(placement, 0.5 / chartColumns(MAP, 5), 0.5);
		expect(home.x).toBeCloseTo(3.5, 9);
	});
});

describe('a patch on a wider patch, by rows', () => {
	const wide = { max_level: 11, x: [1000, 1007], y: [600, 607] } as const;
	// Rows of level 12 that step east, with a gap to the corner of the rectangle.
	const deep = {
		min_level: 12,
		max_level: 14,
		x: [2004 * 4, 2007 * 4 + 3],
		y: [1204 * 4, 1205 * 4 + 3],
		rows: {
			level: 12,
			x: [
				[2004, 2005],
				[2005, 2007]
			]
		}
	} as const;
	const patches = [wide, deep] as unknown as PatchRange[];
	const at = (level: number, x: number, y: number) => patchOfTile(patches, MAP, level, x, y);

	it('has the tiles of its rows only', () => {
		expect(at(12, 2005, 1204)).toBe(deep);
		expect(at(12, 2006, 1204)).toBeUndefined();
		expect(at(14, 2005 * 4 + 3, 1204 * 4 + 3)).toBe(deep);
		expect(at(14, 2006 * 4, 1204 * 4 + 3)).toBeUndefined();
		expect(at(14, 2006 * 4, 1205 * 4)).toBe(deep);
	});

	it('leaves the levels under its first to the wider patch', () => {
		expect(at(11, 1002, 602)).toBe(wide);
	});

	it('is as deep as a window reaches a row, not the rectangle', () => {
		const point = (x: number, y: number) => [x / 2 ** 15, y / 2 ** 14] as const;
		const over = point(2007.5 * 4, 1205.5 * 4);
		expect(deepestLevel(9, patches, MAP, ...over)).toBe(14);
		// In the empty corner, two level-12 tiles east of the first row and one north of the next.
		expect(deepestLevel(9, patches, MAP, ...point(2007.9 * 4, 1204 * 4))).toBe(12);
		expect(patchAwayRad(deep as unknown as PatchRange, MAP, ...over)).toBe(0);
	});
});
