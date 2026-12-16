/**
 * The candidates that the name trees offer: rows in view whose dot draws,
 * brightest first, with the IAU bonus, and rows of rank `name` after all
 * others; none without a name tree. Then the body of a candidate: made from
 * its row, named in the reader's language, with the radius of its place.
 */

import { Frustum, Matrix4, PerspectiveCamera } from 'three';
import { beforeEach, describe, expect, it, vi } from 'vitest';

let locale = 'en';
let localNames = new Map<string, { name: string; isMinor: boolean }>();

vi.mock('#lib/fetch/position/labels.ts', () => ({
	fetchLabels: vi.fn(() => Promise.resolve(localNames))
}));
vi.mock('#lib/host.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/host.ts')>()),
	getLocale: () => locale
}));

import { fetchLabels } from '#lib/fetch/position/labels.ts';
import { ObjectType } from '#lib/types/objects.ts';
import type { ViewCandidate } from '#lib/scene/focus/view-promotion.ts';
import { RenderTreeCandidates } from './candidates';
import type { RowNode, RowTree, RowTreeEntry } from './row-tree';
import type { StarfieldSystem } from './starfield';
import { treeToScene } from './tree';

const IAU = 2;
const NAME = 0;
/** Sirius: an ID that names a table. */
const STAR = 22137869;
const KEY = `x-${STAR}`;

interface FakeRow {
	id: number;
	z: number;
	range: number;
	rank?: number;
	/** The radius of the place, pc. */
	size?: number;
}

/** A node of `mw/label` in pc, its rows on the line of sight, the largest range first. */
function labelNode(rows: FakeRow[]): RowNode {
	const sorted = [...rows].sort((a, b) => b.range - a.range);
	const columns: Record<string, Float32Array> = {
		x: Float32Array.from(sorted, () => 0),
		y: Float32Array.from(sorted, () => 0),
		z: Float32Array.from(sorted, (r) => r.z),
		range: Float32Array.from(sorted, (r) => r.range),
		size: Float32Array.from(sorted, (r) => r.size ?? 0)
	};
	return {
		name: 'r',
		pcPerUnit: 1,
		origin: [0, 0, 0],
		info: { centre: [0, 0, 0], half: 100, maxRange: sorted[0].range },
		container: {
			rows: sorted.length,
			float32: (name: string) => columns[name],
			uint8: () => Uint8Array.from(sorted, (r) => r.rank ?? 1)
		},
		ids: {
			id: Float64Array.from(sorted, (r) => r.id),
			name: { get: (i: number) => `Star ${sorted[i].id}` }
		}
	} as unknown as RowNode;
}

const ENTRY = {
	range_limit_mag: 6.5,
	ranks: { iau: IAU, object: 1, name: NAME }
} as unknown as RowTreeEntry;

/** A camera at the origin looking down +z of the tree, and a source on `rows`. */
function sight(
	rows: FakeRow[],
	options: { limit?: number | null; entry?: RowTreeEntry | null } = {}
) {
	const { limit = 6.5, entry = ENTRY } = options;
	const node = labelNode(rows);
	const update = vi.fn();
	const tree = {
		name: 'mw/label',
		entry,
		update,
		loaded: () => ({ epoch: 1, nodes: [node] })
	} as unknown as RowTree;
	const starfield = { drawnLimit: () => limit } as unknown as StarfieldSystem;
	const camera = new PerspectiveCamera(60, 1, 1, 1e9);
	const ahead = treeToScene(0, 0, 10, { x: 0, y: 0, z: 0 });
	camera.lookAt(ahead.x, ahead.y, ahead.z);
	camera.updateMatrixWorld();
	const clip = new Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
	const cone = {
		camera: [0, 0, 0],
		basis: [0, 0, 0],
		clip,
		frustum: new Frustum().setFromProjectionMatrix(clip)
	} as const;
	const source = new RenderTreeCandidates(starfield, [tree]);
	const offers = () => {
		const out: ViewCandidate[] = [];
		source.candidates(cone as never, 4, out);
		return out;
	};
	const keys = () => offers().map((c) => c.body.data.id);
	return { offers, keys, update };
}

beforeEach(() => {
	locale = 'en';
	localNames = new Map();
	vi.mocked(fetchLabels).mockClear();
});

describe('the candidates in view', () => {
	it('come brightest first, and only in view', () => {
		const { keys } = sight([
			{ id: 1, z: 10, range: 500 },
			{ id: 2, z: 10, range: 1000 },
			{ id: 3, z: -10, range: 2000 }
		]);
		expect(keys()).toEqual(['x-2', 'x-1']);
	});

	it('are the rows whose dot draws under the drawn limit', () => {
		// From 10 pc: ratios 100, 5 and 0.5. A ratio under 1 draws no dot at 6.5,
		// one under 10 none at 1.5.
		const rows = [
			{ id: 1, z: 10, range: 1000 },
			{ id: 2, z: 10, range: 50 },
			{ id: 3, z: 10, range: 5 }
		];
		expect(sight(rows).keys()).toEqual(['x-1', 'x-2']);
		expect(sight(rows, { limit: 1.5 }).keys()).toEqual(['x-1']);
	});

	it('count an IAU name 3 mag brighter', () => {
		const { keys } = sight([
			{ id: 1, z: 10, range: 1000 },
			{ id: 2, z: 10, range: 500, rank: IAU },
			{ id: 3, z: 10, range: 100, rank: IAU }
		]);
		expect(keys()).toEqual(['x-2', 'x-1', 'x-3']);
	});

	it('take rows of rank name only after all others', () => {
		const { keys } = sight([
			{ id: 1, z: 10, range: 100 },
			{ id: 2, z: 10, range: 1000, rank: NAME },
			{ id: 3, z: 10, range: 500, rank: NAME }
		]);
		expect(keys()).toEqual(['x-1', 'x-2', 'x-3']);
	});

	it('measure the depth of rows of rank name against their own kind', () => {
		// From 10 pc, 13 mag under a ratio of 100 is a ratio of 0.25.
		const { keys } = sight(
			[
				{ id: 1, z: 10, range: 1e6 },
				{ id: 2, z: 10, range: 1000, rank: NAME },
				{ id: 3, z: 10, range: 50, rank: NAME },
				{ id: 4, z: 10, range: 2, rank: NAME }
			],
			{ limit: 11.5 }
		);
		expect(keys()).toEqual(['x-1', 'x-2', 'x-3']);
	});

	it('walk the name tree to the drawn limit', () => {
		const { keys, update } = sight([{ id: 1, z: 10, range: 1000 }], { limit: 11.5 });
		keys();
		expect(update.mock.calls[0][2]).toBeCloseTo(10);
	});

	it('are none without a name tree, or while the render tree is not walked', () => {
		const rows = [{ id: 1, z: 10, range: 1000 }];
		const none = sight(rows, { entry: null });
		expect(none.keys()).toEqual([]);
		// The update fetches the entry.
		expect(none.update).toHaveBeenCalledTimes(1);
		expect(sight(rows, { limit: null }).keys()).toEqual([]);
	});
});

describe('the body of a candidate', () => {
	it("is its row's ID, name and place, with no record", () => {
		const { offers } = sight([{ id: STAR, z: 10, range: 1000 }]);
		const [{ body, scene }] = offers();
		expect(body.data).toMatchObject({ id: KEY, name: `Star ${STAR}` });
		expect(body.data.objectType).toBe(ObjectType.EXTRASOLAR);
		expect(body.rowPlace).toEqual(scene);
		expect(body.extrasolar).toBeUndefined();
		expect(body.placeRadiusPc).toBeUndefined();
		expect(fetchLabels).not.toHaveBeenCalled();
	});

	it('takes the radius of a place from its row', () => {
		const { offers } = sight([{ id: STAR, z: 10, range: 1000, size: 2.5 }]);
		expect(offers()[0].body.placeRadiusPc).toBe(2.5);
	});

	it("takes the name of the reader's language, once those names load", async () => {
		locale = 'fr';
		localNames = new Map([[KEY, { name: 'Sirius (fr)', isMinor: false }]]);
		const { offers } = sight([{ id: STAR, z: 10, range: 1000 }]);
		expect(offers()).toEqual([]);
		expect(fetchLabels).toHaveBeenCalledWith('x');
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(offers()[0].body.data.name).toBe('Sirius (fr)');
	});
});
