import { describe, expect, it } from 'vitest';
import type { TilePatch } from '#lib/scene/types.ts';
import {
	type SiteFile,
	type StructureTile,
	drawnTiles,
	nearestSite,
	planStructures,
	structureRoots
} from './structure-tiles';
import { CAP_EDGE, MAP, chartDirection } from './tile-window';

/** One root, its four children 300 m wide, and four under the first of them. */
function site(): SiteFile {
	const tiles: SiteFile['tiles'] = { '13/0/0': { triangles: 100, box: [0, 0, 0, 600, 50, 600] } };
	for (const [x, y] of [
		[0, 0],
		[1, 0],
		[0, 1],
		[1, 1]
	]) {
		tiles[`14/${x}/${y}`] = {
			triangles: 100,
			box: [x * 300, 0, y * 300, x * 300 + 300, 50, y * 300 + 300]
		};
		tiles[`15/${x}/${y}`] = {
			triangles: 100,
			box: [x * 150, 0, y * 150, x * 150 + 150, 50, y * 150 + 150]
		};
	}
	return { lat: 0, lon: 0, top: 13, error: { 13: 8, 14: 3, 15: 0 }, tiles };
}

const keys = (tiles: Iterable<StructureTile>) => [...tiles].map((tile) => tile.key).sort();
const at = (metres: number) => ({ x: 0, y: 0, z: -metres });
const PROJ = 1000;
const all = () => true;

describe('planStructures', () => {
	const roots = structureRoots(site());

	it('wants nothing where the site is too small to see', () => {
		expect(planStructures(roots, at(50_000), PROJ, 1e6, all).want).toEqual([]);
	});

	it('splits a tile only once its error shows', () => {
		expect(keys(planStructures(roots, at(5000), PROJ, 1e6, all).cut)).toEqual(['13/0/0']);
		expect(planStructures(roots, at(2000), PROJ, 1e6, all).cut.size).toBe(4);
		expect(keys(planStructures(roots, at(10), PROJ, 1e6, all).cut)).toContain('15/0/0');
	});

	it('keeps to the budget, with the detail where it shows most', () => {
		const { cut } = planStructures(roots, at(10), PROJ, 400, all);
		expect(keys(cut)).toEqual(['14/0/0', '14/0/1', '14/1/0', '14/1/1']);
	});

	it('spends the budget on the tiles in the frame first', () => {
		const file = site();
		for (const x of [2, 3])
			file.tiles[`15/${x}/0`] = { triangles: 100, box: [x * 150, 0, 0, x * 150 + 150, 50, 150] };
		// Room to split the root and one tile under it.
		const split = (seen: (box: number[]) => boolean) =>
			keys(planStructures(structureRoots(file), at(200), PROJ, 700, seen).cut);
		expect(split(all)).toContain('15/0/0');
		expect(split((box) => box[3] > 300)).toEqual([
			'14/0/0',
			'14/0/1',
			'14/1/1',
			'15/2/0',
			'15/3/0'
		]);
	});

	it('loads a tile after those above it', () => {
		const levels = planStructures(roots, at(10), PROJ, 1e6, all).want.map((tile) => tile.level);
		expect(levels).toEqual([...levels].sort((a, b) => a - b));
	});
});

describe('drawnTiles', () => {
	const roots = structureRoots(site());
	const [root] = roots;
	const near = planStructures(roots, at(10), PROJ, 1e6, all).cut;
	const far = planStructures(roots, at(5000), PROJ, 1e6, all).cut;
	const drawn = (cut: Set<StructureTile>, loaded: string[]) =>
		keys(drawnTiles(roots, cut, (tile) => loaded.includes(tile.key)));

	it('keeps a tile until all those under it are in', () => {
		const some = ['13/0/0', '14/0/0', '14/1/0', '14/0/1'];
		expect(drawn(near, some)).toEqual(['13/0/0']);
		expect(drawn(near, [...some, '14/1/1'])).toEqual(['14/0/0', '14/0/1', '14/1/0', '14/1/1']);
	});

	it('keeps the fine tiles until the coarse one is in', () => {
		const fine = keys(root.children);
		expect(drawn(far, fine)).toEqual(fine);
		expect(drawn(far, [...fine, '13/0/0'])).toEqual(['13/0/0']);
	});

	it('draws what there is where nothing stands in for the rest', () => {
		expect(drawn(near, ['14/1/0'])).toEqual(['14/1/0']);
	});

	it('draws what is under a tile that holds nothing as it comes in', () => {
		const file = site();
		file.tiles['13/0/0'].triangles = 0;
		const bare = structureRoots(file);
		const { cut } = planStructures(bare, at(10), PROJ, 1e6, all);
		const has = (tile: StructureTile) => !tile.triangles || tile.key === '14/1/0';
		expect(keys(drawnTiles(bare, cut, has))).toEqual(['14/1/0']);
	});
});

describe('nearestSite', () => {
	const patch = (id: string, column: number, structures = true): TilePatch => ({
		id,
		source: '',
		organisation: '',
		version: 'a',
		max_level: 9,
		x: [column, column + 1],
		y: [255, 256],
		...(structures && { structures: { version: 'b', credits: [] } })
	});

	it('is the nearest patch with structures, in radians', () => {
		const near = nearestSite(
			[patch('far', 500), patch('bare', 199, false), patch('near', 210)],
			chartDirection(MAP, 200 / 1024, 0.5)
		);
		expect(near?.patch.id).toBe('near');
		expect(near?.rad).toBeCloseTo((2 * Math.PI * 11) / 1024, 9);
	});

	it('measures across the edge of the map', () => {
		const near = nearestSite(
			[patch('east', 1021), patch('west', 20)],
			chartDirection(MAP, 1 / 1024, 0.5)
		);
		expect(near?.patch.id).toBe('east');
		expect(near?.rad).toBeCloseTo((2 * Math.PI * 3) / 1024, 9);
	});

	it('measures to a patch on a cap', () => {
		// Two columns to the right of the pole: on the prime meridian.
		const cap = { ...patch('cap', 129), y: [127, 128] as [number, number], cap: 'north' as const };
		const near = nearestSite([cap, patch('map', 300)], { x: 0, y: 1, z: 0 });
		expect(near?.patch.id).toBe('cap');
		expect(near?.rad).toBeCloseTo(2 * Math.atan((2 / 128) * CAP_EDGE), 9);
	});

	it('is nothing without structures', () => {
		expect(nearestSite([patch('bare', 1, false)], chartDirection(MAP, 0, 0.5))).toBeUndefined();
		expect(nearestSite(undefined, chartDirection(MAP, 0, 0.5))).toBeUndefined();
	});
});
