import { afterEach, describe, expect, it } from 'vitest';
import { Matrix4, Vector3, WebGLCoordinateSystem, type Camera } from 'three';
import { projectVisible, setReversedDepth } from './depth-mode';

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
	return { projectionMatrix, matrixWorldInverse: new Matrix4() } as unknown as Camera;
}

/** Whether a point `ahead` scene units in front of the camera (negative:
 *  behind it) draws. */
const draws = (cam: Camera, ahead: number) => projectVisible(new Vector3(0, 0, -ahead), cam);

describe('projectVisible', () => {
	afterEach(() => setReversedDepth(false));

	it('under reversed-Z, draws a point past the far plane, as it draws on that plane', () => {
		setReversedDepth(true);
		const cam = camera(true);
		for (const ahead of [1, FAR / 2, 10 * FAR, 1e4 * FAR]) {
			expect(draws(cam, ahead)).toBe(true);
		}
	});

	it('under reversed-Z, draws nothing behind the camera, however far', () => {
		setReversedDepth(true);
		const cam = camera(true);
		for (const ahead of [-1, -FAR / 2, -10 * FAR, -1e4 * FAR]) {
			expect(draws(cam, ahead)).toBe(false);
		}
	});

	it("under reversed-Z, draws a point ahead before the first render reverses the camera's matrix", () => {
		setReversedDepth(true);
		const cam = camera(false);
		expect(draws(cam, 1e6)).toBe(true);
		expect(draws(cam, -1e6)).toBe(false);
	});

	it('with a plain depth range, ends at the far plane', () => {
		const cam = camera(false, 0.1, 1000);
		expect(draws(cam, 500)).toBe(true);
		expect(draws(cam, 10_000)).toBe(false);
		expect(draws(cam, -500)).toBe(false);
	});

	it("with the log-depth fallback's far plane, draws nothing behind the camera", () => {
		const cam = camera(false);
		expect(draws(cam, 1e10)).toBe(true);
		expect(draws(cam, -1e10)).toBe(false);
	});
});
