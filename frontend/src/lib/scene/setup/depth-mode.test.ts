import { afterEach, describe, expect, it } from 'vitest';
import { Matrix4, Vector3, WebGLCoordinateSystem, type Camera } from 'three';
import { ndcZVisible, setReversedDepth } from './depth-mode';

const NEAR = 6.7e-11;
const FAR = 2.06e12;

/** A camera at the origin looking down -z, as three projects it. */
function camera(reversed: boolean, near = NEAR, far = FAR): Camera {
	const projectionMatrix = new Matrix4().makePerspective(
		-near,
		near,
		near,
		-near,
		near,
		far,
		WebGLCoordinateSystem,
		reversed
	);
	return { projectionMatrix } as unknown as Camera;
}

/** The NDC z of a point `ahead` scene units in front of the camera (negative:
 *  behind it). */
const ndcZ = (cam: Camera, ahead: number) =>
	new Vector3(0, 0, -ahead).applyMatrix4(cam.projectionMatrix).z;

describe('ndcZVisible', () => {
	afterEach(() => setReversedDepth(false));

	it('under reversed-Z, draws a point past the far plane, as it draws on that plane', () => {
		setReversedDepth(true);
		const cam = camera(true);
		for (const ahead of [1, FAR / 2, 10 * FAR, 1e4 * FAR]) {
			expect(ndcZVisible(ndcZ(cam, ahead), cam)).toBe(true);
		}
	});

	it('under reversed-Z, draws nothing behind the camera, however far', () => {
		setReversedDepth(true);
		const cam = camera(true);
		for (const ahead of [-1, -FAR / 2, -10 * FAR, -1e4 * FAR]) {
			expect(ndcZVisible(ndcZ(cam, ahead), cam)).toBe(false);
		}
	});

	it('with a plain depth range, ends at the far plane', () => {
		const cam = camera(false, 0.1, 1000);
		expect(ndcZVisible(ndcZ(cam, 500), cam)).toBe(true);
		expect(ndcZVisible(ndcZ(cam, 10_000), cam)).toBe(false);
		expect(ndcZVisible(ndcZ(cam, -500), cam)).toBe(false);
	});
});
