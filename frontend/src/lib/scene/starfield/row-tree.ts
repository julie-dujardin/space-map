/**
 * A tree of rows that draws no geometry of its own: a nebula render tree
 * (`mw/nebula`, `gx/nebula`) or a name tree (`mw/label`, `gx/label`), see
 * `docs/export-format/extrasolar.md`. It holds the nodes near the camera, with
 * the IDs and names of their rows: from the ID files, or from the node files
 * in a tree with no ID files. It walks its tree nearest box first: a node is
 * wanted while the camera is within the largest range of its rows, and the
 * walk stops at a share of the stars' byte budget. An export with no such tree
 * has none of its rows.
 */

import {
	ExtrasolarStaleError,
	extrasolarAllowed,
	extrasolarPath,
	fetchExtrasolarFile,
	fetchExtrasolarMetadata,
	type ExtrasolarTree
} from '#lib/fetch/extrasolar/files.ts';
import {
	nodeInfo,
	type Container,
	type NodeInfo,
	type StringColumn
} from '#lib/fetch/extrasolar/container.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { boxDistance, childCentre, knownOffsets, nodeOrigin, treeScale, type Vec3 } from './tree';

/** The tree's share of the stars' byte budget. */
const BYTES_SHARE = 1 / 16;
/** Bytes a node is taken to hold before it is in, per row. */
const ROW_BYTES_GUESS = 64;
const FETCHES = 2;
/** The walk runs at most this often (ms), and after each load. */
const WALK_MS = 200;
const METADATA = 'metadata';

/** A tree entry. A nebula tree has no limit magnitude: its ranges are
 *  distances. A name tree has no ID files, and gives the `ranks` of its names. */
export type RowTreeEntry = Omit<ExtrasolarTree, 'range_limit_mag' | 'ids' | 'classes'> & {
	ids?: string;
	range_limit_mag?: number;
	ranks?: Record<string, number>;
};

export interface RowIds {
	id: Float64Array;
	name: StringColumn;
}

/** A loaded node as its reader sees it. */
export interface RowNode {
	tree: RowTree;
	name: string;
	info: NodeInfo;
	container: Container;
	/** Where its rows' offsets start: tree axes, pc from the barycentre. */
	origin: Vec3;
	/** Parsecs per unit of its rows' offsets, sizes and ranges. */
	pcPerUnit: number;
	/** Null until its ID file is in. A name tree has them in its node file. */
	ids: RowIds | null;
}

interface TreeNode {
	name: string;
	centre: Vec3;
	half: number;
	/** The largest range of the rows of its subtree; Infinity for the root. */
	range: number;
	parent: TreeNode | null;
	children: TreeNode[];
	loading: AbortController | null;
	data: RowNode | null;
	bytes: number;
	wanted: boolean;
	lastWantedMs: number;
}

export class RowTree {
	private tree: RowTreeEntry | null = null;
	private pcPerUnit = 1;
	private root: TreeNode | null = null;
	private readonly nodes = new Map<string, TreeNode>();
	private readonly idLoads = new Map<string, Promise<RowIds>>();
	private readonly retries = new RetryBackoff<string>(() => this.changed());
	/** The metadata is in or on its way. */
	private started = false;
	private stale = false;
	private disposed = false;
	private loading = 0;
	private cachedBytes = 0;
	private wanted: RowNode[] = [];
	private epoch = 0;
	private dirty = true;
	private lastWalkMs = -Infinity;

	constructor(
		/** The tree's name in the export. */
		readonly name: string,
		/** Bytes of the stars' cache; the tree keeps a share of it. */
		private readonly budgetBytes: () => number,
		private readonly onChange: () => void
	) {}

	// A retry's timer outlives a disposed tree.
	private changed = (): void => {
		if (this.disposed) return;
		this.dirty = true;
		this.onChange();
	};

	/** The tree's entry in `metadata.json`; null until it is in, or where the
	 *  export has none. */
	get entry(): RowTreeEntry | null {
		return this.tree;
	}

	/** Walk from `camPc` (tree axes, pc from the barycentre) and load what it
	 *  wants. `rangeScale` scales the ranges of a tree of visibility ranges to
	 *  the drawn limit. */
	update(camPc: Vec3, nowMs: number, rangeScale = 1): void {
		if (this.disposed) return;
		if (!this.tree) {
			this.start();
			return;
		}
		const root = this.root;
		if (!root || (!this.dirty && nowMs - this.lastWalkMs < WALK_MS)) return;
		this.dirty = false;
		this.lastWalkMs = nowMs;
		const cam = camPc.map((c) => c / this.pcPerUnit) as Vec3;
		const cap = this.budgetBytes() * BYTES_SHARE;
		const guess = this.tree.node_rows * ROW_BYTES_GUESS;
		const reached: [TreeNode, number][] = [];
		const queue = [root];
		for (let node = queue.pop(); node; node = queue.pop()) {
			const distance = node === root ? 0 : boxDistance(cam, node.centre, node.half);
			if (distance > node.range * rangeScale) continue;
			reached.push([node, distance]);
			queue.push(...node.children);
		}
		// A child's box is inside its parent's, so it never comes before it.
		reached.sort((a, b) => a[1] - b[1] || a[0].name.length - b[0].name.length);
		for (const node of this.nodes.values()) node.wanted = false;
		let bytes = 0;
		const drawn: RowNode[] = [];
		for (const [node] of reached) {
			if (node.parent && !node.parent.wanted) continue;
			bytes += node.data ? node.bytes : guess;
			if (bytes > cap && node !== root) break;
			node.wanted = true;
			node.lastWantedMs = nowMs;
			if (node.data) {
				drawn.push(node.data);
				if (!node.data.ids && !this.idLoads.has(node.name) && this.loadable(`${node.name}/ids`)) {
					// Labels need the names.
					void this.idsOf(node.name, 'low').catch(() => {});
				}
			} else if (!node.loading && this.loadable(node.name) && this.loading < FETCHES)
				this.load(node);
		}
		for (const node of this.nodes.values()) if (!node.wanted) node.loading?.abort();
		this.evict(cap);
		if (drawn.length !== this.wanted.length || drawn.some((node, i) => node !== this.wanted[i])) {
			this.wanted = drawn;
			this.epoch++;
		}
	}

	/** The wanted nodes that are in; `epoch` changes with them and with their IDs. */
	loaded(): { epoch: number; nodes: readonly RowNode[] } {
		return { epoch: this.epoch, nodes: this.wanted };
	}

	/** True while a node or an ID file loads. */
	busy(): boolean {
		return this.loading > 0 || this.idLoads.size > 0;
	}

	/** The ID of a row. Its node's ID file loads first when it is not in. */
	async id(name: string, row: number): Promise<number> {
		const ids = this.nodes.get(name)?.data?.ids ?? (await this.idsOf(name, 'high'));
		const id = ids.id[row];
		if (!id) throw new Error(`[${this.name}] row ${row} of node ${name} has no ID`);
		return id;
	}

	dispose(): void {
		this.disposed = true;
		for (const node of this.nodes.values()) node.loading?.abort();
		this.nodes.clear();
		this.wanted = [];
	}

	private loadable(key: string): boolean {
		return !this.stale && !this.retries.waiting(key);
	}

	private start(): void {
		if (this.started || this.retries.waiting(METADATA)) return;
		this.started = true;
		fetchExtrasolarMetadata()
			.then((meta) => {
				if (this.disposed) return;
				this.retries.clear(METADATA);
				const tree: RowTreeEntry | undefined = meta?.trees[this.name];
				// An export with no such tree, or one this host may not serve, has none of its rows.
				if (!tree || !extrasolarAllowed(tree)) return;
				const pcPerUnit = treeScale(tree.units);
				if (!pcPerUnit || !knownOffsets(tree.offsets)) {
					console.warn(`[${this.name}] has an unknown unit or offsets rule`);
					return;
				}
				this.tree = tree;
				this.pcPerUnit = pcPerUnit;
				this.root = this.record('r', tree.centre, tree.half_size, Infinity, null);
				this.changed();
			})
			.catch((err: unknown) => {
				if (this.disposed) return;
				console.warn(`[${this.name}] metadata.json did not load:`, err);
				this.started = false;
				this.retries.fail(METADATA);
			});
	}

	private record(
		name: string,
		centre: Vec3,
		half: number,
		range: number,
		parent: TreeNode | null
	): TreeNode {
		const node: TreeNode = {
			name,
			centre,
			half,
			range,
			parent,
			children: [],
			loading: null,
			data: null,
			bytes: 0,
			wanted: false,
			lastWantedMs: -Infinity
		};
		this.nodes.set(name, node);
		return node;
	}

	private load(node: TreeNode): void {
		const tree = this.tree;
		if (!tree) return;
		const abort = new AbortController();
		node.loading = abort;
		this.loading++;
		fetchExtrasolarFile(extrasolarPath(tree.node, { name: node.name }), tree.token, {
			signal: abort.signal,
			priority: 'low'
		})
			.then((container) => {
				// The body can land after its abort, and an evicted parent leaves the node unreachable.
				if (this.disposed || abort.signal.aborted || this.nodes.get(node.name) !== node) return;
				this.retries.clear(node.name);
				const info = nodeInfo(container);
				node.data = {
					tree: this,
					name: node.name,
					info,
					container,
					origin: this.origin(node),
					pcPerUnit: this.pcPerUnit,
					ids: tree.ids ? null : { id: container.ids('id'), name: container.strings('name') }
				};
				node.bytes = container.buffer.byteLength;
				this.cachedBytes += node.bytes;
				for (let k = 0; k < 8; k++) {
					if (!(info.childMask & (1 << k))) continue;
					node.children.push(
						this.record(
							node.name + k,
							childCentre(node.centre, node.half, k),
							node.half / 2,
							info.childRange[k],
							node
						)
					);
				}
			})
			.catch((err: unknown) => this.failed(node.name, err, abort.signal.aborted))
			.finally(() => {
				this.loading--;
				node.loading = null;
				this.changed();
			});
	}

	/** Where the offsets of a node's rows start, in pc. */
	private origin({ centre, half }: TreeNode): Vec3 {
		return nodeOrigin(centre, half, this.tree?.offsets).map((c) => c * this.pcPerUnit) as Vec3;
	}

	private idsOf(name: string, priority: RequestPriority): Promise<RowIds> {
		let load = this.idLoads.get(name);
		if (!load) {
			load = this.loadIds(name, priority).finally(() => this.idLoads.delete(name));
			this.idLoads.set(name, load);
		}
		return load;
	}

	private async loadIds(name: string, priority: RequestPriority): Promise<RowIds> {
		const tree = this.tree;
		if (!tree?.ids) throw new Error(`[${this.name}] no ID files to read IDs from`);
		const key = `${name}/ids`;
		try {
			const container = await fetchExtrasolarFile(extrasolarPath(tree.ids, { name }), tree.token, {
				priority
			});
			this.retries.clear(key);
			const ids = { id: container.ids('id'), name: container.strings('name') };
			const node = this.nodes.get(name);
			if (node?.data && !node.data.ids) {
				if (container.rows !== node.data.container.rows) {
					throw new Error(`[${this.name}] ID file of node ${name} has ${container.rows} rows`);
				}
				node.data.ids = ids;
				node.bytes += container.buffer.byteLength;
				this.cachedBytes += container.buffer.byteLength;
				this.epoch++;
				this.changed();
			}
			return ids;
		} catch (err) {
			this.failed(key, err, false);
			throw err;
		}
	}

	private failed(key: string, err: unknown, aborted: boolean): void {
		if (this.disposed || aborted) return;
		if (err instanceof ExtrasolarStaleError) {
			// Files of a newer export than the tab's metadata: load no more.
			this.stale = true;
			return;
		}
		this.retries.fail(key);
		console.warn(`[${this.name}] ${key} did not load:`, err);
	}

	/** Drop the nodes wanted least recently, leaves first, down to `cap`. */
	private evict(cap: number): void {
		if (this.cachedBytes <= cap) return;
		const candidates = [...this.nodes.values()]
			.filter((node) => node.data && !node.wanted && node.children.every((c) => !c.data))
			.sort((a, b) => a.lastWantedMs - b.lastWantedMs);
		for (const node of candidates) {
			if (this.cachedBytes <= cap) break;
			this.cachedBytes -= node.bytes;
			node.data = null;
			node.bytes = 0;
			for (const child of node.children) this.nodes.delete(child.name);
			node.children = [];
		}
	}
}
