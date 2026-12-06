import { Object3D, PerspectiveCamera, Vector3 } from 'three';
import { describe, expect, it, vi } from 'vitest';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { kmToScene } from '#lib/math/units.ts';
import { cameraMotionScale } from '#lib/scene/camera/motion-scale.ts';
import { holdStarSystem, loadStarSystem } from '#lib/scene/exoplanets/star-system.ts';
import { starUniforms } from '#lib/scene/starfield/material.ts';
import { ExoplanetStore } from '#lib/scene/exoplanets/store.ts';
import { extrasolarView } from '#lib/scene/focus/star-focus.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { minCameraDistance } from '#lib/scene/visibility/camera-limits.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import { DEFLECTION_FORMAT } from './deflection-table';
import { BH1, BH1_HOLE, BH1_POINT, BH1_STAR, gaiaBh1Lookup } from './__fixtures__/gaia-bh1';
import { CAMERA_LIMIT_RS, HOLE_VIEW_RS, RS_KM_PER_SOLAR_MASS, holeRsKm } from './hole';
import { BlackHoleLayer, lensRange, nearestHole } from './layer';

const RS_KM = Math.fround(BH1.holeMass) * RS_KM_PER_SOLAR_MASS;
/** 1 mrad a pixel. */
const PIXEL = 1e-3;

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

describe('a member classed a black hole', () => {
	it('is a hole of its mass, with no sphere, point or light', async () => {
		const { hole, star, point } = await system();
		expect(hole.extrasolar!.holeRsKm).toBe(RS_KM);
		expect(RS_KM).toBeCloseTo(28.41, 2);
		expect(hole.extrasolar!.radiusKm).toBeNull();
		expect(hole.data.radiusKm).toBeNaN();
		expect(hole.extrasolar!.tree).toBeNull();
		expect(hole.extrasolar!.absMag).toBeNull();
		expect(star.extrasolar!.holeRsKm).toBeUndefined();
		expect(point.extrasolar!.holeRsKm).toBeUndefined();
	});

	it('draws on the orbit of its pair', async () => {
		const { plan } = await system();
		expect(plan.pairs.map((pair) => [pair.first, pair.second])).toEqual([[BH1_STAR, BH1_HOLE]]);
		expect(plan.pairs[0].orbit.barycentre).toBeCloseTo(9.62 / 10.55, 6);
	});

	it('is a hole that draws nothing with no mass', async () => {
		const { hole } = await system(null);
		expect(hole.extrasolar!.holeRsKm).toBeNull();
		expect(hole.extrasolar!.radiusKm).toBeNull();
		const at = hole.extrasolar!.scene!;
		const camera = new Vector3(0, 0, kmToScene(100));
		expect(nearestHole([hole.extrasolar!], camera, at, PIXEL)).toBeNull();
		expect(extrasolarView(hole).distance).toBeGreaterThan(kmToScene(1e6));
		expect(minCameraDistance(hole)).toBeGreaterThan(0);
	});
});

describe('a hole with a row of its own', () => {
	const record = (cls: string, mass: number | null) =>
		({
			id: 7,
			home: 'point-source',
			metadata: { class: cls },
			rows: new Map([
				['point-source', { number: (name: string) => (name === 'mass_literature' ? mass : null) }]
			])
		}) as unknown as ExtrasolarRecord;

	it('has the size of the mass on that row', () => {
		expect(holeRsKm(record('black hole', 10))).toBeCloseTo(29.5325, 9);
		expect(holeRsKm(record('black hole', null))).toBeNull();
		expect(holeRsKm(record('star', 10))).toBeUndefined();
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
		expect(CAMERA_LIMIT_RS).toBe(1.01);
		expect(minCameraDistance(hole) / kmToScene(RS_KM)).toBeCloseTo(1.01, 10);
		// The star rule holds for the companion.
		expect(minCameraDistance(star)).toBeCloseTo(kmToScene(BH1.starRadius * 695_700 * 1.25), 7);
	});

	it('frames the hole where its shadow is a disc', async () => {
		const { hole, star } = await system();
		expect(extrasolarView(hole)).toEqual({ distance: kmToScene(HOLE_VIEW_RS * RS_KM) });
		expect(extrasolarView(star).distance).toBe(1e4);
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
});

describe('the glow behind the hole that draws', () => {
	it('is asked for after the starfield’s update of the frame, with how far the lens reaches', async () => {
		const { hole } = await system();
		const anchor = { ...hole.extrasolar!, scene: [0, 0, 0] as [number, number, number] };
		const lensed = vi.fn(() => null);
		const layer = new BlackHoleLayer(
			new Object3D(),
			{ setLens() {}, pointUniforms: starUniforms(), glow: { lensed } },
			DEFLECTION_FORMAT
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
		update([]);
		layer.updateSky(camera, 1047);
		expect(lensed).toHaveBeenCalledOnce();
		layer.dispose();
	});
});
