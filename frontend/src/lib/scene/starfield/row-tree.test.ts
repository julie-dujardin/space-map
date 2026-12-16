/**
 * The walk of a row tree: which nodes it loads, nearest first, under its byte
 * cap; what it drops; the units and offsets of `gx/nebula`; a name tree's
 * scaled ranges and the names in its node files; loads that land after their
 * abort or the tree's end; and an export with no such tree.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Container } from '#lib/fetch/extrasolar/container.ts';
import type { ExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
import { encode, type ColumnSpec } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import type { Vec3 } from '#lib/scene/starfield/tree.ts';
import type { RowTreeEntry } from './row-tree';

const TOKEN = '0123456789abcdef';
const HALF = 1000;
const ROWS = 10;
/** Child k's largest range, as the root lists it. */
let ranges: number[] = [];
let trees: Record<string, RowTreeEntry> = {};
let allow = true;
let metadataCalls = 0;
const fetched: { path: string; priority?: RequestPriority }[] = [];
/** While set, node files wait for it. */
let hold: Promise<void> | null = null;

/** A node of `ROWS` rows: the 80-byte info block, whose child ranges the
 *  walk reads, and the nine columns of a nebula tree. The walk places a
 *  child's box by its parent's. */
function nodeFile(name: string, label = false): Container {
	const info = new DataView(new ArrayBuffer(80));
	const root = name === 'r';
	if (root) ranges.forEach((r, k) => info.setFloat32(40 + 4 * k, r, true));
	info.setUint8(72, name.length - 1);
	info.setUint8(73, root ? 0xff : 0);
	const values = Array.from({ length: ROWS }, (_, i) => i);
	const id = values.map((i) => rowId(name, i));
	const floats = (names: string[]): ColumnSpec[] =>
		names.map((column) => ({ name: column, type: 'float32', values }));
	const columns: ColumnSpec[] = label
		? [
				...floats(['x', 'y', 'z', 'range']),
				{ name: 'id', type: 'id', values: id },
				{ name: 'name', type: 'string', values: id.map((i) => `N${i}`) },
				{ name: 'rank', type: 'uint8', values }
			]
		: floats(['x', 'y', 'z', 'range', 'mag', 'class', 'size', 'minor', 'angle']);
	const payload = encode(3, TOKEN, ROWS, columns, new Uint8Array(info.buffer));
	return new Container(payload.buffer as ArrayBuffer);
}

/** The ID of row i of node `name`. */
const rowId = (name: string, row: number) =>
	1e6 * name.length + 1000 * Number(name.slice(1)) + row + 1;

function idFile(name: string): Container {
	const id = Array.from({ length: ROWS }, (_, i) => rowId(name, i));
	const payload = encode(4, TOKEN, ROWS, [
		{ name: 'id', type: 'id', values: id },
		{ name: 'name', type: 'string', values: id.map((i) => `N${i}`) }
	]);
	return new Container(payload.buffer as ArrayBuffer);
}

vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>()),
	extrasolarAllowed: () => allow,
	fetchExtrasolarMetadata: async (): Promise<ExtrasolarMetadata> => {
		metadataCalls++;
		return {
			format: 1,
			exported: '',
			registry: { ingest: 1, host: 'test' },
			tables: {},
			trees: trees as ExtrasolarMetadata['trees'],
			credits: []
		};
	},
	fetchExtrasolarFile: async (path: string, _token: string, init?: RequestInit) => {
		fetched.push({ path, priority: init?.priority });
		if (hold && path.includes('/node/')) await hold;
		const name = path.replace(/^.*\//, '').replace('.bin.gz', '');
		if (path.includes('/id/')) return idFile(name);
		return nodeFile(name, path.includes('/label/'));
	}
}));

const { RowTree } = await import('./row-tree');

/** A node file and its ID file. The walk guesses as much for a node not in. */
const NODE_BYTES = nodeFile('r0').buffer.byteLength;
const ID_BYTES = idFile('r0').buffer.byteLength;
const FULL = NODE_BYTES + ID_BYTES;

const MW = 'mw/nebula';
const GX = 'gx/nebula';
const LABEL = 'mw/label';
const entry: RowTreeEntry = {
	token: TOKEN,
	root: 'mw/nebula/node/r.bin.gz',
	node: 'mw/nebula/node/{name}.bin.gz',
	ids: 'mw/nebula/id/{name}.bin.gz',
	centre: [0, 0, 0],
	half_size: HALF,
	// 64 bytes a row: a guess of FULL.
	node_rows: Math.ceil(FULL / 64),
	units: 'pc',
	frame: 'ICRS',
	nodes: 9,
	depth: 1,
	rows: 90,
	columns: [],
	id_columns: [],
	distribution: 'open'
};

/** `gx/nebula`: Mpc, offsets from the point of a box nearest the barycentre. */
const gxEntry: RowTreeEntry = {
	...entry,
	root: 'gx/nebula/node/r.bin.gz',
	node: 'gx/nebula/node/{name}.bin.gz',
	ids: 'gx/nebula/id/{name}.bin.gz',
	centre: [0.4, 0.4, 0.4],
	half_size: 1,
	units: 'Mpc',
	offsets: 'nearest-to-origin'
};

let clock = 0;

async function settle(tree: InstanceType<typeof RowTree>, cam: Vec3): Promise<void> {
	for (let i = 0; i < 20; i++) {
		clock += 200;
		tree.update(cam, clock);
		await new Promise((resolve) => setTimeout(resolve, 0));
	}
}

const nodesOf = () =>
	fetched.filter((f) => f.path.includes('/node/')).map((f) => f.path.slice(15, -7));
const loadedOf = (tree: InstanceType<typeof RowTree>) => tree.loaded().nodes.map((n) => n.name);

/** In child 0's box; child 1 is 600 pc away, child 7 1039 pc. */
const NEAR_0: Vec3 = [-600, -600, -600];
const NEAR_7: Vec3 = [600, 600, 600];

const walk = (name = MW, budget = 1e9) =>
	new RowTree(
		name,
		() => budget,
		() => {}
	);

beforeEach(() => {
	ranges = [10, 700, 10, 10, 10, 10, 10, 2000];
	trees = { [MW]: entry };
	allow = true;
	metadataCalls = 0;
	fetched.length = 0;
	hold = null;
});

describe('the nebula tree', () => {
	it('loads the nodes whose largest range reaches the camera, nearest first', async () => {
		const tree = walk();
		await settle(tree, NEAR_0);
		expect(nodesOf()).toEqual(['r', 'r0', 'r1', 'r7']);
		expect(loadedOf(tree)).toEqual(['r', 'r0', 'r1', 'r7']);
	});

	it('stops at its share of the byte budget, and drops what it no longer wants', async () => {
		// The root and one child fit; a second child does not, guessed or in,
		// while a node's names load or after.
		expect(NODE_BYTES).toBeGreaterThan(ID_BYTES);
		const cap = 2.5 * FULL + 64;
		const tree = walk(MW, 16 * cap);
		await settle(tree, NEAR_0);
		expect(nodesOf()).toEqual(['r', 'r0']);
		await settle(tree, NEAR_7);
		expect(loadedOf(tree)).toEqual(['r', 'r7']);
		fetched.length = 0;
		await settle(tree, NEAR_0);
		// r0 was dropped for r7, so it loads again.
		expect(nodesOf()).toEqual(['r0']);
	});

	it('loads the names of the nodes it holds at low priority, an ID asked for at high', async () => {
		const tree = walk();
		await settle(tree, NEAR_0);
		const ids = fetched.filter((f) => f.path.includes('/id/'));
		expect(ids.map((f) => f.priority)).toEqual(['low', 'low', 'low', 'low']);
		expect(
			tree
				.loaded()
				.nodes.find((n) => n.name === 'r1')
				?.ids?.name.get(2)
		).toBe(`N${rowId('r1', 2)}`);
		expect(await tree.id('r1', 2)).toBe(rowId('r1', 2));
	});

	it('walks gx/nebula in Mpc, its offsets from the point of a box nearest the barycentre', async () => {
		trees = { [GX]: gxEntry };
		// Child 0 holds the camera; child 7 is 1.73 Mpc off, within its range of 2.
		ranges = [0.1, 0, 0, 0, 0, 0, 0, 2];
		const tree = walk(GX);
		await settle(tree, [-6e5, -6e5, -6e5]);
		expect(nodesOf()).toEqual(['r', 'r0', 'r7']);
		const nodes = new Map(tree.loaded().nodes.map((n) => [n.name, n]));
		expect(nodes.get('r')?.origin).toEqual([0, 0, 0]);
		expect(nodes.get('r0')?.origin).toEqual([0, 0, 0]);
		expect(nodes.get('r7')?.origin.map((c) => Math.round(c))).toEqual([4e5, 4e5, 4e5]);
		expect(nodes.get('r7')?.pcPerUnit).toBe(1e6);
		expect(nodes.get('r7')?.tree).toBe(tree);
	});

	it('scales the ranges of a name tree, and reads its names from its node files', async () => {
		trees = {
			[LABEL]: {
				...entry,
				root: 'mw/label/node/r.bin.gz',
				node: 'mw/label/node/{name}.bin.gz',
				ids: undefined,
				range_limit_mag: 6.5
			}
		};
		// Child 1 is 600 pc away: its range of 700 reaches the camera at full scale only.
		const tree = walk(LABEL);
		const settleScaled = async (scale: number) => {
			for (let i = 0; i < 20; i++) {
				clock += 200;
				tree.update(NEAR_0, clock, scale);
				await new Promise((resolve) => setTimeout(resolve, 0));
			}
		};
		await settleScaled(0.8);
		expect(loadedOf(tree)).toEqual(['r', 'r0', 'r7']);
		await settleScaled(1);
		expect(loadedOf(tree)).toEqual(['r', 'r0', 'r1', 'r7']);
		expect(fetched.some((f) => f.path.includes('/id/'))).toBe(false);
		const r1 = tree.loaded().nodes.find((n) => n.name === 'r1');
		expect(r1?.ids?.name.get(2)).toBe(`N${rowId('r1', 2)}`);
		expect(await tree.id('r1', 2)).toBe(rowId('r1', 2));
	});

	it('drops a node whose file lands after its load was aborted', async () => {
		const tree = walk();
		const far: Vec3 = [5000, 5000, 5000];
		await settle(tree, far);
		let release = () => {};
		hold = new Promise((resolve) => (release = resolve));
		await settle(tree, NEAR_0);
		expect(tree.busy()).toBe(true);
		// Out of reach: both loads abort, yet their files still land.
		await settle(tree, far);
		release();
		await settle(tree, far);
		expect(tree.busy()).toBe(false);
		expect(loadedOf(tree)).toEqual(['r']);
		hold = null;
		fetched.length = 0;
		await settle(tree, NEAR_0);
		expect(nodesOf()).toEqual(['r0', 'r1', 'r7']);
	});

	it('loads nothing more and tells no one once disposed', async () => {
		const changed = vi.fn();
		const tree = new RowTree(MW, () => 1e9, changed);
		await settle(tree, [5000, 5000, 5000]);
		let release = () => {};
		hold = new Promise((resolve) => (release = resolve));
		await settle(tree, NEAR_0);
		tree.dispose();
		changed.mockClear();
		release();
		await settle(tree, NEAR_0);
		expect(changed).not.toHaveBeenCalled();
		expect(loadedOf(tree)).toEqual([]);
	});

	it('has no nebulae, quietly, on an export with no nebula tree or one it may not serve', async () => {
		const warn = vi.spyOn(console, 'warn');
		trees = {};
		const none = walk();
		await settle(none, NEAR_0);
		allow = false;
		trees = { [MW]: entry };
		const barred = walk();
		await settle(barred, NEAR_0);
		expect(fetched).toEqual([]);
		expect(loadedOf(none)).toEqual([]);
		expect(loadedOf(barred)).toEqual([]);
		expect(metadataCalls).toBe(2);
		expect(warn).not.toHaveBeenCalled();
		warn.mockRestore();
	});
});
