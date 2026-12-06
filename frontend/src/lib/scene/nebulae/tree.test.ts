/**
 * The walk of a nebula tree: which nodes it loads, nearest first, under its
 * byte cap; what it drops; the units and offsets of `gx/nebula`; loads that
 * land after their abort or the tree's end; and an export with no nebula tree.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Container } from '#lib/fetch/extrasolar/container.ts';
import type { ExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
import { encode } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import type { Vec3 } from '#lib/scene/starfield/tree.ts';
import type { NebulaTreeEntry } from './tree';

const TOKEN = '0123456789abcdef';
const HALF = 1000;
const ROWS = 10;
/** Child k's largest range, as the root lists it. */
let ranges: number[] = [];
let trees: Record<string, NebulaTreeEntry> = {};
let allow = true;
let metadataCalls = 0;
const fetched: { path: string; priority?: RequestPriority }[] = [];
/** While set, node files wait for it. */
let hold: Promise<void> | null = null;

/** A node of `ROWS` rows: the 80-byte info block, whose child ranges the
 *  walk reads, and the nine columns of a nebula tree. The walk places a
 *  child's box by its parent's. */
function nodeFile(name: string): Container {
	const info = new DataView(new ArrayBuffer(80));
	const root = name === 'r';
	if (root) ranges.forEach((r, k) => info.setFloat32(40 + 4 * k, r, true));
	info.setUint8(72, name.length - 1);
	info.setUint8(73, root ? 0xff : 0);
	const values = Array.from({ length: ROWS }, (_, i) => i);
	const columns = ['x', 'y', 'z', 'range', 'mag', 'class', 'size', 'minor', 'angle'];
	const payload = encode(
		3,
		TOKEN,
		ROWS,
		columns.map((column) => ({ name: column, type: 'float32', values })),
		new Uint8Array(info.buffer)
	);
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
		return path.includes('/id/') ? idFile(name) : nodeFile(name);
	}
}));

const { NebulaTree } = await import('./tree');

/** A node file and its ID file. The walk guesses as much for a node not in. */
const NODE_BYTES = nodeFile('r0').buffer.byteLength;
const ID_BYTES = idFile('r0').buffer.byteLength;
const FULL = NODE_BYTES + ID_BYTES;

const MW = 'mw/nebula';
const GX = 'gx/nebula';
const entry: NebulaTreeEntry = {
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
	classes: { 'H II region': 1 },
	nodes: 9,
	depth: 1,
	rows: 90,
	columns: [],
	id_columns: [],
	distribution: 'open'
};

/** `gx/nebula`: Mpc, offsets from the point of a box nearest the barycentre. */
const gxEntry: NebulaTreeEntry = {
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

async function settle(tree: InstanceType<typeof NebulaTree>, cam: Vec3): Promise<void> {
	for (let i = 0; i < 20; i++) {
		clock += 200;
		tree.update(cam, clock);
		await new Promise((resolve) => setTimeout(resolve, 0));
	}
}

const nodesOf = () =>
	fetched.filter((f) => f.path.includes('/node/')).map((f) => f.path.slice(15, -7));
const loadedOf = (tree: InstanceType<typeof NebulaTree>) => tree.loaded().nodes.map((n) => n.name);

/** In child 0's box; child 1 is 600 pc away, child 7 1039 pc. */
const NEAR_0: Vec3 = [-600, -600, -600];
const NEAR_7: Vec3 = [600, 600, 600];

const walk = (name = MW, budget = 1e9) =>
	new NebulaTree(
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
		const tree = new NebulaTree(MW, () => 1e9, changed);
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
