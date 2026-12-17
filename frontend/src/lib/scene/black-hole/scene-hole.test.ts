import {
	type BufferGeometry,
	type Mesh,
	Object3D,
	PerspectiveCamera,
	Points,
	type ShaderMaterial,
	Vector3
} from 'three';
import { describe, expect, it, vi } from 'vitest';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { type ExtrasolarRecord, SYSTEM_SLUG } from '#lib/fetch/extrasolar/lookup.ts';
import { elementsOffset } from '#lib/math/orbit/offset.ts';
import { kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { cameraMotionScale } from '#lib/scene/camera/motion-scale.ts';
import { holdStarSystem, loadStarSystem } from '#lib/scene/exoplanets/star-system.ts';
import { pixelAngle } from '#lib/scene/starfield/lens.ts';
import { starUniforms } from '#lib/scene/starfield/material.ts';
import { ExoplanetStore } from '#lib/scene/exoplanets/store.ts';
import { ExoplanetSystems } from '#lib/scene/exoplanets/systems.ts';
import { extrasolarView, holeDiskView } from '#lib/scene/focus/star-focus.ts';
import type { PromotionRegistry } from '#lib/scene/focus/promotion.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { minCameraDistance } from '#lib/scene/visibility/camera-limits.ts';
import type { PositionedBody, StarAnchor } from '#lib/types/objects.ts';
import { DEFLECTION_FORMAT } from './deflection-table';
import { type DiskRecord, diskBox } from './disk';
import { BH1, BH1_HOLE, BH1_POINT, BH1_STAR, gaiaBh1Lookup } from './__fixtures__/gaia-bh1';
import {
	CAMERA_LIMIT_RADII,
	HOLE_VIEW_RS,
	RS_KM_PER_SOLAR_MASS,
	holeRsKm,
	lensRange
} from './hole';
import { BlackHoleLayer, type KeptHole, nearestHole } from './layer';

const RS_KM = Math.fround(BH1.holeMass) * RS_KM_PER_SOLAR_MASS;
/** 1 mrad a pixel. */
const PIXEL = 1e-3;
/** About 1 mrad a pixel at the view's centre, with a 60° view. */
const HEIGHT_PX = 1047;
const DISK: DiskRecord = {
	state: 'bright',
	innerKm: null,
	outerKm: 1e4 * RS_KM,
	inclination: 60,
	positionAngle: 90,
	nodeSource: null,
	absMag: 5,
	assumed: [],
	references: []
};
/** The tests hold their bodies themselves, with no LRU to keep them from. */
const NO_PINS = { pinExtrasolarFor() {} };

/** The share of a disk's light that the layer under `parent` draws: as its
 *  image, and as its point while the image is under a few pixels. */
function diskLight(parent: Object3D): number {
	const [quad] = parent.children as Mesh<BufferGeometry, ShaderMaterial>[];
	const point = quad.children.find((child) => child instanceof Points) as
		| Points<BufferGeometry, ShaderMaterial>
		| undefined;
	const image = quad.material.uniforms.uDiskLight.value.z;
	return image + (point?.visible ? point.material.uniforms.uFade.value : 0);
}

/** The bodies of the fixture in a scene that holds them, as a page of the system does. */
async function system(holeMass: number | null = BH1.holeMass) {
	const lookup = gaiaBh1Lookup(holeMass);
	const byId = new Map<string, PositionedBody>();
	const ctx = {
		getBody: (id: string) => byId.get(id),
		place: (body: PositionedBody) => body.extrasolar?.scene ?? null,
		exoplanets: {
			planetHostOf: ExoplanetStore.prototype.planetHostOf,
			heldHostOf: () => undefined
		},
		bodies: {
			addExtrasolar: (body: PositionedBody) => byId.set(body.data.id, body),
			notifyBodiesAdded() {},
			pinExtrasolar() {}
		},
		visibility: {}
	} as unknown as ContextManager;
	const plan = await holdStarSystem(ctx, await loadStarSystem(BH1_POINT, lookup), null, lookup);
	const [point, star, hole] = [BH1_POINT, BH1_STAR, BH1_HOLE].map(
		(id) => byId.get(extrasolarObjectId(id))!
	);
	return { point, star, hole, ctx, plan };
}

/** The fixture's system as the renderer drives it: its bodies on their
 *  drawn orbits, the systems that follow the focus, and the hole's layer.
 *  `frame` runs a frame of them in the renderer's order, the camera `r`
 *  radii from the floating origin; `settle` focuses the hole, the origin
 *  going with it, until its pair has faded in. */
async function drawnSystem() {
	const lookup = gaiaBh1Lookup();
	const byId = new Map<string, PositionedBody>();
	const place = (body: PositionedBody, jd: number): Vec3 | null => {
		const parent = body.orbitCenterId ? byId.get(body.orbitCenterId) : undefined;
		const at = body.extrasolar?.scene;
		if (!body.orbitElements || !parent) return at ? [at[0], at[1], at[2]] : null;
		const base = place(parent, jd);
		const offset = elementsOffset(body.data, jd);
		if (!base || typeof offset === 'string') return null;
		return [base[0] + offset[0], base[1] + offset[1], base[2] + offset[2]];
	};
	const ctx = {
		getBody: (id: string) => byId.get(id),
		place,
		exoplanets: {
			index: null,
			// The fixture has no planets.
			loadIndex: () => new Promise<void>(() => {}),
			ensureStarSystem: async (root: number) =>
				holdStarSystem(ctx, await loadStarSystem(root, lookup), null, lookup),
			heldHostOf: () => undefined,
			held: () => null,
			planetHostOf: ExoplanetStore.prototype.planetHostOf
		},
		bodies: {
			addExtrasolar: (body: PositionedBody) => byId.set(body.data.id, body),
			notifyBodiesAdded() {},
			pinExtrasolar() {}
		},
		visibility: {}
	} as unknown as ContextManager;
	const promotion = { syncSystemBodies() {} } as unknown as PromotionRegistry;
	const systems = new ExoplanetSystems(ctx, promotion, () => {});
	await ensureExtrasolarBody(ctx, extrasolarObjectId(BH1_HOLE), lookup);
	const hole = byId.get(extrasolarObjectId(BH1_HOLE))!;
	const parent = new Object3D();
	const layer = new BlackHoleLayer(
		parent,
		{ setLens() {}, drawsExact: () => false, pointUniforms: starUniforms(), glow: null },
		DEFLECTION_FORMAT,
		NO_PINS
	);
	// The rest of the system comes in with the focus on the hole.
	const body = (id: number) => byId.get(extrasolarObjectId(id))!;
	const rs = kmToScene(RS_KM);
	const camera = new PerspectiveCamera(60, 16 / 9, rs, 1e10 * rs);
	const pixel = pixelAngle(camera, HEIGHT_PX);
	const jd = BH1.periastron;
	// Stays where the focus left it.
	let focus = place(hole, jd)!;
	const frame = (focused: PositionedBody | undefined, r = HOLE_VIEW_RS) => {
		camera.position.set(0, 0, r * rs);
		camera.updateMatrixWorld();
		systems.update({
			jd,
			camera: [focus[0], focus[1], focus[2] + r * rs],
			viewportPx: HEIGHT_PX,
			fovDeg: 60,
			dtMs: 16,
			outside: 1,
			lensPixel: pixel,
			focused
		});
		layer.update(systems.holes(focused), focused?.extrasolar, camera, focus, HEIGHT_PX, false, 1);
		return layer.drawn;
	};
	const settle = async () => {
		for (let i = 0; i < 100 && hole.extrasolar!.light !== 1; i++) {
			frame(hole);
			focus = place(hole, jd)!;
			await new Promise((resolve) => setTimeout(resolve));
		}
	};
	const range = lensRange(rs, pixel);
	return { systems, layer, parent, hole, body, frame, settle, focus: () => focus, range };
}

describe('a member classed a black hole', () => {
	it('is a hole of its mass, with no sphere, point or light', async () => {
		const { hole, star, point } = await system();
		expect(hole.extrasolar!.lensRsKm).toBe(RS_KM);
		expect(RS_KM).toBeCloseTo(28.41, 2);
		expect(hole.extrasolar!.radiusKm).toBeNull();
		expect(hole.data.radiusKm).toBeNaN();
		expect(hole.extrasolar!.tree).toBeNull();
		expect(hole.extrasolar!.absMag).toBeNull();
		expect(star.extrasolar!.lensRsKm).toBeUndefined();
		expect(point.extrasolar!.lensRsKm).toBeUndefined();
	});

	it('draws on the orbit of its pair', async () => {
		const { plan } = await system();
		expect(plan.pairs.map((pair) => [pair.first, pair.second])).toEqual([[BH1_STAR, BH1_HOLE]]);
		expect(plan.pairs[0].orbit.barycentre).toBeCloseTo(9.62 / 10.55, 6);
	});

	it('is a hole that draws nothing with no mass', async () => {
		const { hole } = await system(null);
		expect(hole.extrasolar!.lensRsKm).toBeNull();
		expect(hole.extrasolar!.radiusKm).toBeNull();
		const at = hole.extrasolar!.scene!;
		const camera = new Vector3(0, 0, kmToScene(100));
		expect(nearestHole([hole.extrasolar!], camera, at, PIXEL)).toBeNull();
		expect(extrasolarView(hole).distance).toBeGreaterThan(kmToScene(1e6));
		expect(minCameraDistance(hole)).toBeGreaterThan(0);
	});
});

describe('a hole with a row of its own', () => {
	const record = (
		cls: string,
		mass: number | null,
		home = 'point-source',
		column = 'mass_literature'
	) =>
		({
			id: 7,
			home,
			metadata: { class: cls },
			rows: new Map([[home, { number: (name: string) => (name === column ? mass : null) }]])
		}) as unknown as ExtrasolarRecord;

	it('has the size of the mass on that row', () => {
		expect(holeRsKm(record('black hole', 10))).toBeCloseTo(29.5325, 9);
		expect(holeRsKm(record('black hole', null))).toBeNull();
		expect(holeRsKm(record('star', 10))).toBeUndefined();
	});

	it('takes the mass of a Black-hole mass row from its mass column', () => {
		const hole = record('black hole', 10, 'black-hole-mass', 'mass');
		expect(holeRsKm(hole)).toBeCloseTo(29.5325, 9);
		expect(holeRsKm(record('black hole', 10, 'black-hole-mass'))).toBeNull();
	});
});

describe("the light of a hole's system", () => {
	it('gives the companion all the light of the point, and the hole none', async () => {
		const { point, star, hole } = await system();
		// 13.77 at 480 pc.
		expect(point.extrasolar!.absMag).toBeCloseTo(BH1.gMag - 5 * Math.log10(BH1.distance) + 5, 1);
		expect(star.extrasolar!.absMag).toBeCloseTo(point.extrasolar!.absMag!, 12);
		expect(hole.extrasolar!.absMag).toBeNull();
		expect(star.extrasolar!.radiusKm).toBeCloseTo(BH1.starRadius * 695_700, 0);
	});
});

describe('the camera at a hole', () => {
	it('comes to 1.01 Schwarzschild radii of its centre', async () => {
		const { hole, star } = await system();
		expect(CAMERA_LIMIT_RADII).toBe(1.01);
		expect(minCameraDistance(hole) / kmToScene(RS_KM)).toBeCloseTo(1.01, 10);
		// The star rule holds for the companion.
		expect(minCameraDistance(star)).toBeCloseTo(kmToScene(BH1.starRadius * 695_700 * 1.25), 7);
	});

	it('frames the hole where its shadow is a disc', async () => {
		const { hole, star } = await system();
		expect(extrasolarView(hole)).toEqual({ distance: kmToScene(HOLE_VIEW_RS * RS_KM) });
		expect(extrasolarView(star).distance).toBe(1e4);
	});

	it('frames a hole with a disk from where the disk and its lensed rim fit the view', async () => {
		const { hole } = await system();
		const halfHeight = Math.tan(Math.PI / 6);
		const r = () => holeDiskView(hole.extrasolar!)! / kmToScene(RS_KM);
		hole.extrasolar!.holeDisk = { ...DISK, outerKm: 8 * RS_KM };
		// Its shadow frames it nearer.
		expect(holeDiskView(hole.extrasolar!)).toBeNull();
		for (const outerRs of [17, 30, 1e4]) {
			hole.extrasolar!.holeDisk = { ...DISK, outerKm: outerRs * RS_KM };
			expect(r()).toBeGreaterThan(HOLE_VIEW_RS);
			for (const cosTilt of [0, 0.5, 1]) {
				const box = diskBox(outerRs, r(), cosTilt, Math.PI);
				expect(box!.along).toBeLessThan(halfHeight);
				expect(box!.across).toBeLessThan(halfHeight);
			}
		}
		// A wide disk fills most of the view.
		expect(Math.asin(1e4 / r())).toBeGreaterThan(0.5 * (Math.PI / 6));
		// With no plan to say which pairs draw, a hole of a star system is
		// framed by its shadow: the disk's distance can be on a drawn orbit.
		expect(extrasolarView(hole).distance / kmToScene(RS_KM)).toBeCloseTo(HOLE_VIEW_RS, 9);
		// A hole in no star system.
		const { record } = hole.extrasolar!;
		const rows = new Map([...record.rows].filter(([slug]) => slug !== SYSTEM_SLUG));
		hole.extrasolar!.record = { ...record, metadata: { ...record.metadata, system: null }, rows };
		expect(extrasolarView(hole).distance / kmToScene(RS_KM)).toBeCloseTo(r(), 9);
	});

	it('slows its zoom toward the limit, by the height over the horizon', async () => {
		const { hole } = await system();
		const focus = hole.extrasolar!.scene!;
		Object.assign(hole, { position: [...focus] });
		const camera = new PerspectiveCamera(60, 1, 1e-9, 1);
		const scale = (r: number) => {
			camera.position.set(0, 0, kmToScene(r * RS_KM));
			return cameraMotionScale(camera, [...focus], hole, undefined).translate;
		};
		expect(scale(50)).toBeCloseTo(49 / 50, 6);
		expect(scale(2)).toBeCloseTo(0.5, 6);
		expect(scale(1.02)).toBeCloseTo(0.02 / 1.02, 6);
	});

	it('turns about the hole at the full rate, down to the limit', async () => {
		const { hole, star } = await system();
		const camera = new PerspectiveCamera(60, 1, 1e-9, 1);
		const rotate = (body: PositionedBody, radiusKm: number) => {
			const focus = body.extrasolar!.scene ?? [0, 0, 0];
			Object.assign(body, { position: [...focus] });
			camera.position.set(0, 0, kmToScene(1.01 * radiusKm));
			return cameraMotionScale(camera, [...focus], body, undefined).rotate;
		};
		expect(rotate(hole, RS_KM)).toBe(1);
		// A star's ground is tracked.
		expect(rotate(star, star.extrasolar!.radiusKm!)).toBeLessThan(0.1);
	});
});

describe('the hole that draws', () => {
	it('is the nearest one inside its lens range', async () => {
		const { hole } = await system();
		// At its own place, 480 pc out, a double steps by 1.8 km: the scene
		// subtracts the floating origin first.
		const focus = [3, -2, 1] as const;
		const anchor = { ...hole.extrasolar!, scene: [...focus] as [number, number, number] };
		const rs = kmToScene(RS_KM);
		// The ring is 0.25 px at 2 / (0.25 px)² radii: 3.2e7 at 1 mrad a pixel.
		expect(lensRange(rs, PIXEL) / rs).toBeCloseTo(3.2e7, -3);
		const at = (r: number) => nearestHole([anchor], new Vector3(r * rs, 0, 0), focus, PIXEL);
		expect(at(3.1e7)?.hole).toBe(anchor);
		expect(at(3.3e7)).toBeNull();
		const near = { ...anchor, id: 2, drawnAt: [focus[0] + 10 * rs, focus[1], focus[2]] as const };
		const found = nearestHole([anchor, near], new Vector3(8 * rs, 0, 0), focus, PIXEL);
		expect(found?.hole).toBe(near);
		expect(found!.distance / rs).toBeCloseTo(2, 2);
	});

	it('is one in its lens range, the focused one first, else the nearest', async () => {
		const { hole } = await system();
		const focus = [3, -2, 1] as const;
		const rs = kmToScene(RS_KM);
		const near = { ...hole.extrasolar!, scene: [...focus] as [number, number, number] };
		const other = { ...near, id: 2 };
		other.scene = [focus[0], focus[1] + 200 * rs, focus[2]];
		const camera = new Vector3(50 * rs, 0, 0);
		const at = (holes: StarAnchor[], focused?: StarAnchor) =>
			nearestHole(holes, camera, focus, PIXEL, { focused })?.hole;
		expect(at([other, near])).toBe(near);
		expect(at([near, other], other)).toBe(other);
		// A far one, focused or not, draws as a disk point only with none in range.
		const far = { ...near, id: 3, holeDisk: DISK };
		far.scene = [focus[0] + 1e9 * rs, 0, 0];
		expect(at([near, far])).toBe(near);
		expect(at([far, near], far)).toBe(near);
		expect(at([far], far)).toBe(far);
		const farther = { ...far, id: 4 };
		farther.scene = [focus[0] + 2e9 * rs, 0, 0];
		expect(at([farther, far])).toBe(far);
		expect(at([far, farther], farther)).toBe(farther);
		// Out of its range with no disk, or one that does not draw, it cannot.
		const bare = { ...far, holeDisk: undefined };
		expect(at([near, bare], bare)).toBe(near);
		expect(at([bare], bare)).toBeUndefined();
		const flat = { ...far, holeDisk: { ...DISK, outerKm: RS_KM } };
		expect(at([flat], flat)).toBeUndefined();
	});

	it('is the one drawn last while no given one draws, inside its lens range', async () => {
		const { hole } = await system();
		const focus = [3, -2, 1] as const;
		const anchor = { ...hole.extrasolar!, scene: [...focus] as [number, number, number] };
		const rs = kmToScene(RS_KM);
		const range = lensRange(rs, PIXEL) / rs;
		const at = (r: number, holes: StarAnchor[], kept: KeptHole | null, focused?: StarAnchor) =>
			nearestHole(holes, new Vector3(r * rs, 0, 0), focus, PIXEL, { focused, kept });
		const kept = { hole: anchor, dimFrom: 0.5 };
		expect(at(50, [], kept)).toMatchObject({ hole: anchor, light: 1, given: false });
		expect(at(3.1e7, [], kept)?.hole).toBe(anchor);
		expect(at(3.3e7, [], kept)).toBeNull();
		// Its disk dims out over the outer half of its range.
		expect(at(0.5 * range, [], kept)?.light).toBeCloseTo(1, 6);
		expect(at(0.75 * range, [], kept)?.light).toBeCloseTo(0.5, 6);
		// Let go farther out, it dims from there.
		expect(at(0.75 * range, [], { ...kept, dimFrom: 0.75 })?.light).toBeCloseTo(1, 6);
		// It draws before a far disk point, also a focused one.
		const far = { ...anchor, id: 2, holeDisk: DISK };
		far.scene = [focus[0] + 1e9 * rs, 0, 0];
		expect(at(50, [far], kept, far)).toMatchObject({ hole: anchor, given: false });
		expect(at(3.3e7, [far], kept, far)?.hole).toBe(far);
		// A given one in its range draws first when it is nearer or focused.
		const other = { ...anchor, id: 3 };
		other.scene = [focus[0] - 40 * rs, focus[1], focus[2]];
		expect(at(50, [other], kept)?.hole).toBe(anchor);
		expect(at(50, [other], kept, other)?.hole).toBe(other);
		expect(at(-30, [other], kept)?.hole).toBe(other);
		// A body of the same hole that cannot draw yet leaves the kept one drawn.
		const again = { ...anchor, scene: null };
		expect(at(50, [again], kept)?.hole).toBe(anchor);
	});

	it('goes on with the light it had once the focus moves on', async () => {
		const { hole } = await system();
		const anchor = { ...hole.extrasolar!, scene: [0, 0, 0] as [number, number, number] };
		anchor.holeDisk = DISK;
		const parent = new Object3D();
		const layer = new BlackHoleLayer(
			parent,
			{ setLens() {}, drawsExact: () => false, pointUniforms: starUniforms(), glow: null },
			DEFLECTION_FORMAT,
			NO_PINS
		);
		const rs = kmToScene(RS_KM);
		const camera = new PerspectiveCamera(60, 16 / 9, rs, 1e10 * rs);
		const range = lensRange(rs, pixelAngle(camera, HEIGHT_PX)) / rs;
		const light = (r: number, holes: StarAnchor[]) => {
			camera.position.set(0, 0, r * rs);
			camera.updateMatrixWorld();
			layer.update(holes, holes[0], camera, [0, 0, 0], HEIGHT_PX, false, 1);
			return layer.drawn ? diskLight(parent) : 0;
		};
		const r = 0.8 * range;
		const given = light(r, [anchor]);
		expect(given).toBeGreaterThan(0);
		expect(light(r, [])).toBeCloseTo(given, 9);
		expect(light(0.9 * range, [])).toBeLessThan(given);
		expect(light(1.01 * range, [])).toBe(0);
		layer.dispose();
	});

	it('stays on screen once the focus moves on, until the camera leaves its lens range', async () => {
		const { hole } = await system();
		const anchor = { ...hole.extrasolar!, scene: [0, 0, 0] as [number, number, number] };
		const lenses: unknown[] = [];
		const pins: [string, readonly string[]][] = [];
		const layer = new BlackHoleLayer(
			new Object3D(),
			{
				setLens: (lens) => lenses.push(lens),
				drawsExact: () => false,
				pointUniforms: starUniforms(),
				glow: null
			},
			DEFLECTION_FORMAT,
			{ pinExtrasolarFor: (holder, ids) => pins.push([holder, ids]) }
		);
		const rs = kmToScene(RS_KM);
		const camera = new PerspectiveCamera(60, 16 / 9, rs, 1e9 * rs);
		const frame = (r: number, holes: StarAnchor[], focused?: StarAnchor) => {
			camera.position.set(0, 0, r * rs);
			camera.updateMatrixWorld();
			layer.update(holes, focused, camera, [0, 0, 0], HEIGHT_PX, false, 1);
			return layer.drawn;
		};
		expect(frame(HOLE_VIEW_RS, [anchor], anchor)).not.toBeNull();
		// Its body stays past the LRU while it is kept, so a page of it finds it.
		const id = extrasolarObjectId(anchor.id);
		expect(pins).toEqual([['hole', [id]]]);
		// The focus is elsewhere: the systems give no hole.
		expect(frame(HOLE_VIEW_RS, [])).not.toBeNull();
		expect(frame(1e6, [])?.rsScene).toBeCloseTo(rs, 15);
		expect(lenses).toHaveLength(1);
		expect(pins).toEqual([['hole', [id]]]);
		expect(frame(4e7, [])).toBeNull();
		// Out of range once, it is let go.
		expect(pins).toEqual([
			['hole', [id]],
			['hole', []]
		]);
		expect(frame(HOLE_VIEW_RS, [])).toBeNull();
		expect(lenses).toEqual([expect.anything(), null]);
		layer.dispose();
	});

	it('keeps its pair drawn while the camera is in its lens range, and lets it go past it', async () => {
		const { systems, layer, parent, hole, body, frame, settle, range } = await drawnSystem();
		hole.extrasolar!.holeDisk = DISK;
		const rs = kmToScene(RS_KM);
		await settle();
		expect(frame(hole)?.position.length()).toBeLessThan(1e-3 * rs);
		const [star, point] = [body(BH1_STAR), body(BH1_POINT)];
		const drawnAt = hole.extrasolar!.drawnAt!;
		// Off its orbit the hole is at its point.
		expect(hole.extrasolar!.scene).toEqual(point.extrasolar!.scene);
		expect(drawnAt).not.toEqual(hole.extrasolar!.scene);
		const light = diskLight(parent);
		expect(light).toBeCloseTo(1, 9);
		const companion = star.extrasolar!.drawnAt!;
		// The focus moves on and the camera stays: the hole, its disk's light and
		// its companion stay as they were, and the point gives no light of its own.
		for (let i = 0; i < 60; i++) {
			expect(frame(undefined)?.position.length()).toBeLessThan(1e-3 * rs);
			expect(diskLight(parent)).toBeCloseTo(light, 9);
		}
		expect(systems.fading).toBe(false);
		expect(hole.extrasolar!.drawnAt).toEqual(drawnAt);
		expect(star.orbitElements).toBeDefined();
		expect(star.extrasolar!.drawnAt).toEqual(companion);
		expect([star.extrasolar!.light, point.extrasolar!.light]).toEqual([1, 0]);
		// Out of its range the pair fades out into the point, and the hole goes.
		const out = (1.01 * range) / rs;
		for (let i = 0; i < 60; i++) frame(undefined, out);
		expect(systems.fading).toBe(false);
		expect(star.orbitElements).toBeUndefined();
		expect(hole.extrasolar!.drawnAt).toBeUndefined();
		expect(point.extrasolar!.light).toBeUndefined();
		expect(frame(undefined, out)).toBeNull();
		// Back in range the hole draws no more: it went with its pair.
		expect(frame(undefined)).toBeNull();
		layer.dispose();
	});

	it('of a pair in range draws on while a far hole with a disk is the focus', async () => {
		const { layer, parent, hole, body, frame, settle, focus, range } = await drawnSystem();
		hole.extrasolar!.holeDisk = DISK;
		const rs = kmToScene(RS_KM);
		await settle();
		frame(undefined);
		const light = diskLight(parent);
		const star = body(BH1_STAR);
		const companion = star.extrasolar!.drawnAt!;
		// Cyg X-1 stands in, in no star system, opened with the camera kept where it is.
		const { record } = hole.extrasolar!;
		const rows = new Map([...record.rows].filter(([slug]) => slug !== SYSTEM_SLUG));
		const [fx, fy, fz] = focus();
		const far = {
			...hole,
			data: { ...hole.data, id: extrasolarObjectId(999) },
			orbitElements: undefined,
			orbitCenterId: undefined,
			extrasolar: {
				...hole.extrasolar!,
				id: 999,
				record: {
					...record,
					id: 999,
					metadata: { ...record.metadata, system: null, parent: null },
					rows
				},
				scene: [fx + 1e9 * rs, fy, fz],
				drawnAt: undefined,
				light: undefined
			}
		} as PositionedBody;
		for (let i = 0; i < 60; i++) {
			expect(frame(far)?.position.length()).toBeLessThan(1e-3 * rs);
			expect(diskLight(parent)).toBeCloseTo(light, 9);
		}
		expect(star.extrasolar!.drawnAt).toEqual(companion);
		// Out of Gaia BH1's range the far one draws as its disk's point.
		const out = (1.01 * range) / rs;
		for (let i = 0; i < 60; i++) frame(far, out);
		expect(frame(far, out)!.position.x / rs).toBeCloseTo(1e9, -2);
		layer.dispose();
	});

	it('kept with no pair draws before a far disk point, until the camera leaves its range', async () => {
		const { hole, star } = await system();
		const rs = kmToScene(RS_KM);
		const lone = { ...hole.extrasolar!, scene: [0, 0, 0] as [number, number, number] };
		const far = { ...lone, id: 2, holeDisk: DISK };
		far.scene = [0, 0, -1e9 * rs];
		const pins: (readonly string[])[] = [];
		const layer = new BlackHoleLayer(
			new Object3D(),
			{ setLens() {}, drawsExact: () => false, pointUniforms: starUniforms(), glow: null },
			DEFLECTION_FORMAT,
			{ pinExtrasolarFor: (_, ids) => pins.push(ids) }
		);
		const camera = new PerspectiveCamera(60, 16 / 9, rs, 1e10 * rs);
		/** The drawn hole's place along z, in radii. */
		const frame = (r: number, holes: StarAnchor[], focused?: StarAnchor) => {
			camera.position.set(0, 0, r * rs);
			camera.updateMatrixWorld();
			layer.update(holes, focused, camera, [0, 0, 0], HEIGHT_PX, false, 1);
			return layer.drawn && layer.drawn.position.z / rs;
		};
		expect(frame(HOLE_VIEW_RS, [lone], lone)).toBeCloseTo(0, 6);
		// The focus goes to a star whose system holds the far hole, then to that hole.
		expect(frame(HOLE_VIEW_RS, [far], star.extrasolar)).toBeCloseTo(0, 6);
		expect(frame(HOLE_VIEW_RS, [far], far)).toBeCloseTo(0, 6);
		expect(pins).toEqual([[extrasolarObjectId(lone.id)]]);
		// Out of the kept one's range the far one draws, and the kept one is let go.
		expect(frame(4e7, [far], far)).toBeCloseTo(-1e9, -2);
		expect(pins).toEqual([[extrasolarObjectId(lone.id)], []]);
		expect(frame(HOLE_VIEW_RS, [far], far)).toBeCloseTo(-1e9, -2);
		layer.dispose();
	});
});

describe('the glow behind the hole that draws', () => {
	it('is asked for after the starfield’s update of the frame, with how far the lens reaches', async () => {
		const { hole } = await system();
		const anchor = { ...hole.extrasolar!, scene: [0, 0, 0] as [number, number, number] };
		const lensed = vi.fn(() => null);
		const layer = new BlackHoleLayer(
			new Object3D(),
			{ setLens() {}, drawsExact: () => false, pointUniforms: starUniforms(), glow: { lensed } },
			DEFLECTION_FORMAT,
			NO_PINS
		);
		const rs = kmToScene(RS_KM);
		const camera = new PerspectiveCamera(60, 16 / 9, rs, 1e9 * rs);
		camera.position.set(0, 0, 5e5 * rs);
		camera.updateMatrixWorld();
		const update = (holes: (typeof anchor)[]) =>
			layer.update(holes, undefined, camera, [0, 0, 0], 1047, false, 1);
		update([anchor]);
		// The starfield's update comes here: it can free the glow that drew last.
		expect(lensed).not.toHaveBeenCalled();
		layer.updateSky(camera, 1047);
		expect(lensed).toHaveBeenCalledOnce();
		// Far from the hole no ray comes from out of view.
		expect(lensed.mock.calls[0]).toEqual([expect.closeTo(-Math.PI / 6, 2)]);
		// Out of its lens range the hole draws no more.
		camera.position.set(0, 0, 4e7 * rs);
		camera.updateMatrixWorld();
		update([]);
		layer.updateSky(camera, 1047);
		expect(lensed).toHaveBeenCalledOnce();
		layer.dispose();
	});
});
