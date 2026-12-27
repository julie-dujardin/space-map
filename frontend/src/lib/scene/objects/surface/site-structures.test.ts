import {
	BoxGeometry,
	Group,
	Mesh,
	MeshStandardMaterial,
	PerspectiveCamera,
	Vector3,
	type WebGLRenderer
} from 'three';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { kmToScene } from '#lib/math/units.ts';
import type { SiteFile } from '#lib/scene/lod/structure-tiles.ts';
import { MAP, chartColumns, chartPoint, chartRows } from '#lib/scene/lod/tile-window.ts';
import type { BodyObjects, TilePatch } from '#lib/scene/types.ts';
import { getEclipseSceneUniforms } from './eclipse-shadow';
import { SiteStructures } from './site-structures';

const { budget, shadowSize, parseAsync, disposeGltf } = vi.hoisted(() => ({
	budget: vi.fn(),
	shadowSize: vi.fn(),
	parseAsync: vi.fn(),
	disposeGltf: vi.fn()
}));
vi.mock('#lib/scene/render-tier.ts', async (original) => ({
	...(await original<object>()),
	structureTriangles: budget,
	structureShadowSize: shadowSize
}));
vi.mock('../body/model', () => ({ modelLoader: { parseAsync }, disposeGltf }));

const RADIUS = kmToScene(6378);
const LEVEL = 9;
const FILE: SiteFile = {
	lat: 0,
	lon: 0,
	top: 13,
	error: { 13: 0 },
	tiles: {
		'13/0/0': { triangles: 10, box: [-300, 0, -300, 0, 50, 300] },
		'13/1/0': { triangles: 10, box: [0, 0, -300, 300, 50, 300] }
	}
};

/** The direction of a place on the equator. */
const toward = (lon: number) => new Vector3(Math.cos(lon), 0, -Math.sin(lon));

function patchAt(id: string, lon: number): TilePatch {
	const { x, y, z } = toward(lon);
	const place = chartPoint(MAP, x, y, z);
	const column = Math.floor(place.x * chartColumns(MAP, LEVEL));
	const row = Math.floor(place.y * chartRows(MAP, LEVEL));
	return {
		id,
		source: '',
		organisation: '',
		version: 'a',
		max_level: LEVEL,
		x: [column, column],
		y: [row, row],
		structures: { version: 'v', credits: [] }
	};
}

const EAST = 0.2;
const patches = [patchAt('cape', 0), patchAt('other', EAST)];

function earthObjects(): BodyObjects {
	const mesh = new Group();
	const root = new Group();
	root.add(mesh);
	const semiAxesScene = [RADIUS, RADIUS, RADIUS];
	return {
		root,
		mesh,
		radiusScene: RADIUS,
		semiAxesScene,
		surfaceTiles: { patches }
	} as unknown as BodyObjects;
}

function cameraOver(lon: number): PerspectiveCamera {
	const camera = new PerspectiveCamera(50, 1, 1e-12, 10);
	camera.position.copy(toward(lon)).multiplyScalar(RADIUS + kmToScene(1));
	camera.lookAt(0, 0, 0);
	camera.updateMatrixWorld();
	return camera;
}

const answer = (url: string) => {
	const lon = url.includes('/other/') ? (EAST * 180) / Math.PI : 0;
	return new Response(JSON.stringify({ ...FILE, lon }));
};
const flush = () => vi.advanceTimersByTimeAsync(0);

describe('SiteStructures', () => {
	const fetched = vi.fn<(url: string, init: { signal: AbortSignal }) => Promise<Response>>();
	const asked = (part: string) => fetched.mock.calls.filter(([url]) => url.includes(part));
	const capabilities = { maxTextures: 32 };
	const renderer = {
		capabilities,
		getRenderTarget: () => null,
		setRenderTarget: vi.fn(),
		clear: vi.fn(),
		render: vi.fn()
	} as unknown as WebGLRenderer;
	let earth: BodyObjects;
	let structures: SiteStructures;
	const look = (lon = 0) => structures.update(earth, cameraOver(lon), 1000, renderer);
	/** Frames until all is in. */
	async function settle(lon = 0) {
		for (let i = 0; i < 4; i++) {
			look(lon);
			await flush();
		}
	}

	beforeEach(() => {
		vi.useFakeTimers();
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		vi.stubGlobal('fetch', fetched);
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		budget.mockReturnValue(1e6);
		shadowSize.mockReturnValue(0);
		fetched.mockImplementation(async (url) => answer(url));
		parseAsync.mockImplementation(async () => ({ scene: new Group() }));
		earth = earthObjects();
		structures = new SiteStructures(() => {});
	});

	afterEach(() => {
		vi.useRealTimers();
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
		vi.resetAllMocks();
		configureHost({});
	});

	it('loads the site under the camera, and draws its tiles', async () => {
		look();
		expect(structures.loading).toBe(true);
		await settle();
		expect(fetched.mock.calls[0][0]).toBe(
			'https://tiles.example.org/v1/structures/cape/site.json?v=v'
		);
		expect(earth.structures?.group.children).toHaveLength(2);
		expect(structures.loading).toBe(false);
	});

	it('goes to another site, and leaves the first', async () => {
		await settle();
		await settle(EAST);
		expect(asked('/other/')).toHaveLength(3);
		expect(asked('/cape/')[0][1].signal.aborted).toBe(true);
		expect(earth.structures?.group.children).toHaveLength(2);
	});

	it('tells neighbours apart on a flattened Earth', async () => {
		const LAT = 0.45;
		const at = (id: string, row: number): TilePatch => ({
			...patchAt(id, 0),
			max_level: 16,
			x: [chartColumns(MAP, 16) / 2, chartColumns(MAP, 16) / 2],
			y: [row, row]
		});
		const row = Math.floor((0.5 - LAT / Math.PI) * chartRows(MAP, 16));
		// 4.6 km apart. Taken for a sphere, the camera would be 8 km south, nearer to the other.
		earth.surfaceTiles = {
			...earth.surfaceTiles!,
			patches: [at('under', row), at('other', row + 15)]
		};
		const flat = 1 - 1 / 298;
		earth.mesh!.scale.set(RADIUS, RADIUS * flat, RADIUS);
		earth.semiAxesScene = [RADIUS, RADIUS * flat, RADIUS];
		earth.mesh!.updateMatrixWorld();
		const camera = cameraOver(0);
		camera.position.set(Math.cos(LAT), flat * Math.sin(LAT), 0).multiplyScalar(RADIUS);
		structures.update(earth, camera, 1000, renderer);
		expect(asked('/under/')).toHaveLength(1);
		expect(asked('/other/')).toHaveLength(0);
	});

	it('asks again for a list that failed, and gives up in the end', async () => {
		fetched.mockRejectedValue(new Error('down'));
		look();
		await vi.advanceTimersByTimeAsync(60_000);
		look();
		expect(asked('site.json')).toHaveLength(4);
		expect(structures.loading).toBe(false);
	});

	it('draws the site once its list comes on a later try', async () => {
		fetched.mockRejectedValueOnce(new Error('down'));
		look();
		await vi.advanceTimersByTimeAsync(3000);
		await settle();
		expect(earth.structures?.group.children).toHaveLength(2);
	});

	it('goes on without a tile that failed', async () => {
		fetched.mockImplementation(async (url) =>
			url.includes('13/0/0') ? new Response(null, { status: 404 }) : answer(url)
		);
		await settle();
		expect(asked('13/0/0')).toHaveLength(1);
		expect(earth.structures?.group.children).toHaveLength(1);
		expect(structures.loading).toBe(false);
	});

	it('drops the tiles still on their way when the option goes off', async () => {
		let arrive: (gltf: { scene: Group }) => void = () => {};
		parseAsync.mockReturnValue(new Promise((resolve) => (arrive = resolve)));
		await settle();
		budget.mockReturnValue(0);
		look();
		expect(structures.loading).toBe(false);
		arrive({ scene: new Group() });
		await flush();
		expect(disposeGltf).toHaveBeenCalledTimes(2);
		expect(earth.structures).toBeUndefined();
	});

	it('draws nothing on ground that this embed may not show', async () => {
		configureHost({ tilesUrl: 'https://tiles.example.org', textures: 'open' });
		earth.surfaceTiles!.distribution = 'site-only';
		await settle();
		expect(fetched).not.toHaveBeenCalled();
	});

	it('leaves the shader of the ground alone where the option has no shadows', async () => {
		const walls = new Mesh(
			new BoxGeometry(10, 10, 10),
			new MeshStandardMaterial({ name: 'walls', vertexColors: true })
		);
		parseAsync.mockImplementation(async () => ({ scene: new Group().add(walls.clone()) }));
		const ground = new MeshStandardMaterial();
		(earth.mesh as unknown as Mesh).material = ground;
		const sun = getEclipseSceneUniforms().uSunDir.value;
		const before = sun.clone();
		onTestFinished(() => void sun.copy(before));
		sun.copy(toward(0.5));
		await settle();
		expect(ground.version).toBe(0);
		expect(renderer.render).not.toHaveBeenCalled();
		shadowSize.mockReturnValue(1024);
		look();
		expect(ground.version).toBe(1);
		expect(renderer.render).toHaveBeenCalled();
		expect(ground.defines).not.toHaveProperty('SAMPLERS_SHORT');

		// The windows of the night lights take the last samplers of such a device.
		capabilities.maxTextures = 16;
		onTestFinished(() => void (capabilities.maxTextures = 32));
		earth.emissiveTiles = {} as BodyObjects['emissiveTiles'];
		look();
		expect(ground.defines).toHaveProperty('SAMPLERS_SHORT');
	});

	it('leaves Earth as it was when it goes', async () => {
		await settle();
		structures.dispose(earth);
		expect(earth.structures).toBeUndefined();
		look();
		expect(earth.root.children).toEqual([earth.mesh]);
	});
});
