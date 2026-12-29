import { afterEach, describe, expect, it, vi } from 'vitest';
import { Group, Object3D, PerspectiveCamera } from 'three';
import type { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { EARTH_ID } from '#lib/constants.ts';
import { kmToScene } from '#lib/math/units.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { FLAG_NO_LABEL } from '#lib/fetch/nomenclature/parse.ts';
import { labelDiameterM, updateNomenclatureVisibility } from './nomenclature';

/** Height of the drawn ground, km. */
let groundKm = 0;
const sampled = vi.hoisted(() => ({ n: 0 }));
vi.mock('#lib/scene/position/rendered-surface.ts', () => ({
	surfaceDataEpoch: () => 0,
	groundPointKm: () => {
		sampled.n++;
		return [(R_KM + groundKm) * 2, 0, 0];
	}
}));

const R_KM = 3389.5;
const W = 1920;
const H = 1080;
const PROJ = H / (2 * Math.tan(Math.PI / 6));

/** A Mars-sized body at the origin with one label per diameter, all at the
 *  sub-camera point, seen from `altitudeKm` above it. */
function scene(
	diamsM: number[],
	altitudeKm: number,
	activeIdx = -1,
	{ id = 'body', clouds = false, kind = undefined as string | undefined } = {}
) {
	const group = new Group();
	const mesh = new Object3D();
	group.add(mesh);
	const labels = diamsM.map(() => {
		const lbl = Object.assign(new Object3D(), { element: { classList: { toggle() {} } } });
		lbl.position.set(kmToScene(R_KM), 0, 0);
		mesh.add(lbl);
		return lbl as unknown as CSS2DObject;
	});
	const n = diamsM.length;
	const bo = {
		body: { data: { id, radiusKm: R_KM } },
		clouds: clouds ? { mesh: { visible: true } } : null,
		surfaceMap: { kind },
		group,
		radiusScene: kmToScene(R_KM),
		nomenclatureLabels: labels,
		nomenclatureDiamsM: Float32Array.from(diamsM),
		nomenclatureMaxRadial: kmToScene(R_KM),
		nomenclatureSX: new Float32Array(n),
		nomenclatureSY: new Float32Array(n),
		nomenclatureActiveIndex: activeIdx
	} as unknown as BodyObjects;
	const camera = new PerspectiveCamera(60, W / H, kmToScene(0.001), 1);
	const dist = kmToScene(R_KM + altitudeKm);
	camera.position.set(dist, 0, 0);
	camera.lookAt(0, 0, 0);
	camera.updateMatrixWorld();
	const screenR = (bo.radiusScene / dist) * PROJ;
	updateNomenclatureVisibility(bo, true, screenR, PROJ, camera, W, H);
	return labels.map((l) => l.visible);
}

describe('labelDiameterM', () => {
	it('has a size for a chaos region (CH) and none for a chasma (CM)', () => {
		expect(labelDiameterM({ typeCode: 'CH', diameterM: 5_000, flags: 0 }, R_KM)).toBe(5_000);
		expect(labelDiameterM({ typeCode: 'CM', diameterM: 5_000, flags: 0 }, R_KM)).toBe(0);
	});

	it('has no size for a feature that the data gives no label', () => {
		const pad = { typeCode: 'L2', diameterM: 2_000 };
		expect(labelDiameterM({ ...pad, flags: 0 }, R_KM)).toBe(2_000);
		expect(labelDiameterM({ ...pad, flags: FLAG_NO_LABEL }, R_KM)).toBe(0);
	});
});

describe('updateNomenclatureVisibility', () => {
	it('sizes a feature by its distance from the camera, not the body centre', () => {
		// 10 km from 100 km up is ~94 px; from the centre it would be ~3 px.
		expect(scene([10_000], 100)).toEqual([true]);
	});

	it('hides under clouds all but the active feature, and nothing on Earth', () => {
		const two = [10_000, 10_000];
		expect(scene(two, 100, 1, { clouds: true })).toEqual([false, true]);
		expect(scene(two, 100, -1, { clouds: true })).toEqual([false, false]);
		expect(scene(two, 100, -1, { clouds: true, id: EARTH_ID })).toEqual([true, true]);
	});

	it('hides all but the active feature on a map with names of its own', () => {
		const two = [10_000, 10_000];
		expect(scene(two, 100, 1, { kind: 'historical' })).toEqual([false, true]);
		expect(scene(two, 100, -1, { kind: 'historical' })).toEqual([false, false]);
		expect(scene(two, 100, -1, { kind: 'geology' })).toEqual([true, true]);
	});

	it('hides features too small on screen, never ones too large', () => {
		expect(scene([1_000, 1_000_000], 100)).toEqual([false, true]);
	});

	it('past the count cap, hides the labels furthest from the wanted size', () => {
		// From 100 km up: 14 km is ~130 px, 1000 km ~9400 px, 3 km ~28 px.
		const shown = scene([1_000_000, ...Array(40).fill(14_000), 3_000], 100);
		expect(shown.filter(Boolean)).toHaveLength(40);
		expect([shown[0], shown[41]]).toEqual([false, false]);
	});

	it('shows a non-circular feature only when it is selected', () => {
		expect(scene([0], 100)).toEqual([false]);
		expect(scene([0], 100, 0)).toEqual([true]);
	});
});

describe('labels on the drawn ground', () => {
	afterEach(() => {
		groundKm = 0;
		sampled.n = 0;
	});

	/** One label under the camera, on a mesh with the scale of an ellipsoid. */
	function seated() {
		const group = new Group();
		const mesh = new Object3D();
		mesh.scale.set(2, 1, 1);
		group.add(mesh);
		const label = Object.assign(new Object3D(), { element: { classList: { toggle() {} } } });
		mesh.add(label);
		const bo = {
			body: { data: { id: 'body', radiusKm: R_KM } },
			group,
			mesh,
			radiusScene: kmToScene(R_KM),
			terrainWindow: null,
			displacementMap: null,
			nomenclatureLabels: [label],
			nomenclatureDiamsM: Float32Array.of(10_000),
			nomenclatureMaxRadial: kmToScene(R_KM + 20),
			nomenclatureSeats: {
				latRad: Float64Array.of(0),
				lonRad: Float64Array.of(0),
				round: 1,
				seatedIn: new Uint32Array(1)
			},
			nomenclatureSX: new Float32Array(1),
			nomenclatureSY: new Float32Array(1),
			nomenclatureActiveIndex: 0
		} as unknown as BodyObjects;
		const camera = new PerspectiveCamera(60, W / H, kmToScene(0.001), 1);
		camera.position.set(kmToScene(R_KM * 2 + 100), 0, 0);
		camera.lookAt(0, 0, 0);
		camera.updateMatrixWorld();
		const heightKm = () => {
			updateNomenclatureVisibility(bo, true, 5_000, PROJ, camera, W, H);
			return label.position.x / kmToScene(1) - R_KM;
		};
		return { bo, heightKm };
	}

	it('follows the ground when a finer grid or another map moves it', () => {
		const { bo, heightKm } = seated();
		groundKm = 2;
		expect(heightKm()).toBeCloseTo(2, 6);
		groundKm = 4;
		bo.terrainWindow = {} as BodyObjects['terrainWindow'];
		expect(heightKm()).toBeCloseTo(4, 6);
		groundKm = 0;
		bo.terrainWindow = null;
		bo.displacementMap = {} as BodyObjects['displacementMap'];
		expect(heightKm()).toBeCloseTo(0, 6);
	});

	it('reads the ground once while it stays the same', () => {
		const { heightKm } = seated();
		heightKm();
		heightKm();
		expect(sampled.n).toBe(1);
	});
});
