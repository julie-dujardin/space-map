import { type BufferGeometry, Object3D, PerspectiveCamera, type Points, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { pointSourceRecord } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
import { kmToScene } from '#lib/math/units.ts';
import { extrasolarData, extrasolarView, makeStarBody } from '#lib/scene/focus/star-focus.ts';
import { starUniforms } from '#lib/scene/starfield/material.ts';
import {
	cameraRadiusKm,
	minCameraDistance,
	surfaceClearanceKm
} from '#lib/scene/visibility/camera-limits.ts';
import { discRadiusKm, type PositionedBody } from '#lib/types/objects.ts';
import {
	NEUTRON_STAR_KELVIN,
	NEUTRON_STAR_MASS,
	NEUTRON_STAR_RADIUS_KM,
	NEUTRON_STAR_VIEW_RADII,
	hasStarPoint,
	type NeutronStar
} from './compact';
import { CAMERA_LIMIT_RADII, RS_KM_PER_SOLAR_MASS } from './hole';
import { DEFLECTION_FORMAT } from './deflection-table';
import { BlackHoleQuad } from './hole-quad';
import { BlackHoleLayer, nearestHole } from './layer';
import { SurfaceModel } from './surface';

const RS_KM = NEUTRON_STAR_MASS * RS_KM_PER_SOLAR_MASS;
const STAR: NeutronStar = {
	mass: NEUTRON_STAR_MASS,
	radiusKm: NEUTRON_STAR_RADIUS_KM,
	drawnKm: NEUTRON_STAR_RADIUS_KM,
	kelvin: NEUTRON_STAR_KELVIN,
	imageKm: 0,
	defaults: ['mass', 'radius', 'surface_temperature'],
	massAssumed: false,
	estimated: false,
	massRow: null,
	timing: null
};
STAR.imageKm = new SurfaceModel(STAR.radiusKm, RS_KM, STAR.kelvin).impactRs * RS_KM;

function pulsar(): PositionedBody {
	const record = { id: 5, home: 'pulsar-timing', metadata: { class: 'pulsar' } };
	return {
		data: extrasolarData('x-5', 'PSR'),
		position: [0, 0, 0],
		extrasolar: {
			id: 5,
			record: record as unknown as ExtrasolarRecord,
			scene: [0, 0, 0],
			tree: null,
			absMag: null,
			point: 5,
			colour: null,
			radiusKm: null,
			teff: null,
			lensRsKm: RS_KM,
			neutronStar: STAR
		}
	};
}

describe('the camera about a neutron star', () => {
	it('frames it at 50 radii', () => {
		expect(extrasolarView(pulsar()).distance).toBeCloseTo(
			kmToScene(NEUTRON_STAR_VIEW_RADII * NEUTRON_STAR_RADIUS_KM),
			15
		);
		expect(NEUTRON_STAR_VIEW_RADII * NEUTRON_STAR_RADIUS_KM).toBe(600);
	});

	it('comes down to just above its surface', () => {
		const body = pulsar();
		expect(cameraRadiusKm(body)).toBe(NEUTRON_STAR_RADIUS_KM);
		expect(discRadiusKm(body)).toBe(NEUTRON_STAR_RADIUS_KM);
		expect(surfaceClearanceKm(body)).toBeCloseTo((CAMERA_LIMIT_RADII - 1) * 12, 12);
		expect(minCameraDistance(body)).toBeCloseTo(kmToScene(CAMERA_LIMIT_RADII * 12), 15);
	});
});

/** A pulsar at home in a Point source row with `columns`. */
function pointPulsar(columns: { name: string; values: number[] }[]): ExtrasolarRecord {
	const record = pointSourceRecord([
		{ name: 'ra', type: 'float64', values: [45] },
		{ name: 'dec', type: 'float64', values: [30] },
		{ name: 'parallax', type: 'float32', values: [10] },
		{ name: 'parallax_error', type: 'float32', values: [0.125] },
		...columns.map((column) => ({ ...column, type: 'float32' as const }))
	]);
	record.metadata.class = 'pulsar';
	return record;
}

describe('the point of a neutron star', () => {
	it('keeps the measured light of its home row', () => {
		const lit = makeStarBody(
			pointPulsar([{ name: 'phot_g_mean_mag', values: [16] }]),
			null
		).extrasolar!;
		expect(lit.neutronStar).toBeDefined();
		expect(lit.tree).not.toBeNull();
		expect(lit.absMag).toBeCloseTo(16 - 5, 2);
		expect(lit.radiusKm).toBeNull();
		expect(hasStarPoint(lit)).toBe(true);
	});

	it('has none with no measured light', () => {
		const dark = makeStarBody(pointPulsar([]), null).extrasolar!;
		expect(dark.tree).toBeNull();
		expect(dark.absMag).toBeNull();
		expect(hasStarPoint(dark)).toBe(false);
		expect(hasStarPoint(pulsar().extrasolar!)).toBe(false);
	});
});

describe('a neutron star in the lens layer', () => {
	const pixel = 1e-3;

	it('draws as a star point at any distance when given', () => {
		const anchor = pulsar().extrasolar!;
		const far = new Vector3(0, 0, kmToScene(1e15));
		expect(nearestHole([anchor], far, [0, 0, 0], pixel)?.hole).toBe(anchor);
	});

	it('leaves its point to the starfield where it has measured light', () => {
		const anchor = { ...pulsar().extrasolar!, absMag: 5 };
		const far = new Vector3(0, 0, kmToScene(1e15));
		expect(nearestHole([anchor], far, [0, 0, 0], pixel)).toBeNull();
		const near = new Vector3(0, 0, kmToScene(1e4));
		expect(nearestHole([anchor], near, [0, 0, 0], pixel)?.hole).toBe(anchor);
	});

	it('hands its light from the point to its surface as it grows', () => {
		const rs = kmToScene(RS_KM);
		const quad = new BlackHoleQuad(rs, null);
		const camera = new PerspectiveCamera(60, 16 / 9, rs * 1e-3, rs * 1e12);
		const surface = new SurfaceModel(NEUTRON_STAR_RADIUS_KM, RS_KM, NEUTRON_STAR_KELVIN);
		quad.setSurface(surface);
		quad.setDisk(null, 2, { uniforms: starUniforms(), focused: true });
		expect(quad.mesh.material.defines).toHaveProperty('BH_SURFACE');
		expect(quad.mesh.material.depthWrite).toBe(true);
		const point = quad.mesh.children.find((child) => 'isPoints' in child) as Points<
			BufferGeometry,
			never
		>;
		const at = (km: number) => {
			camera.position.set(0, 0, kmToScene(km));
			camera.updateMatrixWorld();
			quad.update(camera, 1047);
		};
		at(1e9);
		expect(point.visible).toBe(true);
		expect(point.geometry.getAttribute('mag').getX(0)).toBeCloseTo(surface.absMag, 5);
		const share = () => (quad.mesh.material.uniforms.uSurfaceLight.value as Vector3).z;
		expect(share()).toBe(0);
		at(600);
		expect(point.visible).toBe(false);
		expect(share()).toBe(1);
		quad.setDisk(null, 2, { uniforms: starUniforms(), focused: true, elsewhere: true });
		at(1e9);
		expect(point.visible).toBe(false);
		expect(share()).toBe(0);
		quad.setSurface(null);
		expect(quad.mesh.material.defines).not.toHaveProperty('BH_SURFACE');
	});
});

describe('a near camera', () => {
	it('sees the surface brighter by its blueshift, as it sees the sky', () => {
		const rs = kmToScene(RS_KM);
		const quad = new BlackHoleQuad(rs, null);
		const camera = new PerspectiveCamera(60, 16 / 9, rs * 1e-3, rs * 1e12);
		const surface = new SurfaceModel(NEUTRON_STAR_RADIUS_KM, RS_KM, NEUTRON_STAR_KELVIN);
		quad.setSurface(surface);
		const level = (km: number) => {
			camera.position.set(0, 0, kmToScene(km));
			camera.updateMatrixWorld();
			quad.update(camera, 1047);
			return (quad.mesh.material.uniforms.uSurfaceLight.value as Vector3).x;
		};
		expect(level(1e6)).toBeCloseTo(surface.far.level, 3);
		const near = 2 * NEUTRON_STAR_RADIUS_KM;
		expect(level(near)).toBeCloseTo(surface.seenFrom(near / RS_KM).level, 9);
		expect(level(near)).toBeGreaterThan(1.05 * surface.far.level);
	});
});

describe('the point of a lit neutron star in the lens quad', () => {
	/** The quad's own point for the star 1e7 km off, where the starfield
	 *  holds the star as an exact star or not. */
	function quadPoint(exact: boolean): Points {
		const parent = new Object3D();
		const layer = new BlackHoleLayer(
			parent,
			{ setLens() {}, drawsExact: () => exact, pointUniforms: starUniforms(), glow: null },
			DEFLECTION_FORMAT,
			{ pinExtrasolarFor() {} }
		);
		const anchor = { ...pulsar().extrasolar!, absMag: 5 };
		const rs = kmToScene(RS_KM);
		const camera = new PerspectiveCamera(60, 16 / 9, rs * 1e-3, rs * 1e12);
		camera.position.set(0, 0, kmToScene(1e7));
		camera.updateMatrixWorld();
		layer.update([anchor], anchor, camera, [0, 0, 0], 1047, false, 2);
		return parent.children[0].children.find((child) => 'isPoints' in child) as Points;
	}

	it('draws only where the starfield draws no exact point of the star', () => {
		expect(quadPoint(false).visible).toBe(true);
		expect(quadPoint(true).visible).toBe(false);
	});
});
