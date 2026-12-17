import { PerspectiveCamera, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { lensVertexShader, StarLensing, type NodeLensing, type StarLens } from './lens';
import { makeStarMaterial, starUniforms, starVertexShader } from './material';

/** A camera at the origin that looks down −z, 1 mrad a pixel. */
function camera(): PerspectiveCamera {
	const cam = new PerspectiveCamera(60, 1, 0.1, 10);
	cam.updateMatrixWorld();
	return cam;
}
const HEIGHT = (60 * Math.PI) / 180 / 1e-3;

function lensAt(radii: number, secondImages = true): StarLens {
	return { position: new Vector3(0, 0, -radii), rsScene: 1, secondImages, id: null };
}

describe('the lensed star shader', () => {
	it('leaves the plain material as it was', () => {
		const material = makeStarMaterial(starUniforms());
		expect(material.vertexShader).toBe(starVertexShader());
		expect(material.vertexShader).not.toContain('uLens');
		expect(material.customProgramCacheKey()).toBe(material.onBeforeCompile.toString());
	});

	it('patches the draw shader and the pick shader, each image its own text', () => {
		for (const pick of [false, true]) {
			const plain = starVertexShader(pick);
			const primary = lensVertexShader(plain, 'primary');
			const secondary = lensVertexShader(plain, 'secondary');
			expect(primary).toContain('bhStarImages(');
			expect(primary).toContain('vColour = lensLight.rgb * uTint');
			expect(primary).not.toContain('mv.z < 0.0)');
			expect(secondary).not.toBe(primary);
			expect(lensVertexShader(plain, 'primary', true)).toContain('uLensProbe == 1');
		}
	});

	it('refuses a shader it does not know', () => {
		expect(() => lensVertexShader('void main() {}', 'primary')).toThrow(/star lens/);
	});
});

describe('the lens on the star nodes', () => {
	const how: NodeLensing = { lensed: false, second: false, reach: 0 };

	it('is off where the Einstein angle is under a quarter of a pixel', () => {
		const lensing = new StarLensing();
		// 2u = (0.25 mrad)² at r = 3.2e7.
		expect(lensing.frame(lensAt(4e7), camera(), HEIGHT, 1)).toBe(false);
		expect(lensing.frame(lensAt(2e7), camera(), HEIGHT, 1)).toBe(true);
	});

	it('takes the nodes behind the hole inside the cone of a 0.25 px shift', () => {
		const lensing = new StarLensing();
		lensing.frame(lensAt(1e6), camera(), HEIGHT, 1);
		// The cone: 2u / shift − shift = 7.75 mrad.
		const at = (angle: number, distance: number) =>
			new Vector3(Math.sin(angle), 0, -Math.cos(angle)).multiplyScalar(distance);
		expect(lensing.node(at(0.006, 1e9), 1, how).lensed).toBe(true);
		expect(lensing.node(at(0.009, 1e9), 1, how).lensed).toBe(false);
		// Its sphere reaches into the cone.
		expect(lensing.node(at(0.009, 1e9), 3e6, how).lensed).toBe(true);
		// In front of the hole.
		expect(lensing.node(at(0.001, 1e5), 1, how).lensed).toBe(false);
		// The camera is inside it.
		expect(lensing.node(at(2, 10), 1e9, how).lensed).toBe(true);
	});

	it('draws the second images within six Einstein angles, when asked', () => {
		const lensing = new StarLensing();
		lensing.frame(lensAt(100), camera(), HEIGHT, 1);
		const ring = Math.sqrt(2 / 100);
		const at = (angle: number) =>
			new Vector3(Math.sin(angle), 0, -Math.cos(angle)).multiplyScalar(1e9);
		expect(lensing.node(at(5 * ring), 1, how).second).toBe(true);
		expect(lensing.node(at(7 * ring), 1, how).second).toBe(false);
		expect(how.lensed).toBe(true);
		lensing.frame(lensAt(100, false), camera(), HEIGHT, 1);
		expect(lensing.node(at(ring), 1, how).second).toBe(false);
	});

	it('draws no second image while the hole is out of the view', () => {
		const lensing = new StarLensing();
		const around = new Vector3(0, 0, 1e9);
		// The view's corner is 39° off its axis, the cone of the second images 49°.
		const seen = (angle: number): boolean => {
			const lens = lensAt(100);
			lens.position.set(Math.sin(angle), 0, -Math.cos(angle)).multiplyScalar(100);
			lensing.frame(lens, camera(), HEIGHT, 1);
			// The camera is inside the node.
			return lensing.node(around, 2e9, how).second;
		};
		expect(seen(0)).toBe(true);
		expect(seen(1.4)).toBe(true);
		expect(seen(1.7)).toBe(false);
		expect(seen(Math.PI)).toBe(false);
	});

	it('lenses the whole sky near the hole, with no bound on the shift', () => {
		const lensing = new StarLensing();
		lensing.frame(lensAt(10), camera(), HEIGHT, 1);
		expect(lensing.node(new Vector3(0, 0, 1e9), 1, how)).toMatchObject({
			lensed: true,
			reach: Infinity
		});
		expect(lensing.uniforms.uLensShift.value).toBeCloseTo(1 / Math.sqrt(0.9), 6);
		expect(lensing.uniforms.uLensSetting.value.x).toBe(1);
		expect(lensing.uniforms.uLensTable.value).not.toBeNull();
	});

	it('uses the point lens alone while the shadow is under a quarter of a pixel', () => {
		const lensing = new StarLensing();
		lensing.frame(lensAt(1e5), camera(), HEIGHT, 1);
		expect(lensing.uniforms.uLensSetting.value.x).toBe(0);
		expect(lensing.uniforms.uLensTable.value).toBeNull();
		expect(lensing.uniforms.uLensHole.value.z).toBeCloseTo(-1, 12);
	});
});
