/**
 * The starfield's walk of the render tree: which nodes it fetches, the
 * limit a point budget leaves, and the gates that keep it from fetching.
 * Then what a pick pass draws, and how a picked row becomes an ID.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	BufferGeometry,
	InstancedBufferGeometry,
	Mesh,
	PerspectiveCamera,
	Points,
	Scene,
	Vector3,
	type ShaderMaterial,
	type SphereGeometry
} from 'three';
import { kmToScene } from '#lib/math/units.ts';
import {
	galaxyLimitMag,
	glowLimitMag,
	milkyWayPointShare,
	milkyWayPx,
	targetLimitMag
} from './band';
import { spriteShare } from './galaxy-shape';
import { photosphereColour } from './colour';
import { FOCUS_FLOOR_MAG, NO_FLOOR, makeStarMaterial, starUniforms } from './material';
import { Container } from '#lib/fetch/extrasolar/container.ts';
import type { ExtrasolarMetadata, ExtrasolarTree } from '#lib/fetch/extrasolar/files.ts';
import { LayerSet } from '#lib/scene/layers.ts';
import { PickRegistry } from '#lib/scene/interaction/pick-registry.ts';
import { encode } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import { dustBounds } from '#lib/scene/dust/extinction.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import type { GlowFrame, GlowSky } from '#lib/scene/glow/glow-sky.ts';
import { PC_SCENE, icrsToTree, treeToScene, type Vec3 } from './tree';

const TOKEN = '0123456789abcdef';

interface FakeNode {
	centre: Vec3;
	half: number;
	/** Largest range of its rows, which its parent lists for it. */
	range: number;
	childRange: number[];
	rows: number;
	/** Magnitudes of the first rows; the others are 10. */
	mags?: number[];
	/** Classes of the first rows; the others are 1, a star. */
	classes?: number[];
	/** Sizes of the first rows; the others are NaN. */
	sizes?: number[];
	/** Offsets of the first rows; the others are at the offsets' origin. */
	offsets?: Vec3[];
	/** A galaxy tree node's shape range: its info block is then 120 bytes. */
	shapeRange?: number;
	/** Half-light radii (kpc) of the first rows of its shape file; the others
	 *  have none. */
	shapeRadii?: number[];
}

/** A render node payload: the container header, the info block (80 bytes,
 *  120 with a shape range) and the eight columns of a render tree. */
function encodeNode(node: FakeNode, depth: number): ArrayBuffer {
	const columns = ['x', 'y', 'z', 'range', 'mag', 'colour', 'class', 'size'];
	const n = node.rows;
	const info = node.shapeRange === undefined ? 80 : 120;
	const pad = (v: number) => v + ((8 - (v % 8)) % 8);
	let dir = 0;
	for (const name of columns) dir += 4 + name.length + 8;
	let at = pad(32 + info + dir);
	const places = columns.map((name) => {
		const length = name === 'class' ? n : 4 * n;
		const place = { offset: at, length };
		at = pad(at + length);
		return place;
	});
	const buffer = new ArrayBuffer(at);
	const view = new DataView(buffer);
	const bytes = new Uint8Array(buffer);
	bytes.set(new TextEncoder().encode('SMXS'), 0);
	view.setUint16(4, 1, true);
	view.setUint8(6, 3);
	bytes.set(new TextEncoder().encode(TOKEN), 8);
	view.setUint32(24, n, true);
	view.setUint16(28, columns.length, true);
	view.setUint16(30, info, true);
	if (node.shapeRange !== undefined) view.setFloat32(112, node.shapeRange, true);
	node.centre.forEach((c, i) => view.setFloat64(32 + 8 * i, c, true));
	view.setFloat64(56, node.half, true);
	view.setFloat32(64, node.range, true);
	view.setFloat32(68, node.range, true);
	node.childRange.forEach((r, k) => view.setFloat32(72 + 4 * k, r, true));
	view.setUint8(104, depth);
	view.setUint8(
		105,
		node.childRange.reduce((mask, r, k) => (r > 0 ? mask | (1 << k) : mask), 0)
	);
	let d = 32 + info;
	columns.forEach((name, c) => {
		view.setUint8(d, name === 'class' ? 5 : 8);
		view.setUint8(d + 2, 1);
		view.setUint8(d + 3, name.length);
		bytes.set(new TextEncoder().encode(name), d + 4);
		d += 4 + name.length;
		view.setUint32(d, places[c].offset, true);
		view.setUint32(d + 4, places[c].length, true);
		d += 8;
	});
	const mags = new Float32Array(buffer, places[4].offset, n).fill(10);
	node.mags?.forEach((m, i) => (mags[i] = m));
	const classes = new Uint8Array(buffer, places[6].offset, n).fill(1);
	node.classes?.forEach((c, i) => (classes[i] = c));
	const sizes = new Float32Array(buffer, places[7].offset, n).fill(NaN);
	node.sizes?.forEach((size, i) => (sizes[i] = size));
	node.offsets?.forEach((at, i) => {
		for (let axis = 0; axis < 3; axis++) {
			new Float32Array(buffer, places[axis].offset, n)[i] = at[axis];
		}
	});
	return buffer;
}

const HALF = 1000;
/** The tree's centre. The barycentre is in child 0's box, 900 pc from the
 *  centre on each axis, so a camera near the Sun sees that geometry. */
const C = 900;
const nodes = new Map<string, FakeNode>();
const fetched: string[] = [];
/** ID of row i of node `name`: one per row, never 0. */
const rowId = (name: string, row: number) => 1e9 * name.length + 1000 * row + 7;
let allow = true;
let metadataCalls = 0;
/** Metadata fetches that throw before one succeeds. */
let metadataFailures = 0;
let treeListed = true;
let skipStars = false;
let base = '/x';
/** Node and ID files wait for this. */
let nodeGate: Promise<void> = Promise.resolve();

const tree: ExtrasolarTree = {
	token: TOKEN,
	root: 'mw/node/r.bin.gz',
	node: 'mw/node/{name}.bin.gz',
	ids: 'mw/id/{name}.bin.gz',
	centre: [C, C, C],
	half_size: HALF,
	node_rows: 100,
	range_limit_mag: 6.5,
	units: 'pc',
	frame: 'ICRS',
	classes: { star: 1, star_cluster: 3 },
	nodes: 9,
	depth: 1,
	rows: 900,
	columns: [],
	id_columns: [],
	distribution: 'non-commercial'
};

/** The galaxy tree: megaparsecs, offsets from the point nearest the barycentre. */
const GX_HALF = 64;
const GX_C = 32;
const gxNodes = new Map<string, FakeNode>();
let galaxiesListed = false;
/** The galaxy tree lists its shape files. */
let shapesListed = false;
/** The Milky Way's ID and its Redshift row's values, for its record. */
let homeGalaxy: number | undefined;
let homeValues: Record<string, number> = {};
/** The Milky Way's record lookup waits for this. */
let lookupGate: Promise<void> = Promise.resolve();
/** The galaxy tree's files wait for this too. */
let galaxyGate: Promise<void> = Promise.resolve();
const galaxyTree: ExtrasolarTree = {
	...tree,
	root: 'gx/node/r.bin.gz',
	node: 'gx/node/{name}.bin.gz',
	ids: 'gx/id/{name}.bin.gz',
	centre: [GX_C, GX_C, GX_C],
	half_size: GX_HALF,
	offsets: 'nearest-to-origin',
	range_limit_mag: 6.5,
	units: 'Mpc',
	classes: { galaxy: 2, star_cluster: 3 }
};

vi.mock('#lib/fetch/extrasolar/lookup.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/lookup.ts')>()),
	extrasolarLookup: {
		live: async (id: number) => {
			await lookupGate;
			return {
				kind: 'live',
				record: {
					id,
					home: 'redshift',
					rows: new Map([['redshift', { number: (name: string) => homeValues[name] ?? null }]])
				}
			};
		}
	}
}));

/** The boot's eager minor bodies: in, unless a test holds them. */
let minorsGate: Promise<void> = Promise.resolve();
vi.mock('#lib/scene/setup/load-gates.ts', () => ({
	get eagerMinorsDone() {
		return minorsGate;
	}
}));
vi.mock('#lib/fetch/data-base.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/data-base.ts')>()),
	tilesBase: () => base
}));
vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => {
	const actual = await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>();
	return {
		...actual,
		extrasolarAllowed: () => allow,
		fetchExtrasolarMetadata: async (): Promise<ExtrasolarMetadata> => {
			metadataCalls++;
			if (metadataFailures > 0) {
				metadataFailures--;
				throw new Error('extrasolar metadata.json returned 503');
			}
			return {
				format: 1,
				exported: '',
				registry: { ingest: 1, host: 'test' },
				tables: {},
				trees: {
					...(treeListed && { mw: tree }),
					...(galaxiesListed && {
						gx: shapesListed
							? { ...galaxyTree, shape: 'gx/shape/{name}.bin.gz', shape_pixel: Math.PI / 3 / 1080 }
							: galaxyTree
					})
				},
				credits: [
					{
						name: 'Gaia',
						kind: 'catalogue',
						organisation: 'ESA',
						source: 'https://x',
						license: 'CC'
					}
				],
				...(homeGalaxy !== undefined && { home_galaxy: homeGalaxy })
			};
		},
		fetchExtrasolarFile: async (path: string) => {
			await nodeGate;
			if (path.startsWith('gx/')) await galaxyGate;
			// The Milky Way tree's files go by bare name, the galaxy tree's by `gx:`.
			const [, treeName, kind, file] = path.match(/^(mw|gx)\/(node|id|shape)\/(\w+)\.bin\.gz$/)!;
			const prefix = treeName === 'gx' ? 'gx:' : '';
			const node = (treeName === 'gx' ? gxNodes : nodes).get(file);
			if (kind === 'shape') {
				fetched.push(`shape:${prefix}${file}`);
				if (!node?.shapeRadii) throw new Error(`no shape file ${file}`);
				const radius = Array.from({ length: node.rows }, (_, i) => node.shapeRadii![i] ?? NaN);
				const zeros = new Array<number>(node.rows).fill(0);
				const payload = encode(7, TOKEN, node.rows, [
					{ name: 'radius', type: 'float16', values: radius },
					{ name: 'normal_u', type: 'int16', values: zeros },
					{ name: 'normal_v', type: 'int16', values: zeros },
					{ name: 'thickness', type: 'uint8', values: zeros },
					{ name: 'bulge', type: 'uint8', values: zeros },
					{ name: 'bulge_index', type: 'uint8', values: zeros },
					{ name: 'bulge_ratio', type: 'uint8', values: zeros },
					{ name: 'type', type: 'uint8', values: zeros },
					{ name: 'flags', type: 'uint8', values: zeros }
				]);
				return new Container(payload.buffer as ArrayBuffer);
			}
			if (kind === 'id') {
				fetched.push(`id:${prefix}${file}`);
				if (!node) throw new Error(`no ID file ${file}`);
				const values = Array.from({ length: node.rows }, (_, i) => rowId(file, i));
				const payload = encode(4, TOKEN, node.rows, [{ name: 'id', type: 'id', values }]);
				return new Container(payload.buffer as ArrayBuffer);
			}
			fetched.push(prefix + file);
			if (!node) throw new Error(`no node ${file}`);
			return new Container(encodeNode(node, file.length - 1));
		}
	};
});

const { StarfieldSystem } = await import('./starfield');

function fakeCtx(systemShare = 1): ContextManager {
	const layers = new LayerSet(skipStars ? { starfield: false } : {});
	return {
		layers,
		onDataStale: null,
		credits: { setStars: vi.fn(), setGalaxies: vi.fn(), setGalaxyModel: vi.fn() },
		visibility: { systemShare }
	} as unknown as ContextManager;
}

/** Root with eight children; child k's range from `ranges`. */
function buildTree(ranges: number[], rows = 100): void {
	nodes.clear();
	nodes.set('r', { centre: [C, C, C], half: HALF, range: 1e4, childRange: ranges, rows });
	for (let k = 0; k < 8; k++) {
		const q = HALF / 2;
		const centre: Vec3 = [C + (k & 1 ? q : -q), C + (k & 2 ? q : -q), C + (k & 4 ? q : -q)];
		nodes.set(`r${k}`, {
			centre,
			half: q,
			range: ranges[k],
			childRange: new Array(8).fill(0),
			rows
		});
	}
}

let clock = 1000;

/** A glow that only gives the dots its gain by place: null for none. */
function fakeGlow(gain: number | null): GlowSky {
	return {
		dotsGain: () => gain,
		update: () => {},
		busy: () => false,
		modelInView: false,
		dispose: () => {}
	} as unknown as GlowSky;
}

async function settle(
	system: InstanceType<typeof StarfieldSystem>,
	camera: PerspectiveCamera,
	focus: Vec3
): Promise<void> {
	for (let i = 0; i < 20; i++) {
		clock += 200;
		system.update(camera, focus, 1, 1, clock);
		await new Promise((resolve) => setTimeout(resolve, 0));
	}
}

/** The camera in child 0's box, 0.1 pc from the barycentre (past the band,
 *  under the 1 pc of the base limit), zoomed in. */
function setup(): { camera: PerspectiveCamera; focus: Vec3 } {
	const at = treeToScene(0.1, 0, 0, { x: 0, y: 0, z: 0 });
	const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
	camera.position.set(0, 0, 1e-3);
	camera.updateMatrixWorld();
	return { camera, focus: [at.x, at.y, at.z] };
}

beforeEach(() => {
	fetched.length = 0;
	galaxiesListed = false;
	shapesListed = false;
	homeGalaxy = undefined;
	homeValues = {};
	lookupGate = Promise.resolve();
	galaxyGate = Promise.resolve();
	gxNodes.clear();
	metadataCalls = 0;
	metadataFailures = 0;
	treeListed = true;
	allow = true;
	skipStars = false;
	base = '/x';
	nodeGate = Promise.resolve();
	minorsGate = Promise.resolve();
});

afterEach(() => {
	vi.useRealTimers();
	vi.restoreAllMocks();
});

describe('the starfield walk', () => {
	it('loads the boxes whose brightest possible star is over the limit', async () => {
		// Child 7 is 1559 pc away: range 1000 pc shows at 7.46, under the 7.5 limit.
		// Child 1 is 900 pc away: range 500 pc shows at 7.78, over it.
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0', 'r7']));
		expect(system.stats().drawnNodes).toBe(3);
		expect(system.availability()).toBe('yes');
		expect(system.stats().limit).toBeCloseTo(7.5, 2);
	});

	it('lowers the limit to the first box the point budget leaves out', async () => {
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		// Root and child 0 hold the camera and load whatever the budget.
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 150, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0']));
		expect(system.stats().limit).toBeCloseTo(6.5 + 5 * Math.log10((900 * Math.sqrt(3)) / 1000), 2);
	});

	it('fetches no box whose dots the glow’s exposure hides far from the Sun', async () => {
		// From 40 kpc child 1 shows at 17.02, child 2 at 12.08, the others at 28
		// and more. At a gain of 100 the dots draw to 12.5.
		buildTree([10, 300, 3000, 10, 10, 10, 10, 10]);
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry(),
			null,
			fakeGlow(100)
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r2']));
		const stats = system.stats();
		expect(stats.targetLimit).toBeCloseTo(targetLimitMag(40_000), 9);
		expect(stats.glowExposure).toBe(1);
		expect(stats.dotLimit).toBeCloseTo(glowLimitMag(100), 9);
	});

	it('keeps the drawn limit’s exposure with no glow, which then holds no light', async () => {
		buildTree([10, 300, 3000, 10, 10, 10, 10, 10]);
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry(),
			null,
			fakeGlow(null)
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(fetched).toHaveLength(9);
		const stats = system.stats();
		expect(stats.glowExposure).toBe(0);
		expect(stats.dotLimit).toBe(stats.limit);
	});

	it('draws each star to the dots’ limit', () => {
		const shader = makeStarMaterial(starUniforms()).vertexShader;
		expect(shader).toContain('max(uLimit - m, uFloor)');
		expect(shader).not.toContain('uOutShare');
	});

	it('fetches nothing for a layer switched off at open time', async () => {
		skipStars = true;
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(fetched).toEqual([]);
		expect(system.availability()).toBe('no');
	});

	it('keeps the camera in the solar system without an extrasolar base', () => {
		base = '';
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		expect(system.availability()).toBe('no');
	});

	it('fetches nothing when a layer switched off at open time is switched on', async () => {
		skipStars = true;
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const ctx = fakeCtx();
		const system = new StarfieldSystem(
			ctx,
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		ctx.layers.setVisible('starfield', true);
		await settle(system, camera, focus);
		expect(fetched).toEqual([]);
		expect(system.group.visible).toBe(false);
	});

	it('sends no request on a runtime switch, which only decides what draws', async () => {
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		const ctx = fakeCtx();
		ctx.layers.setVisible('starfield', false);
		const system = new StarfieldSystem(
			ctx,
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		// Hidden, the nodes still follow the camera.
		await settle(system, camera, focus);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0', 'r7']));
		expect(system.group.visible).toBe(false);
		const requests = fetched.length;
		ctx.layers.setVisible('starfield', true);
		await settle(system, camera, focus);
		expect(system.group.visible).toBe(true);
		expect(system.stats().drawnNodes).toBe(3);
		ctx.layers.setVisible('starfield', false);
		await settle(system, camera, focus);
		expect(system.group.visible).toBe(false);
		expect(system.share()).toBe(0);
		// The skybox is the sky seen from the Sun, so it does not come back.
		expect(system.skyboxShare()).toBe(0);
		expect(fetched.length).toBe(requests);
	});

	it('fetches nothing, not even the metadata, inside the solar system', async () => {
		buildTree(new Array(8).fill(10));
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		// 1 AU from the barycentre, with the focus there.
		camera.position.set(10, 0, 0);
		camera.updateMatrixWorld();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, [0, 0, 0]);
		expect(metadataCalls).toBe(0);
		expect(fetched).toEqual([]);
		expect(system.share()).toBe(0);
		expect(system.skyboxShare()).toBe(1);
		// Nothing to draw: the scene may rest.
		expect(system.busy()).toBe(false);
	});

	it('loads the naked-eye boxes inside the solar system when asked to', async () => {
		// Child 7 shows at 7.46 from the Sun, child 6 (range 2000 pc) at 5.44.
		buildTree([10, 10, 10, 10, 10, 10, 2000, 1000]);
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(10, 0, 0);
		camera.updateMatrixWorld();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8, preload: true },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, [0, 0, 0]);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0', 'r6']));
		expect(system.availability()).toBe('yes');
		// The skybox is still the sky, and the scene may rest.
		expect(system.share()).toBe(0);
		expect(system.skyboxShare()).toBe(1);
		expect(system.busy()).toBe(false);

		// Past the band the rest of the walk loads, and the preload is in already.
		const out = setup();
		await settle(system, out.camera, out.focus);
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0', 'r6', 'r7']));
		expect(system.share()).toBeGreaterThan(0.99);

		// Back inside, the preload stays ready to draw.
		await settle(system, camera, [0, 0, 0]);
		expect(system.share()).toBe(0);
		expect(system.stats().drawnNodes).toBe(3);
		system.dispose();
	});

	it('waits for the minor bodies before a preload, however long', async () => {
		vi.useFakeTimers();
		buildTree(new Array(8).fill(10));
		minorsGate = new Promise(() => {});
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(10, 0, 0);
		camera.updateMatrixWorld();
		const open = (systemShare: number) =>
			new StarfieldSystem(
				fakeCtx(systemShare),
				new Scene(),
				{ points: 1e6, bytes: 1e9, fetches: 8, preload: true },
				() => {},
				new PickRegistry()
			);
		const system = open(1);
		system.update(camera, [0, 0, 0], 1, 1, 1000);
		await vi.advanceTimersByTimeAsync(60_000);
		system.update(camera, [0, 0, 0], 1, 1, 61_000);
		expect(metadataCalls).toBe(0);

		// A short trip out and back does not end the wait.
		const out = setup();
		system.update(out.camera, out.focus, 1, 1, 61_200);
		system.update(camera, [0, 0, 0], 1, 1, 61_400);
		await vi.advanceTimersByTimeAsync(60_000);
		expect(metadataCalls).toBe(0);

		// Out of the solar system the stars are the view: the wait ends.
		system.update(out.camera, out.focus, 1, 1, 122_000);
		await vi.advanceTimersByTimeAsync(10_000);
		expect(metadataCalls).toBe(1);
		system.dispose();

		// A view not open yet shows no solar system either, and still waits.
		const closed = open(0);
		closed.update(camera, [0, 0, 0], 1, 1, 1000);
		await vi.advanceTimersByTimeAsync(60_000);
		expect(metadataCalls).toBe(1);
		closed.dispose();
	});

	it('takes the sky before its nodes are in, and draws each as it comes', async () => {
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		let release = () => {};
		nodeGate = new Promise((resolve) => (release = resolve));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(system.stats().cachedNodes).toBe(0);
		expect(system.share()).toBeGreaterThan(0.99);
		release();
		await settle(system, camera, focus);
		expect(system.stats().drawnNodes).toBe(3);
		system.dispose();
	});

	it('lets the dust and the glow load past the Kuiper belt, with a preload', async () => {
		buildTree(new Array(8).fill(10));
		const at = (au: number) => {
			const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
			camera.position.set(10 * au, 0, 0);
			camera.updateMatrixWorld();
			return camera;
		};
		const loads = async (preload: boolean, au: number) => {
			const glow = fakeGlow(1);
			const update = vi.spyOn(glow, 'update');
			const system = new StarfieldSystem(
				fakeCtx(),
				new Scene(),
				{ points: 1e6, bytes: 1e9, fetches: 8, preload },
				() => {},
				new PickRegistry(),
				null,
				glow
			);
			await settle(system, at(au), [0, 0, 0]);
			system.dispose();
			return update.mock.lastCall?.[0].active;
		};
		expect(await loads(true, 40)).toBe(false);
		expect(await loads(true, 60)).toBe(true);
		// With no preload the tree is not in before the band, and the glow hears nothing.
		expect(await loads(false, 60)).toBeUndefined();
	});

	it('raises the limit no higher than the boxes that are in', async () => {
		// 100 pc from the Sun, where the zoom's target is 17.5. No child holds
		// the camera, and the nearest ones, 800 pc away, show at 11.02.
		buildTree([0, 100, 100, 100, 100, 100, 100, 100]);
		let releaseRoot = () => {};
		let releaseChildren = () => {};
		nodeGate = new Promise((resolve) => (releaseRoot = resolve));
		const at = treeToScene(100, 0, 0, { x: 0, y: 0, z: 0 });
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const focus: Vec3 = [at.x, at.y, at.z];
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(system.stats().targetLimit).toBeCloseTo(17.5, 2);
		// The root is on its way: a limit at the target would draw its stars far too bright.
		expect(system.stats().limit).toBeLessThanOrEqual(7.5);

		nodeGate = new Promise((resolve) => (releaseChildren = resolve));
		releaseRoot();
		await settle(system, camera, focus);
		await settle(system, camera, focus);
		expect(system.stats().cachedNodes).toBe(1);
		expect(system.stats().limit).toBeCloseTo(6.5 + 5 * Math.log10(8), 1);

		releaseChildren();
		await settle(system, camera, focus);
		await settle(system, camera, focus);
		expect(system.stats().limit).toBeCloseTo(17.5, 1);
		system.dispose();
	});

	it('takes the sky past the band, and stops loading back inside it', async () => {
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(system.share()).toBeGreaterThan(0.99);
		expect(system.skyboxShare()).toBe(0);
		expect(system.stats().active).toBe(true);
		const requests = fetched.length;
		// Back to 1 AU from the barycentre.
		camera.position.set(10, 0, 0);
		await settle(system, camera, [0, 0, 0]);
		expect(system.stats().active).toBe(false);
		expect(system.share()).toBe(0);
		expect(system.skyboxShare()).toBe(1);
		expect(system.stats().drawnNodes).toBe(0);
		// What came in stays cached for the way out again.
		expect(system.stats().cachedNodes).toBe(3);
		expect(fetched.length).toBe(requests);
	});

	it('draws no star where it may not draw', async () => {
		allow = false;
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(system.share()).toBe(0);
		expect(system.skyboxShare()).toBe(0);
	});

	it('leaves no skybox while the stars load out of the solar system', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		system.update(camera, focus, 1, 1, (clock += 200));
		expect(system.stats().cachedNodes).toBe(0);
		expect(system.share()).toBe(0);
		expect(system.skyboxShare()).toBe(0);
		await settle(system, camera, focus);
		expect(system.share()).toBeGreaterThan(0.99);
	});

	it('fetches no node when the host may not serve the tree', async () => {
		allow = false;
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		expect(system.availability()).toBe('unknown');
		await settle(system, camera, focus);
		expect(fetched).toEqual([]);
		expect(system.treeEntry()).toBeNull();
		expect(system.availability()).toBe('no');
	});

	it('draws no star when the metadata lists no tree', async () => {
		treeListed = false;
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		expect(fetched).toEqual([]);
		expect(system.availability()).toBe('no');
	});

	it('tries the metadata again after a failed fetch', async () => {
		vi.useFakeTimers();
		metadataFailures = 1;
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		const step = async (ms: number) => {
			for (let t = 0; t < ms; t += 200) {
				clock += 200;
				system.update(camera, focus, 1, 1, clock);
				await vi.advanceTimersByTimeAsync(200);
			}
		};
		await step(1000);
		// A failed fetch leaves the answer unknown.
		expect(metadataCalls).toBe(1);
		expect(system.availability()).toBe('unknown');
		await step(3000);
		expect(metadataCalls).toBe(2);
		expect(system.availability()).toBe('yes');
		expect(new Set(fetched)).toEqual(new Set(['r', 'r0', 'r7']));
	});

	it('gives a drawn row its scene position', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		const want = treeToScene(C - 500, C - 500, C - 500, { x: 0, y: 0, z: 0 });
		const got = system.rowPosition('r0', 0);
		expect(got?.[0]).toBeCloseTo(want.x, 0);
		expect(got?.[2]).toBeCloseTo(want.z, 0);
		expect(system.drawnNodes().map((n) => n.name)).toContain('r0');
	});

	it('draws the focused star on its own and hides its row in the node', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		const hidden = () =>
			Object.fromEntries(
				system
					.drawnNodes()
					.map((n) => [n.name, [...(n.points.material as ShaderMaterial).uniforms.uHidden.value]])
			);
		const points = () =>
			system.exactGroup.children.filter((c) => c.userData.exactStar !== undefined);
		// Every fake row sits at its node's centre with magnitude 10.
		system.setExactStars([
			{
				id: 7,
				record: null!,
				scene: [0, 0, 0],
				tree: [C - 500, C - 500, C - 500],
				absMag: 10,
				point: 7,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		const none = new Array(8).fill(-1);
		expect(hidden()).toMatchObject({ r: none, r0: [0, ...none.slice(1)] });
		expect(points()).toHaveLength(1);
		expect(points()[0].position.toArray()).toEqual([C - 500, C - 500, C - 500]);

		// Another magnitude is another star: nothing to hide.
		system.setExactStars([
			{
				id: 8,
				record: null!,
				scene: [0, 0, 0],
				tree: [C - 500, C - 500, C - 500],
				absMag: 3,
				point: 8,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		expect(hidden()).toMatchObject({ r: none, r0: none });
		expect(points()).toHaveLength(1);

		// A star with no magnitude has no row: a row at its place is a different star.
		system.setExactStars([
			{
				id: 9,
				record: null!,
				scene: [0, 0, 0],
				tree: [C - 500, C - 500, C - 500],
				absMag: null,
				point: 9,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		expect(hidden()).toMatchObject({ r: none, r0: none });
		expect(points()).toHaveLength(1);

		system.setExactStars([]);
		expect(hidden()).toMatchObject({ r: none, r0: none });
		expect(points()).toHaveLength(0);
	});

	it('draws a host and the focus on their own, each hiding its row', async () => {
		buildTree(new Array(8).fill(10));
		nodes.get('r0')!.mags = [10, 11, 12];
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		const star = (id: number, absMag: number): StarAnchor => ({
			id,
			record: null!,
			scene: [0, 0, 0],
			tree: [C - 500, C - 500, C - 500],
			absMag,
			point: id,
			colour: null,
			radiusKm: null,
			teff: null
		});
		const r0 = () => {
			const node = system.drawnNodes().find((n) => n.name === 'r0')!;
			return [...(node.points.material as ShaderMaterial).uniforms.uHidden.value];
		};
		const points = () =>
			system.exactGroup.children.filter((c) => c.userData.exactStar !== undefined);
		system.setExactStars([star(7, 10), star(8, 12), star(7, 10)]);
		expect(r0()).toEqual([0, 2, -1, -1, -1, -1, -1, -1]);
		expect(points().map((p) => p.userData.exactStar)).toEqual([7, 8]);
		const picks = system.pickDraws().filter((d) => d.points.userData.exactStar !== undefined);
		expect(picks).toHaveLength(2);
		const base = (picks[1].material as ShaderMaterial).uniforms.uPickBase.value as number;
		expect(system.pickedStar(base)).toEqual({ id: 8 });

		system.setExactStars([star(8, 12)]);
		expect(r0()).toEqual([2, -1, -1, -1, -1, -1, -1, -1]);
		expect(points().map((p) => p.userData.exactStar)).toEqual([8]);
		expect(system.pickedStar(base)).toEqual({ id: 8 });

		const floor = (id: number) => {
			const point = points().find((p) => p.userData.exactStar === id) as Points;
			return (point.material as ShaderMaterial).uniforms.uFloor.value;
		};
		system.setExactStars([star(7, 10)], [star(8, 12), star(7, 10)]);
		expect(points()).toHaveLength(2);
		expect([floor(7), floor(8)]).toEqual([FOCUS_FLOOR_MAG, NO_FLOOR]);
		system.setExactStars([star(8, 12)], [star(7, 10)]);
		expect([floor(7), floor(8)]).toEqual([NO_FLOOR, FOCUS_FLOOR_MAG]);
		system.dispose();
	});

	it('hides the row of each of eight exact stars, and no more', async () => {
		buildTree(new Array(8).fill(10));
		nodes.get('r0')!.mags = [20, 21, 22, 23, 24, 25, 26, 27, 28];
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		const star = (id: number, absMag: number): StarAnchor => ({
			id,
			record: null!,
			scene: [0, 0, 0],
			tree: [C - 500, C - 500, C - 500],
			absMag,
			point: id,
			colour: null,
			radiusKm: null,
			teff: null
		});
		system.setExactStars([20, 21, 22, 23, 24, 25, 26, 27, 28].map((mag) => star(mag, mag)));
		const node = system.drawnNodes().find((n) => n.name === 'r0')!;
		const hidden = (node.points.material as ShaderMaterial).uniforms.uHidden.value;
		expect([...hidden]).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
		system.dispose();
	});

	it('sizes and colours the focused photosphere and reverses its CSS-pixel handoff', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const ctx = fakeCtx();
		const scene = new Scene();
		const system = new StarfieldSystem(
			ctx,
			scene,
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		const radiusKm = 2 * 695_700;
		system.setExactStars([
			{
				id: 7,
				record: null!,
				scene: focus,
				tree: [0.1, 0, 0],
				absMag: 5,
				point: 7,
				colour: -0.12,
				radiusKm,
				teff: 3000
			}
		]);
		const surface = system.exactGroup.getObjectByName('star-photosphere') as Mesh<
			SphereGeometry,
			ShaderMaterial
		>;
		const point = system.exactGroup.children.find((c) => c.userData.exactStar === 7) as Points;
		expect(surface.geometry.parameters.radius * PC_SCENE).toBeCloseTo(kmToScene(radiusKm), 12);
		expect(surface.material.uniforms.uColor.value.toArray()).toEqual(
			photosphereColour(3000, -0.12)
		);
		const projection = (camera.projectionMatrix.elements[5] * 900) / 2;
		for (const dpr of [1, 2]) {
			for (const [radiusPx, share] of [
				[1, 0],
				[2, 0],
				[4, 0.5],
				[6, 1],
				[100, 1],
				[4, 0.5],
				[1, 0]
			]) {
				camera.position.set(0, 0, (kmToScene(radiusKm) * projection) / radiusPx);
				system.update(camera, focus, dpr, 1, (clock += 200), 900);
				scene.updateMatrixWorld(true);
				expect(surface.getWorldPosition(new Vector3()).length()).toBeLessThan(1e-8);
				expect(surface.visible).toBe(share > 0);
				expect(surface.material.uniforms.uFade.value).toBeCloseTo(share, 10);
				expect((point.material as ShaderMaterial).uniforms.uFade.value).toBeCloseTo(1 - share, 10);
				expect(point.visible).toBe(share < 1);
				expect(surface.material.depthWrite).toBe(share === 1);
				expect(surface.material.transparent).toBe(share < 1);
				expect(system.pickDraws().some((d) => d.points === point)).toBe(share < 1);
			}
		}
		ctx.layers.setVisible('starfield', false);
		system.update(camera, focus, 1, 0.25, (clock += 200), 900);
		expect(system.group.visible).toBe(false);
		expect(system.exactGroup.visible).toBe(false);
		expect(surface.material.uniforms.uGain.value).toBeCloseTo(system.exactShare() * 0.25);
		const geometryDispose = vi.spyOn(surface.geometry, 'dispose');
		const materialDispose = vi.spyOn(surface.material, 'dispose');
		system.setExactStars([]);
		expect(geometryDispose).toHaveBeenCalledOnce();
		expect(materialDispose).toHaveBeenCalledOnce();
		expect(system.exactGroup.getObjectByName('star-photosphere')).toBeUndefined();
		system.dispose();
	});

	it.each([null, 0, -1, NaN, Infinity])(
		'does not invent a photosphere for radius %s',
		(radiusKm) => {
			const system = new StarfieldSystem(
				fakeCtx(),
				new Scene(),
				{ points: 1e6, bytes: 1e9, fetches: 8 },
				() => {},
				new PickRegistry()
			);
			system.setExactStars([
				{
					id: 7,
					record: null!,
					scene: [0, 0, 0],
					tree: [0.1, 0, 0],
					absMag: 5,
					point: 7,
					colour: 1,
					radiusKm,
					teff: 5000
				}
			]);
			expect(system.exactGroup.getObjectByName('star-photosphere')).toBeUndefined();
			expect(system.exactGroup.children.find((c) => c.userData.exactStar === 7)?.visible).toBe(
				true
			);
			system.dispose();
		}
	);

	it('keeps local stars independent of the sky fade and layer switch', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const ctx = fakeCtx();
		const system = new StarfieldSystem(
			ctx,
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		const material = makeStarMaterial(starUniforms());
		material.uniforms.uFade.value = 1;
		material.uniforms.uDistancePc.value = 0.01;
		const point = new Points(new BufferGeometry(), material);
		await settle(system, camera, focus);
		ctx.layers.setVisible('starfield', false);
		system.update(camera, focus, 2, 0.25, clock + 200);
		system.updateLocalStar(point, true);
		expect(material.uniforms.uLimit.value).toBe(system.stats().dotLimit);
		expect(material.uniforms.uPixelRatio.value).toBe(2);
		expect(material.uniforms.uFloor.value).toBe(FOCUS_FLOOR_MAG);
		expect(material.uniforms.uGain.value).toBe(1);
		expect(material.uniforms.uFade.value).toBe(1);
		expect(material.uniforms.uDistancePc.value).toBe(0.01);
		system.updateLocalStar(point, false);
		expect(material.uniforms.uFloor.value).toBe(NO_FLOOR);
		system.dispose();
		point.geometry.dispose();
		material.dispose();
	});

	it('updates local star resolution without an extrasolar export', () => {
		base = '';
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		const material = makeStarMaterial(starUniforms());
		const point = new Points(new BufferGeometry(), material);
		system.update(camera, focus, 3, 0, clock + 200);
		system.updateLocalStar(point, false);
		expect(material.uniforms.uPixelRatio.value).toBe(3);
		expect(material.uniforms.uGain.value).toBe(1);
		expect(system.share()).toBe(0);
		system.dispose();
		point.geometry.dispose();
		material.dispose();
	});

	it('waits for the minor bodies only while the solar system shows', async () => {
		buildTree(new Array(8).fill(10));
		minorsGate = new Promise(() => {});
		const { camera, focus } = setup();
		const open = (systemShare: number) =>
			new StarfieldSystem(
				fakeCtx(systemShare),
				new Scene(),
				{ points: 1e6, bytes: 1e9, fetches: 8 },
				() => {},
				new PickRegistry()
			);
		const inSystem = open(1);
		await settle(inSystem, camera, focus);
		expect(metadataCalls).toBe(0);
		expect(inSystem.share()).toBe(0);
		const atStar = open(0);
		await settle(atStar, camera, focus);
		expect(metadataCalls).toBe(1);
		expect(atStar.share()).toBeGreaterThan(0.99);
		inSystem.dispose();
		atStar.dispose();
	});

	it('draws the exact stars before the nodes are in', async () => {
		buildTree(new Array(8).fill(10));
		let release = () => {};
		nodeGate = new Promise((resolve) => (release = resolve));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		system.setExactStars([
			{
				id: 7,
				record: null!,
				scene: [0, 0, 0],
				tree: [C - 500, C - 500, C - 500],
				absMag: 10,
				point: 7,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		await settle(system, camera, focus);
		expect(system.stats().cachedNodes).toBe(0);
		expect(system.exactShare()).toBeGreaterThan(0.99);
		expect(system.exactGroup.visible).toBe(true);
		expect(system.pickDraws().map((d) => d.points.userData.exactStar)).toEqual([7]);

		release();
		await settle(system, camera, focus);
		expect(system.share()).toBeGreaterThan(0.99);
		system.dispose();
	});

	it('draws no focus point for a star with no place', async () => {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, focus);
		system.setExactStars([
			{
				id: 9,
				record: null!,
				scene: null,
				tree: null,
				absMag: null,
				point: 9,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		expect(system.exactGroup.children.some((c) => c.userData.exactStar !== undefined)).toBe(false);
	});
});

describe('picking a star', () => {
	async function drawn(registry = new PickRegistry()) {
		buildTree(new Array(8).fill(10));
		const { camera, focus } = setup();
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			registry
		);
		await settle(system, camera, focus);
		return { system, registry };
	}

	it('draws each drawn node with its own range and the uniforms it drew with', async () => {
		const { system, registry } = await drawn();
		const draws = system.pickDraws();
		expect(draws.length).toBeGreaterThan(0);
		expect(draws.length).toBe(system.drawnNodes().filter((n) => n.points.visible).length);
		const bases = new Set<number>();
		for (const { points, material } of draws) {
			const pick = (material as ShaderMaterial).uniforms;
			const draw = (points.material as ShaderMaterial).uniforms;
			// Same objects: the limit, the fade and the hidden row of the last draw.
			expect(pick.uLimit).toBe(draw.uLimit);
			expect(pick.uFade).toBe(draw.uFade);
			expect(pick.uHidden).toBe(draw.uHidden);
			// One pick pixel is one CSS pixel.
			expect(pick.uPixelRatio.value).toBe(1);
			expect((material as ShaderMaterial).vertexShader).toContain('vPick = uPickBase');
			bases.add(pick.uPickBase.value);
			const name = points.userData.starNode as string;
			expect(system.pickedStar(pick.uPickBase.value + 3)).toEqual({
				tree: 'mw',
				node: name,
				row: 3
			});
			expect(registry.resolve(pick.uPickBase.value + 3)).toBeNull();
		}
		expect(bases.size).toBe(draws.length);
		// A second pick reuses the ranges and the materials.
		const again = system.pickDraws();
		expect(again.map((d) => d.material)).toEqual(draws.map((d) => d.material));
	});

	it('reads a row ID from the node ID file, loaded once', async () => {
		const { system } = await drawn();
		const before = system.stats().cachedBytes;
		// Two clicks before the file is in share one load.
		const [a, b] = await Promise.all([
			system.starId({ tree: 'mw', node: 'r0', row: 5 }),
			system.starId({ tree: 'mw', node: 'r0', row: 6 })
		]);
		expect([a, b]).toEqual([rowId('r0', 5), rowId('r0', 6)]);
		expect(await system.starId({ tree: 'mw', node: 'r0', row: 0 })).toBe(rowId('r0', 0));
		expect(fetched.filter((f) => f === 'id:r0')).toHaveLength(1);
		expect(system.stats().cachedBytes).toBeGreaterThan(before);
	});

	it('picks the focused star as that star', async () => {
		const { system } = await drawn();
		system.setExactStars([
			{
				id: 22137869,
				record: null!,
				scene: [0, 0, 0],
				tree: [C - 500, C - 500, C - 500],
				absMag: 10,
				point: 22137869,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		const focusDraw = system.pickDraws().find((d) => d.points.userData.exactStar !== undefined);
		const base = (focusDraw?.material as ShaderMaterial).uniforms.uPickBase.value;
		expect(system.pickedStar(base)).toEqual({ id: 22137869 });
		expect(await system.starId({ id: 22137869 })).toBe(22137869);
		// A new focus takes a new range; the old one names nothing.
		system.setExactStars([]);
		expect(system.pickedStar(base)).toBeNull();
	});

	it('draws nothing to pick where the stars do not draw', async () => {
		const { system } = await drawn();
		expect(system.pickDraws().length).toBeGreaterThan(0);
		system.group.visible = false;
		expect(system.pickDraws()).toEqual([]);
	});

	it('gives back every range when it goes', async () => {
		const { system } = await drawn();
		const bases = system
			.pickDraws()
			.map((d) => (d.material as ShaderMaterial).uniforms.uPickBase.value as number);
		system.dispose();
		for (const base of bases) expect(system.pickedStar(base)).toBeNull();
	});
});

describe('CPU rays of the dust on a device with no sky map', () => {
	/** The part of `StarDust` that the starfield calls. */
	class FakeDust {
		nodeMode = true;
		epoch = 1;
		share = 1;
		readonly update = vi.fn();
		readonly apply = vi.fn();
		readonly dispose = vi.fn();
		credits = () => [];
		busy = () => false;
		sample = () => ({
			places: [],
			sun: new Float64Array(),
			bound: new Float64Array()
		});
		shiftOf = () => 2;
		pointShift = () => 1.5;
	}

	async function drawnWith(dust: FakeDust) {
		buildTree([10, 500, 10, 10, 10, 10, 10, 1000]);
		const { camera, focus } = setup();
		dust.nodeMode = false;
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry(),
			dust as unknown as StarDust
		);
		await settle(system, camera, focus);
		const step = () => {
			clock += 200;
			system.update(camera, focus, 1, 1, clock);
		};
		const shifts = () =>
			system.group.children
				.filter((c): c is Points => c instanceof Points)
				.map((c) => (c.material as ShaderMaterial).uniforms.uDustNode.value as number);
		return { system, step, shifts };
	}

	/** A clock that runs 1 ms on each read: a frame has time for two nodes. */
	function slowClock(): void {
		let t = 0;
		vi.spyOn(performance, 'now').mockImplementation(() => t++);
	}

	it('gives every row the bound of its colour and magnitude', async () => {
		const { system } = await drawnWith(new FakeDust());
		const drawn = system.group.children.filter((c): c is Points => c instanceof Points);
		expect(drawn.length).toBeGreaterThan(0);
		// The fixture rows have BP-RP 0 and absolute G 10.
		const [expected] = dustBounds([0], [10], new Uint8Array(1));
		for (const { geometry } of drawn) {
			const bound = geometry.getAttribute('dustBound');
			expect(bound.normalized).toBe(true);
			expect(bound.count).toBe(geometry.getAttribute('mag').count);
			expect(Array.from(bound.array as Uint8Array).every((byte) => byte === expected)).toBe(true);
		}
		system.dispose();
	});

	it('gives the Sun’s point the stars’ own uniforms, but its own gain', async () => {
		const { system } = await drawnWith(new FakeDust());
		const point = new Points(new BufferGeometry(), makeStarMaterial(starUniforms()));
		const { uniforms } = point.material as ShaderMaterial;
		const gain = uniforms.uGain;
		system.updateLocalStar(point, false);
		const node = system.group.children.find((c): c is Points => c instanceof Points)!;
		const stars = (node.material as ShaderMaterial).uniforms;
		const shared = [
			'uLimit',
			'uPixelRatio',
			'uDustCam',
			'uDustSun',
			'uDustAxes',
			'uDustOrigin',
			'uDustShare'
		];
		for (const name of shared) expect(uniforms[name]).toBe(stars[name]);
		expect(uniforms.uGain).toBe(gain);
		expect(uniforms.uGain).not.toBe(stars.uGain);
		system.dispose();
	});

	it('takes the shifts away when node mode ends, so a map does not count them twice', async () => {
		const dust = new FakeDust();
		const { system, step, shifts } = await drawnWith(dust);
		const point = new Points(new BufferGeometry(), makeStarMaterial(starUniforms()));
		const local = () => (point.material as ShaderMaterial).uniforms.uDustNode.value as number;
		dust.nodeMode = true;
		step();
		system.updateLocalStar(point, false);
		expect(shifts()).toEqual([2, 2, 2]);
		expect(local()).toBe(1.5);

		dust.nodeMode = false;
		step();
		system.updateLocalStar(point, false);
		expect(shifts()).toEqual([0, 0, 0]);
		expect(local()).toBe(0);

		// Back in node mode every node works out its shift again.
		dust.nodeMode = true;
		step();
		system.updateLocalStar(point, false);
		expect(shifts()).toEqual([2, 2, 2]);
		expect(local()).toBe(1.5);
		system.dispose();
	});

	it('lets the loop rest when node mode ends with rays left', async () => {
		const dust = new FakeDust();
		const { system, step } = await drawnWith(dust);
		dust.nodeMode = true;
		step();
		expect(system.busy()).toBe(false);
		dust.epoch++;
		slowClock();
		step();
		expect(system.busy()).toBe(true);
		dust.nodeMode = false;
		vi.restoreAllMocks();
		step();
		expect(system.busy()).toBe(false);
		system.dispose();
	});

	it('goes on from the node where the last frame ran out of time', async () => {
		const dust = new FakeDust();
		const { system, step, shifts } = await drawnWith(dust);
		dust.nodeMode = true;
		// The epoch moves on each frame, as it does under a moving camera.
		slowClock();
		dust.epoch++;
		step();
		expect(shifts().filter((shift) => shift > 0)).toHaveLength(2);
		dust.epoch++;
		step();
		expect(shifts()).toEqual([2, 2, 2]);
		system.dispose();
	});
});

describe('the galaxy tree', () => {
	/** The Milky Way, by its Redshift row: Sgr A*'s direction and distance. */
	const HOME = { ra: 266.41683, dec: -29.00781, adopted_distance: 8178 };
	const homeMpc = icrsToTree(HOME.ra, HOME.dec, HOME.adopted_distance).map((v) => v / 1e6) as Vec3;

	/** A root holding the Milky Way (row 0), a galaxy at 10 Mpc (row 1) and
	 *  another galaxy's star cluster at 1 Mpc (row 2). The root box holds the
	 *  barycentre, so its offsets start there. */
	function buildGalaxies(): void {
		gxNodes.set('r', {
			centre: [GX_C, GX_C, GX_C],
			half: GX_HALF,
			range: 1e12,
			childRange: new Array(8).fill(0),
			rows: 3,
			mags: [-21, -22, -10],
			classes: [2, 2, 3],
			sizes: [0.015, 0.02, 1e-5],
			offsets: [homeMpc, [10, 0, 0], [0, 1, 0]]
		});
	}

	/** The camera `pc` from the Sun along the tree's x axis, or at a place (pc).
	 *  `build` changes the trees before any file loads. */
	async function outside(
		pc: number | Vec3,
		registry = new PickRegistry(),
		glow?: GlowSky,
		build?: () => void,
		ctx = fakeCtx()
	) {
		buildTree(new Array(8).fill(10));
		buildGalaxies();
		build?.();
		galaxiesListed = true;
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const [x, y, z] = typeof pc === 'number' ? [pc, 0, 0] : pc;
		const at = treeToScene(x, y, z, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			ctx,
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			registry,
			null,
			glow
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		return { system, camera, at };
	}

	it('walks in megaparsecs from the point of each box nearest the barycentre', async () => {
		const { system } = await outside(40_000);
		expect(fetched).toContain('gx:r');
		const view = system.drawnNodes().find((v) => v.tree === 'gx')!;
		expect(view.origin).toEqual([0, 0, 0]);
		const p = system.rowPosition('r', 1, 'gx')!;
		expect(p[0] / (10e6 * PC_SCENE)).toBeCloseTo(1, 6);
		expect(Math.hypot(p[1], p[2])).toBeLessThan(1e-6 * p[0]);
	});

	it('draws the V of the file and redshifts every row from the camera', async () => {
		const { system } = await outside(40_000);
		const view = system.drawnNodes().find((v) => v.tree === 'gx')!;
		const mag = view.points.geometry.getAttribute('mag').array as Float32Array;
		expect([...mag]).toEqual([-21, -22, -10]);
		const rest = view.points.geometry.getAttribute('restColour').array as Float32Array;
		expect([...rest]).toEqual([0, 0, 0]);
		expect((view.points.material as ShaderMaterial).uniforms.uRedshift.value).toBe(true);
		// A cluster fades by its half-light radius in pc; a galaxy never does.
		const fade = view.points.geometry.getAttribute('fadeSize').array as Float32Array;
		expect([fade[0], fade[1]]).toEqual([0, 0]);
		expect(fade[2]).toBeCloseTo(10, 5);
	});

	it("sets its limit by the view's distance from its target", async () => {
		const { system, camera } = await outside(40_000);
		const viewPc = camera.position.length() / PC_SCENE;
		expect(system.stats().galaxies!.targetLimit).toBeCloseTo(galaxyLimitMag(viewPc), 9);
	});

	it('keeps its least share of the point budget, and the trees no more than the budget', async () => {
		// Stars enough for the whole budget, and galaxies enough for more than
		// their share. Every box is over the limit, and none so bright that it
		// loads whatever the budget, but the galaxy box that holds the camera.
		buildTree(new Array(8).fill(1e5));
		buildGalaxies();
		gxNodes.get('r')!.childRange = new Array(8).fill(100);
		for (let k = 0; k < 8; k++) {
			const q = GX_HALF / 2;
			const centre: Vec3 = [
				GX_C + (k & 1 ? q : -q),
				GX_C + (k & 2 ? q : -q),
				GX_C + (k & 4 ? q : -q)
			];
			gxNodes.set(`r${k}`, {
				centre,
				half: q,
				range: 100,
				childRange: new Array(8).fill(0),
				rows: 100
			});
		}
		galaxiesListed = true;
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const budget = 520;
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: budget, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		const rows = (tree: string) =>
			system
				.drawnNodes()
				.filter((v) => v.tree === tree)
				.reduce((sum, v) => sum + v.points.geometry.getAttribute('mag').count, 0);
		expect(rows('gx')).toBeGreaterThan(budget * 0.2);
		expect(rows('mw') + rows('gx')).toBeLessThanOrEqual(budget);
	});

	it('loads only once the whole walk does', async () => {
		buildTree(new Array(8).fill(10));
		buildGalaxies();
		galaxiesListed = true;
		// 10 AU from the Sun, where only the naked-eye stars preload.
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(10 / 206_264.8, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8, preload: true },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(fetched).toContain('r');
		expect(fetched.some((f) => f.startsWith('gx:'))).toBe(false);
	});

	it("lets the camera out to the tree's half size, and only with the tree", async () => {
		const { system } = await outside(40_000);
		expect(system.galaxyReach()).toBe(GX_HALF * 1e6 * PC_SCENE);
		const { system: stars } = await (async () => {
			galaxiesListed = false;
			const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
			const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
			const system = new StarfieldSystem(
				fakeCtx(),
				new Scene(),
				{ points: 1e6, bytes: 1e9, fetches: 8 },
				() => {},
				new PickRegistry()
			);
			await settle(system, camera, [at.x, at.y, at.z]);
			return { system };
		})();
		expect(stars.availability()).toBe('yes');
		expect(stars.galaxyReach()).toBeNull();
	});

	it("picks a galaxy by its tree, node and row, and reads its ID from the tree's ID file", async () => {
		const registry = new PickRegistry();
		const { system } = await outside(40_000, registry);
		const draw = system.pickDraws().find((d) => d.points.userData.starTree === 'gx')!;
		const base = (draw.material as ShaderMaterial).uniforms.uPickBase.value as number;
		const picked = system.pickedStar(base + 1);
		expect(picked).toEqual({ tree: 'gx', node: 'r', row: 1 });
		expect(await system.starId(picked!)).toBe(rowId('r', 1));
		expect(fetched).toContain('id:gx:r');
		expect(fetched).not.toContain('id:r');
	});

	it("takes the Milky Way's light from the glow by the distance from the Galactic centre", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const shareRow = (system: InstanceType<typeof StarfieldSystem>) => {
			const view = system.drawnNodes().find((v) => v.tree === 'gx')!;
			return (view.points.material as ShaderMaterial).uniforms.uShareRow.value as number;
		};
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		let glowShare = NaN;
		const glow = { ...fakeGlow(1), update: (frame: GlowFrame) => (glowShare = frame.share) };
		for (const [fromCentre, point] of [
			[40_000, 0],
			[200_000, 0.5],
			[400_000, 1]
		]) {
			const place: Vec3 = [centre[0] + fromCentre, centre[1], centre[2]];
			const { system } = await outside(place, new PickRegistry(), glow as unknown as GlowSky);
			expect(shareRow(system)).toBe(0);
			expect(system.stats().galaxies!.homeShare).toBeCloseTo(point, 9);
			expect(glowShare).toBeCloseTo(1 - point, 9);
		}
	});

	it("takes the Milky Way's light from a glow that draws it from outside by its size", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		let last!: GlowFrame;
		const glow = {
			...fakeGlow(1),
			outside: 1,
			update: (frame: GlowFrame) => (last = frame)
		};
		const heightPx = 1_080;
		const pixelRad = (2 * Math.tan(Math.PI / 6)) / heightPx;
		// Past the limit of the galaxies, as at 40 Mpc with this short view, the point has no light.
		for (const [fromCentre, point, starsDark, lit] of [
			[40_000, 0, false, true],
			[400_000, 0, true, true],
			[40e6, 1, true, false]
		] as const) {
			const place: Vec3 = [centre[0] + fromCentre, centre[1], centre[2]];
			const { system, camera, at } = await outside(
				place,
				new PickRegistry(),
				glow as unknown as GlowSky
			);
			for (let i = 0; i < 10; i++) {
				clock += 200;
				system.update(camera, [at.x, at.y, at.z], 1, 1, clock, heightPx);
				await new Promise((resolve) => setTimeout(resolve, 0));
			}
			const px = milkyWayPx(fromCentre, pixelRad);
			expect(system.stats().galaxies!.homeShare).toBeCloseTo(point, 9);
			expect(last.share).toBeCloseTo(1 - point, 9);
			expect(last.fromCentrePc).toBeCloseTo(fromCentre, 3);
			expect(last.clouds).toBeCloseTo(1 - milkyWayPointShare(fromCentre), 9);
			expect(last.point!.px).toBeCloseTo(px, 3);
			expect(last.point!.arrival).toBe(1);
			if (lit) expect(last.point!.light[0]).toBeGreaterThan(0);
			else expect(last.point!.light).toEqual([0, 0, 0]);
			// The stars give their light away by the distance, as with no glow from outside.
			const stars = system.drawnNodes().filter((v) => v.tree === 'mw');
			expect(stars.length === 0).toBe(starsDark);
		}
	});

	it('moves the point from the law by distance to the law by size as the glow from outside arrives', async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		let last!: GlowFrame;
		const glow = { ...fakeGlow(1), outside: 0, update: (frame: GlowFrame) => (last = frame) };
		const fromCentre = 1e6;
		const place: Vec3 = [centre[0] + fromCentre, centre[1], centre[2]];
		const heightPx = 1_080;
		const px = milkyWayPx(fromCentre, (2 * Math.tan(Math.PI / 6)) / heightPx);
		const { system, camera, at } = await outside(
			place,
			new PickRegistry(),
			glow as unknown as GlowSky
		);
		const step = async () => {
			clock += 200;
			system.update(camera, [at.x, at.y, at.z], 1, 1, clock, heightPx);
			await new Promise((resolve) => setTimeout(resolve, 0));
		};
		await step();
		expect(system.stats().galaxies!.homeShare).toBeCloseTo(1, 9);
		expect(last.point).toBeNull();
		glow.outside = 0.5;
		await step();
		expect(system.stats().galaxies!.homeShare).toBeCloseTo(1 - 0.5 * spriteShare(px), 9);
		expect(last.share).toBeCloseTo(0.5 * spriteShare(px), 9);
		expect(last.point!.px).toBeCloseTo(px, 3);
	});

	it('gives the glow all the Clouds where no galaxy tree draws them', async () => {
		buildTree(new Array(8).fill(10));
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		let last!: GlowFrame;
		const glow = { ...fakeGlow(1), outside: 1, update: (frame: GlowFrame) => (last = frame) };
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry(),
			null,
			glow as unknown as GlowSky
		);
		const at = treeToScene(400_000, 0, 0, { x: 0, y: 0, z: 0 });
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(last.clouds).toBe(1);
		expect(last.point).toBeNull();
	});

	it("keeps the Milky Way's light in the glow and the stars until its point's node draws", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		let release!: () => void;
		galaxyGate = new Promise((resolve) => (release = resolve));
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		let glowShare = NaN;
		// No glow loaded: the stars' dots hold all its light.
		const glow = { ...fakeGlow(null), update: (frame: GlowFrame) => (glowShare = frame.share) };
		const place: Vec3 = [centre[0] + 400_000, centre[1], centre[2]];
		const { system, camera, at } = await outside(
			place,
			new PickRegistry(),
			glow as unknown as GlowSky
		);
		const stars = () => system.drawnNodes().filter((v) => v.tree === 'mw');
		expect(glowShare).toBe(1);
		expect(stars().length).toBeGreaterThan(0);
		expect((stars()[0].points.material as ShaderMaterial).uniforms.uGain.value).toBe(1);

		release();
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(system.stats().galaxies!.homeShare).toBe(1);
		expect(glowShare).toBe(0);
		expect(stars()).toEqual([]);
	});

	it("still finds the row of a Milky Way cluster where the Milky Way's point holds its light", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		const place: Vec3 = [centre[0] + 400_000, centre[1], centre[2]];
		// A cluster at the centre of box r7, which the stars loaded on the way out.
		const { system, camera, at } = await outside(place, undefined, undefined, () => {
			nodes.get('r7')!.classes = [3];
		});
		const focus: Vec3 = [at.x, at.y, at.z];
		const stars = () => system.drawnNodes().filter((v) => v.tree === 'mw');
		expect(stars()).toEqual([]);
		const limit = system.stats().limit;

		system.setExactStars([
			{
				id: 11,
				record: null!,
				scene: [0, 0, 0],
				tree: [C + 500, C + 500, C + 500],
				absMag: null,
				rowClass: 'star_cluster',
				rowTree: 'mw',
				point: 11,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		await settle(system, camera, focus);
		const exact = system.exactGroup.children.find((c) => c.userData.exactStar === 11);
		expect(exact?.visible).toBe(true);
		// Found, it needs the stars no more.
		expect(stars()).toEqual([]);
		// The cluster draws to the stars' limit, which the search did not cut.
		expect(system.stats().limit).toBeCloseTo(limit, 2);
	});

	it("holds the stars' boxes of a Milky Way cluster's place, drawing and crediting nothing, while its row is missing", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		const place: Vec3 = [centre[0] + 400_000, centre[1], centre[2]];
		const ctx = fakeCtx();
		// Box r7 holds no cluster row, so no walk finds one.
		const { system, camera, at } = await outside(place, undefined, undefined, undefined, ctx);
		const focus: Vec3 = [at.x, at.y, at.z];
		const stars = () => system.drawnNodes().filter((v) => v.tree === 'mw');
		const starCredits = () => vi.mocked(ctx.credits.setStars).mock.lastCall![0];

		system.setExactStars([
			{
				id: 11,
				record: null!,
				scene: [0, 0, 0],
				tree: [C + 500, C + 500, C + 500],
				absMag: null,
				rowClass: 'star_cluster',
				rowTree: 'mw',
				point: 11,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		await settle(system, camera, focus);
		const loads = fetched.length;
		await settle(system, camera, focus);
		expect(fetched.length).toBe(loads);
		expect(stars().map((v) => v.name)).toEqual(['r', 'r7']);
		for (const view of stars()) {
			expect((view.points.material as ShaderMaterial).uniforms.uGain.value).toBe(0);
		}
		expect(starCredits()).toEqual([]);

		system.setExactStars([]);
		await settle(system, camera, focus);
		expect(stars()).toEqual([]);
	});

	it("finds a cluster of another galaxy in the galaxies' tree, and loads no box of the stars for it", async () => {
		let release!: () => void;
		galaxyGate = new Promise((resolve) => (release = resolve));
		// A cluster 1.4 kpc out on each axis: in the stars' box r7, whose stars are
		// too faint to load, and in the galaxies' root, which waits at the gate.
		const place: Vec3 = [C + 500, C + 500, C + 500];
		const { system, camera, at } = await outside(40_000, undefined, undefined, () => {
			const ranges = new Array(8).fill(10);
			ranges[7] = 1e-6;
			buildTree(ranges);
			const root = gxNodes.get('r')!;
			root.rows = 4;
			root.mags!.push(-8);
			root.classes!.push(3);
			root.sizes!.push(1e-5);
			root.offsets!.push(place.map((v) => v / 1e6) as Vec3);
		});
		const focus: Vec3 = [at.x, at.y, at.z];
		const limit = system.stats().limit;

		system.setExactStars([
			{
				id: 12,
				record: null!,
				scene: [0, 0, 0],
				tree: place,
				absMag: null,
				rowClass: 'star_cluster',
				rowTree: 'gx',
				point: 12,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		await settle(system, camera, focus);
		expect(fetched).not.toContain('r7');
		expect(system.stats().limit).toBeCloseTo(limit, 2);

		release();
		await settle(system, camera, focus);
		const exact = system.exactGroup.children.find((c) => c.userData.exactStar === 12) as Points;
		expect(exact.visible).toBe(true);
		expect(exact.geometry.getAttribute('mag').array[0]).toBe(-8);
		expect(fetched).not.toContain('r7');
	});

	it("draws an exact galaxy's sprite from its point, and leaves its row out of its node's sprites", async () => {
		shapesListed = true;
		const { system, camera, at } = await outside(40_000, undefined, undefined, () => {
			const root = gxNodes.get('r')!;
			root.shapeRange = 1e9;
			root.shapeRadii = [5, 6];
		});
		expect(fetched).toContain('shape:gx:r');
		const galaxy = (id: number, row: number): StarAnchor => ({
			id,
			record: null!,
			scene: [0, 0, 0],
			tree: (row === 0 ? homeMpc : [10, 0, 0]).map((v) => v * 1e6) as Vec3,
			absMag: null,
			rowClass: 'galaxy',
			rowTree: 'gx',
			point: id,
			colour: null,
			radiusKm: null,
			teff: null
		});
		// The focused galaxy and a trip's other end, in the same node.
		system.setExactStars([galaxy(21, 1)], [galaxy(22, 0)]);
		await settle(system, camera, [at.x, at.y, at.z]);

		const view = system.drawnNodes().find((v) => v.tree === 'gx')!;
		// The node's sprites, beside its points in the walk's group.
		const nodeSprites = view.points.parent!.children.find(
			(c) => c.name === 'galaxy-sprites'
		) as Mesh;
		const nodeUniforms = (nodeSprites.material as ShaderMaterial).uniforms;
		const pointUniforms = (view.points.material as ShaderMaterial).uniforms;
		expect(nodeUniforms.uHidden).toBe(pointUniforms.uHidden);
		expect([...(nodeUniforms.uHidden.value as Int32Array)].slice(0, 2).sort()).toEqual([0, 1]);
		for (const [id, row, floor] of [
			[21, 1, FOCUS_FLOOR_MAG],
			[22, 0, NO_FLOOR]
		]) {
			const point = system.exactGroup.children.find((c) => c.userData.exactStar === id) as Points;
			const sprite = point.children.find((c) => c.name === 'galaxy-sprites') as Mesh;
			const geometry = sprite.geometry as InstancedBufferGeometry;
			expect([...(geometry.getAttribute('row').array as Float32Array)]).toEqual([row]);
			const own = (point.material as ShaderMaterial).uniforms;
			const uniforms = (sprite.material as ShaderMaterial).uniforms;
			for (const name of ['uFloor', 'uFade', 'uGain', 'uShapeShare']) {
				expect(uniforms[name]).toBe(own[name]);
			}
			expect(uniforms.uFloor.value).toBe(floor);
			expect(uniforms.uShapeShare.value).toBe(1);
		}
	});

	it('fades the stars with the glow as the point takes the light', async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		const centre = icrsToTree(266.41683, -29.00781, 8277);
		const place: Vec3 = [centre[0] + 200_000, centre[1], centre[2]];
		const { system } = await outside(place, new PickRegistry(), fakeGlow(null));
		const star = system.drawnNodes().find((v) => v.tree === 'mw')!;
		expect((star.points.material as ShaderMaterial).uniforms.uGain.value).toBeCloseTo(0.5, 9);
	});

	it('leaves the glow whole with no galaxy tree', async () => {
		let glowShare = NaN;
		const glow = { ...fakeGlow(1), update: (frame: GlowFrame) => (glowShare = frame.share) };
		buildTree(new Array(8).fill(10));
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(1e6, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry(),
			null,
			glow as unknown as GlowSky
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		expect(glowShare).toBe(1);
	});

	it("loads nothing until the Milky Way's record has been looked up", async () => {
		homeGalaxy = 42;
		homeValues = HOME;
		let looked!: () => void;
		lookupGate = new Promise((resolve) => (looked = resolve));
		buildTree(new Array(8).fill(10));
		buildGalaxies();
		galaxiesListed = true;
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		const focus: Vec3 = [at.x, at.y, at.z];
		await settle(system, camera, focus);
		expect(fetched).toContain('r');
		expect(fetched.some((f) => f.startsWith('gx:'))).toBe(false);
		looked();
		await settle(system, camera, focus);
		expect(fetched).toContain('gx:r');
		const view = system.drawnNodes().find((v) => v.tree === 'gx')!;
		expect((view.points.material as ShaderMaterial).uniforms.uShareRow.value).toBe(0);
	});

	it('loads the boxes that may hold a focused galaxy, however faint, until its row is found', async () => {
		buildTree(new Array(8).fill(10));
		buildGalaxies();
		// Child 7 holds one faint galaxy, far past the limit from the camera.
		const childRange = new Array(8).fill(0);
		childRange[7] = 1e-6;
		gxNodes.get('r')!.childRange = childRange;
		const place: Vec3 = [50, 60, 70];
		gxNodes.set('r7', {
			centre: [GX_C + GX_HALF / 2, GX_C + GX_HALF / 2, GX_C + GX_HALF / 2],
			half: GX_HALF / 2,
			range: 1e-6,
			childRange: new Array(8).fill(0),
			rows: 1,
			mags: [-8],
			classes: [2],
			offsets: [place.map((v) => v - GX_C) as Vec3]
		});
		galaxiesListed = true;
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e18);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		const focus: Vec3 = [at.x, at.y, at.z];
		await settle(system, camera, focus);
		expect(fetched).toContain('gx:r');
		expect(fetched).not.toContain('gx:r7');

		system.setExactStars([
			{
				id: 9,
				record: null!,
				scene: [0, 0, 0],
				tree: place.map((v) => v * 1e6) as Vec3,
				absMag: null,
				rowClass: 'galaxy',
				rowTree: 'gx',
				point: 9,
				colour: null,
				radiusKm: null,
				teff: null
			}
		]);
		const exact = () =>
			system.exactGroup.children.find((c) => c.userData.exactStar === 9) as Points;
		expect(exact().visible).toBe(false);
		await settle(system, camera, focus);
		expect(fetched).toContain('gx:r7');
		expect(exact().visible).toBe(true);
		expect(exact().geometry.getAttribute('mag').array[0]).toBe(-8);
	});
});

describe('a star cluster of the Milky Way tree', () => {
	it('fades over the distances at which its member stars carry its light', async () => {
		buildTree(new Array(8).fill(10));
		nodes.get('r')!.classes = [3, 1];
		nodes.get('r')!.sizes = [5, 5];
		const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
		camera.position.set(0, 0, 1e-3);
		camera.updateMatrixWorld();
		const at = treeToScene(40_000, 0, 0, { x: 0, y: 0, z: 0 });
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		await settle(system, camera, [at.x, at.y, at.z]);
		const root = system.node('r')!;
		const fade = root.points.geometry.getAttribute('fadeSize').array as Float32Array;
		// A star keeps no fade, whatever its size column holds.
		expect([fade[0], fade[1], fade[2]]).toEqual([5, 0, 0]);
	});
});

describe('the lensed star programs', () => {
	it('keeps the first material drawn for each image and each galaxy-shapes define', () => {
		buildTree(new Array(8).fill(10));
		const system = new StarfieldSystem(
			fakeCtx(),
			new Scene(),
			{ points: 1e6, bytes: 1e9, fetches: 8 },
			() => {},
			new PickRegistry()
		);
		// Private: the walk reaches them through its host.
		const lens = system as unknown as {
			lensMaterial(plain: ShaderMaterial, image: 'primary' | 'secondary'): ShaderMaterial;
			dropLensMaterial(material: ShaderMaterial): void;
		};
		const disposed: ShaderMaterial[] = [];
		const drawn = (shapes: boolean) => {
			const plain = makeStarMaterial(starUniforms(), NO_FLOOR, shapes);
			const material = lens.lensMaterial(plain, 'primary');
			material.addEventListener('dispose', () => disposed.push(material));
			(material.onBeforeRender as () => void)();
			return material;
		};
		const star = drawn(false);
		const galaxy = drawn(true);
		const again = drawn(true);
		for (const material of [star, galaxy, again]) lens.dropLensMaterial(material);
		expect(disposed).toEqual([again]);
		system.dispose();
		expect(disposed).toEqual([again, star, galaxy]);
	});
});
