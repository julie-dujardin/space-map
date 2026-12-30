import { Mesh, MeshStandardMaterial, SphereGeometry, Texture, type TextureLoader } from 'three';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { kmToScene } from '#lib/math/units.ts';
import { defaultSceneSettings, setSceneSettings } from '#lib/scene/settings.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { CreditsStore } from '#lib/scene/state/credits.svelte.ts';
import { ObjectType } from '#lib/types/objects.ts';
import type { BodyObjects } from '../../types';
import { drawsSurfaceMap, type SurfaceMaps, surfaceOf, syncSurfaceMap } from './system';
import { shownMap } from './surface-choice';
import { syncShape, unloadBodyTexture } from './textures';

/** A change of map takes the terrain, the shape and the picture layers along. */

const ID = 'body';
const RADIUS_KM = 260;
const credit = { source: 's', organisation: 'o', type: 'cylindrical' };
const maps = {
	texture: credit,
	tiers: ['low'],
	specular: { ...credit, id: `${ID}_specular`, tiers: ['low'] },
	displacement: {
		...credit,
		id: `${ID}_displacement`,
		tiers: ['low'],
		scale_km: 80,
		bias_km: 210,
		absolute_radius: true
	},
	layers: [
		{
			...credit,
			id: 'thorium',
			map_type: 'thorium',
			kind: 'composition',
			name: 'thorium',
			tiers: ['low']
		},
		{
			...credit,
			id: 'elevation',
			map_type: 'elevation',
			kind: 'relief',
			name: 'elevation',
			from: 'displacement'
		}
	]
} as unknown as SurfaceMaps;
const radii = { a: 289, b: 280, c: 229 };

it('leaves a map for flat maps off the globe', () => {
	const eros = { texture: { ...credit, flat_only: true }, tiers: ['low'] };
	expect(surfaceOf(ID, eros)).toBeUndefined();
	expect(drawsSurfaceMap(ID, eros)).toBe(false);
	expect(drawsSurfaceMap(ID, { ...eros, texture: credit })).toBe(true);
});

/** Answers each load when it is told to. */
function slowLoader() {
	const waiting: (() => void)[] = [];
	const load = (_url: string, done: (texture: Texture) => void) => {
		waiting.push(() => done(new Texture()));
	};
	const answer = async () => {
		for (const give of waiting.splice(0)) give();
		await new Promise((resolve) => setTimeout(resolve));
	};
	return { textureLoader: { load } as unknown as TextureLoader, answer };
}

function body(wanted: boolean): BodyObjects {
	return {
		body: { data: { id: ID, objectType: ObjectType.ASTEROID, radiusKm: RADIUS_KM } },
		mesh: new Mesh(new SphereGeometry(), new MeshStandardMaterial()),
		radiusScene: kmToScene(RADIUS_KM),
		displacementMap: null,
		specularMap: null,
		selfShadow: null,
		clouds: null,
		emissive: null,
		surfaceMap: { ...credit, id: ID },
		surfaceMaps: { systemId: ID, maps, radii },
		mapsWanted: wanted
	} as unknown as BodyObjects;
}

const { textureLoader, answer } = slowLoader();
const bodies = { dataVersion: 0 };

function choose(bo: BodyObjects, map?: string, credits = new CreditsStore()): void {
	setSceneSettings({ ...defaultSceneSettings(), surfaceMaps: map ? { [ID]: map } : {} });
	const ctx = { credits, bodies } as unknown as ContextManager;
	syncSurfaceMap(bo, { textureLoader, currentJd: 2461000.5, ctx });
}

describe('syncSurfaceMap', () => {
	afterEach(() => {
		setSceneSettings(defaultSceneSettings());
		vi.restoreAllMocks();
	});

	it('draws a map of data on the smooth ellipsoid, and the terrain again after it', async () => {
		const bo = body(true);
		choose(bo, 'elevation');
		await answer();
		expect(bo.displacementMap).not.toBeNull();
		choose(bo, 'thorium');
		await answer();
		expect(bo.displacementMap).toBeNull();
		expect((bo.mesh!.material as MeshStandardMaterial).displacementMap).toBeNull();
		expect(bo.radiusScene).toBeCloseTo(kmToScene(radii.a));
		const before = bodies.dataVersion;
		choose(bo);
		await answer();
		expect(bo.displacementMap).not.toBeNull();
		// The craft on the ground are placed again.
		expect(bodies.dataVersion).toBeGreaterThan(before);
		expect(bo.mesh!.scale.toArray()).toEqual([1, 1, 1]);
		expect(bo.radiusScene).toBeCloseTo(kmToScene(RADIUS_KM));
	});

	it('drops the heights that come in after the reader has left for a map of data', async () => {
		const bo = body(true);
		choose(bo, 'elevation');
		choose(bo, 'thorium');
		await answer();
		expect(bo.displacementMap).toBeNull();
	});

	it('brings the picture layers back before the heights of a relief layer are in', async () => {
		const bo = body(true);
		choose(bo, 'elevation');
		choose(bo);
		await answer();
		expect(bo.specularMap).not.toBeNull();
	});

	it('loads nothing on a body whose maps are not wanted', async () => {
		const bo = body(false);
		choose(bo, 'thorium');
		await answer();
		expect(bo.surfaceMap?.id).toBe('thorium');
		expect(bo.textureTier).toBeUndefined();
	});

	it('keeps the look of the picture on the ground until the next one is in', async () => {
		const bo = body(true);
		choose(bo, 'thorium');
		await answer();
		choose(bo);
		expect(bo.surfaceMap?.id).toBe(ID);
		expect(shownMap(bo)?.id).toBe('thorium');
		await answer();
		expect(shownMap(bo)?.id).toBe(ID);
	});

	it('loads a map at once, and drops the one still on its way', async () => {
		const bo = body(true);
		choose(bo, 'thorium');
		choose(bo);
		await answer();
		expect(bo.textureTier).toBe('low');
		expect(shownMap(bo)?.id).toBe(ID);
		expect(bo.textureLoading).toBe(false);
	});

	it('lets a map load again after a release in the middle of a load', () => {
		const bo = body(true);
		choose(bo, 'thorium');
		expect(bo.textureLoading).toBe(true);
		unloadBodyTexture(bo);
		expect(bo.textureLoading).toBe(false);
	});

	it('keeps the mask of the water that came in first on the material', async () => {
		const bo = body(true);
		choose(bo, 'thorium');
		choose(bo);
		choose(bo, 'elevation');
		choose(bo);
		await answer();
		expect(bo.specularMap).not.toBeNull();
		expect((bo.mesh!.material as MeshStandardMaterial).roughnessMap).toBe(bo.specularMap);
	});

	it('takes the heights off where the client shows no terrain', async () => {
		const bo = body(true);
		const settings = { ...defaultSceneSettings(), showDisplacement: false };
		setSceneSettings({ ...settings, surfaceMaps: { [ID]: 'elevation' } });
		syncSurfaceMap(bo, { textureLoader, currentJd: 2461000.5 });
		await answer();
		expect(bo.displacementMap).not.toBeNull();
		setSceneSettings(settings);
		syncSurfaceMap(bo, { textureLoader, currentJd: 2461000.5 });
		expect(bo.displacementMap).toBeNull();
	});

	it('credits only what the map draws with', async () => {
		const credits = new CreditsStore();
		const layers = () => [...credits.imagery.values()].map(({ layer, map }) => map?.name ?? layer);
		const bo = body(true);
		choose(bo, 'elevation', credits);
		choose(bo, undefined, credits);
		await answer();
		expect(layers().sort()).toEqual(['specular', 'surface', 'topography']);
		choose(bo, 'thorium', credits);
		await answer();
		expect(layers()).toEqual(['thorium']);
		choose(bo, 'elevation', credits);
		await answer();
		expect(layers().sort()).toEqual(['elevation', 'topography']);
	});

	it('drops the credit of a layer that an earlier body of the same world drew', async () => {
		const credits = new CreditsStore();
		credits.registerImagery('specular', ID, ID, credit);
		choose(body(true), 'thorium', credits);
		await answer();
		expect(credits.imageryOf('specular')).toEqual([]);
	});
});

it('gives a body with ordinary heights its ellipsoid under every map', () => {
	const bo = body(true);
	syncShape(bo, radii, { absolute_radius: false }, undefined);
	expect(bo.body.drawnRadii).toEqual(radii);
});

it('gives a body with heights of whole radii its sphere back after a map without terrain', () => {
	const bo = body(true);
	const whole = { absolute_radius: true };
	const widest = { a: RADIUS_KM, b: 250, c: 220 };
	syncShape(bo, widest, whole, { kind: 'composition' });
	expect(bo.mesh!.scale.y).toBeLessThan(1);
	syncShape(bo, widest, whole, undefined);
	expect(bo.mesh!.scale.toArray()).toEqual([1, 1, 1]);
	expect(bo.body.drawnRadii).toBeUndefined();
});
