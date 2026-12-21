import { MathUtils, Mesh, PerspectiveCamera, Vector3 } from 'three';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { kmToScene, sceneToKm } from '#lib/math/units.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { groundInView } from './ground-in-view';

const drawn = vi.hoisted(() => ({ radialKm: null as number | null }));
vi.mock('#lib/scene/position/rendered-surface.ts', () => ({
	renderedSurfaceRadialKm: () => drawn.radialKm
}));

const RADIUS_KM = 3396;

function body(terrainWindow: object | null = null): BodyObjects {
	return {
		mesh: new Mesh(),
		radiusScene: kmToScene(RADIUS_KM),
		terrainWindow,
		body: { data: { id: 'naif-499', radiusKm: RADIUS_KM } }
	} as unknown as BodyObjects;
}

/** The ground in view of a 16:9 lens of 60°, over the north pole. Angles in degrees:
 *  `pitch` is 0 along the ground and −90 straight down. */
function look(bo: BodyObjects, altitudeKm: number, pitch: number, roll = 0) {
	const camera = new PerspectiveCamera(60, 16 / 9);
	camera.position.set(0, kmToScene(RADIUS_KM + altitudeKm), 0);
	camera.rotation.set(MathUtils.degToRad(pitch), 0, MathUtils.degToRad(roll), 'XYZ');
	const { over, range } = groundInView(bo, camera)!;
	return {
		over: over.clone(),
		rangeKm: sceneToKm(range),
		awayKm: over.angleTo(new Vector3(0, 1, 0)) * RADIUS_KM
	};
}

describe('groundInView', () => {
	afterEach(() => {
		drawn.radialKm = null;
	});

	it('is the point under the camera while that is in the frame', () => {
		const { awayKm, rangeKm } = look(body(), 100, -70);
		expect(awayKm).toBeCloseTo(0);
		expect(rangeKm).toBeCloseTo(100);
	});

	it('is at the lower edge of the frame on a view along the ground', () => {
		const { over, rangeKm } = look(body(), 100, -20);
		// The lower edge is 50° under the horizontal.
		expect(rangeKm).toBeGreaterThan(100 / Math.sin(MathUtils.degToRad(50)));
		expect(rangeKm).toBeLessThan(135);
		expect(over.x).toBeCloseTo(0);
		expect(over.z).toBeLessThan(0);
	});

	it('does not jump to a corner of the frame as the camera rolls', () => {
		const level = look(body(), 400, 0);
		for (const roll of [-1, 1]) {
			const rolled = look(body(), 400, 0, roll);
			expect(rolled.over.angleTo(level.over) * RADIUS_KM).toBeLessThan(40);
			expect(rolled.rangeKm).toBeCloseTo(level.rangeKm, -1);
		}
	});

	it('finds the ground at the lower edge of a view up from the horizontal', () => {
		expect(look(body(), 100, 8, 1).awayKm).toBeGreaterThan(100);
	});

	it('is the point under the camera where the frame has no ground', () => {
		expect(look(body(), 100, 60)).toMatchObject({ awayKm: 0 });
	});

	it('measures from the drawn ground once the camera is near it', () => {
		drawn.radialKm = RADIUS_KM + 7;
		expect(look(body({}), 9, -12).rangeKm).toBeCloseTo(2 / Math.sin(MathUtils.degToRad(42)), 1);
		// In a basin the camera is under the datum.
		drawn.radialKm = RADIUS_KM - 4;
		expect(look(body({}), -2, -12).rangeKm).toBeCloseTo(2 / Math.sin(MathUtils.degToRad(42)), 1);
	});
});
