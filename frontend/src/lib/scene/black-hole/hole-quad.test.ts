import { type Mesh, PerspectiveCamera, type ShaderMaterial } from 'three';
import { describe, expect, it, vi } from 'vitest';
import type { DrawnSky } from './background.ts';
import { shadowAngle } from './geodesic.ts';
import { BlackHoleQuad, skyPastView, viewEdgeAngle } from './hole-quad.ts';

/** 1 mrad a pixel at the view's centre, nearly. */
const HEIGHT = 1047;
const RS = 1e-6;

function setup() {
	const quad = new BlackHoleQuad(RS, null);
	const camera = new PerspectiveCamera(60, 16 / 9, RS * 1e-3, RS * 1e9);
	const at = (r: number) => {
		camera.position.set(0, 0, r * RS);
		camera.updateMatrixWorld();
	};
	const drawn: DrawnSky = {
		renderOrder: -5,
		uniforms: { uTest: { value: 1 } },
		glsl: 'vec3 bhBackground(vec3 dir, float shift) { return dir; }'
	};
	const skies = () =>
		quad.mesh.children.filter(
			(child) => 'BH_SKY' in ((child as Mesh).material as ShaderMaterial).defines!
		);
	/** A frame as the scene runs it: the quad, then the sky's own update, then the sky. */
	const frame = (sky: ((past: number) => DrawnSky | null) | null) => {
		const reach = quad.update(camera, HEIGHT);
		quad.updateSky(camera, HEIGHT, sky && { lensed: sky });
		return reach;
	};
	return { quad, camera, at, drawn, skies, frame };
}

describe('the lensed image of a drawn sky', () => {
	it('is not asked for while the lens moves the sky over less than a pixel', () => {
		const { at, drawn, skies, frame } = setup();
		const sky = vi.fn(() => drawn);
		// A shift of 0.25 px at 2 / (r · 0.25 px): a pixel from the hole at 8e6.
		at(1.6e7);
		frame(sky);
		expect(sky).not.toHaveBeenCalled();
		expect(skies()).toHaveLength(0);
		at(4e6);
		frame(sky);
		expect(sky).toHaveBeenCalledOnce();
		expect(skies()).toHaveLength(1);
	});

	it('draws at the sky’s own place in the frame, with no depth and no blending', () => {
		const { at, drawn, skies, frame } = setup();
		at(1e4);
		frame(() => drawn);
		const [sky] = skies() as Mesh<never, ShaderMaterial>[];
		expect(sky.renderOrder).toBe(-5);
		expect(sky.material.depthTest).toBe(false);
		expect(sky.material.depthWrite).toBe(false);
		expect(sky.material.transparent).toBe(false);
		expect(sky.material.uniforms.uTest).toBe(drawn.uniforms.uTest);
		expect(sky.material.fragmentShader).toContain(drawn.glsl);
	});

	it('has a box of its own: where the lens moves the sky, not the shadow’s', () => {
		const { quad, at, drawn, skies, frame } = setup();
		at(1e5);
		const shadow = frame(() => drawn);
		const [sky] = skies() as Mesh[];
		const pixel = (60 * Math.PI) / 180 / HEIGHT;
		const reach = 2 * Math.atan(1 / (1e5 * 0.25 * pixel));
		expect(sky.matrixWorld.elements[0]).toBeCloseTo(1e5 * RS * Math.tan(reach), 12);
		expect(reach).toBeGreaterThan(10 * shadow);
		expect(sky.material).toHaveProperty('uniforms.uFull.value', 0);
		expect(quad.mesh.material.uniforms.uFull.value).toBe(0);
		// Near the hole it is the whole screen while the shadow's quad is not.
		at(1000);
		frame(() => drawn);
		expect(sky.material).toHaveProperty('uniforms.uFull.value', 1);
		expect(quad.mesh.material.uniforms.uFull.value).toBe(0);
	});

	it('hides with no sky and comes back with no new program', () => {
		const { at, drawn, skies, frame } = setup();
		at(1e4);
		frame(() => drawn);
		const [sky] = skies() as Mesh[];
		const material = sky.material;
		frame(() => null);
		expect(sky.visible).toBe(false);
		frame(null);
		expect(sky.visible).toBe(false);
		frame(() => drawn);
		expect(sky.visible).toBe(true);
		expect(skies()).toEqual([sky]);
		expect(sky.material).toBe(material);
	});

	it('takes the sky after the sky’s own update: one freed in it never draws', () => {
		const { quad, camera, at, drawn, skies } = setup();
		at(1e4);
		let live: DrawnSky | null = drawn;
		const sky = vi.fn(() => live);
		quad.update(camera, HEIGHT);
		quad.updateSky(camera, HEIGHT, { lensed: sky });
		const [pass] = skies() as Mesh[];
		// The next frame: the quad fits, then the sky's update frees what it drew with.
		quad.update(camera, HEIGHT);
		expect(sky).toHaveBeenCalledOnce();
		live = null;
		quad.updateSky(camera, HEIGHT, { lensed: sky });
		expect(pass.visible).toBe(false);
	});

	it('keeps its program for another sky of the same source, on that sky’s uniforms', () => {
		const { at, drawn, skies, frame } = setup();
		at(1e4);
		frame(() => drawn);
		const [first] = skies() as Mesh<never, ShaderMaterial>[];
		const { material } = first;
		const held = material.uniforms;
		const freed = vi.fn();
		material.addEventListener('dispose', freed);
		const next = { ...drawn, renderOrder: -7, uniforms: { uTest: { value: 2 } } };
		frame(() => next);
		expect(freed).not.toHaveBeenCalled();
		expect(skies()).toEqual([first]);
		expect(first.material).toBe(material);
		// Three uploads from the object the program was made with.
		expect(material.uniforms).toBe(held);
		expect(material.uniforms.uTest).toBe(next.uniforms.uTest);
		expect(first.renderOrder).toBe(-7);
	});

	it('builds a new program for a sky of another source, and frees the old one', () => {
		const { at, drawn, skies, frame } = setup();
		at(1e4);
		frame(() => drawn);
		const [first] = skies() as Mesh<never, ShaderMaterial>[];
		const freed = vi.fn();
		first.material.addEventListener('dispose', freed);
		frame(() => ({ ...drawn, glsl: `${drawn.glsl}\n` }));
		expect(freed).toHaveBeenCalledOnce();
		expect(skies()).toHaveLength(1);
		expect(skies()[0]).not.toBe(first);
	});

	it('leaves the quad’s own draw as it is with no sky', () => {
		const plain = setup();
		const lensed = setup();
		plain.at(1e4);
		lensed.at(1e4);
		const before = plain.quad.update(plain.camera, HEIGHT);
		const after = lensed.frame(() => lensed.drawn);
		expect(after).toBe(before);
		expect(lensed.quad.mesh.material.fragmentShader).toBe(plain.quad.mesh.material.fragmentShader);
		expect(lensed.quad.mesh.material.transparent).toBe(true);
		expect(lensed.quad.mesh.scale.toArray()).toEqual(plain.quad.mesh.scale.toArray());
	});
});

describe('the sky past the view’s edge', () => {
	const PIXEL = 1e-3;
	/** The hole at the centre of a 60° view. */
	const CENTRED = Math.PI / 6;

	it('is none for a far hole: the pixel next to it bends by 2 / (r · pixel)', () => {
		// On the view's edge: the bend, less the pixel that the ray is from the hole.
		expect(skyPastView(5e5, 0, PIXEL)).toBeCloseTo(4e-3 - PIXEL, 4);
		expect(skyPastView(5e5, CENTRED, PIXEL)).toBeLessThan(-0.5);
		expect(skyPastView(8e6, CENTRED, PIXEL)).toBeLessThan(-0.5);
	});

	it('starts a few thousand radii from a hole in the middle of the view', () => {
		// The ray a pixel from the hole passes it at r · pixel radii: it bends
		// by the 30° to the view's edge at about 5.
		expect(skyPastView(1e4, CENTRED, PIXEL)).toBeLessThan(0);
		expect(skyPastView(6000, CENTRED, PIXEL)).toBeLessThan(0);
		expect(skyPastView(4000, CENTRED, PIXEL)).toBeGreaterThan(0);
	});

	it('starts farther out for a hole near the view’s edge', () => {
		expect(skyPastView(1e4, 0.1, PIXEL)).toBeGreaterThan(0);
		expect(skyPastView(1e4, 0.3, PIXEL)).toBeLessThan(0);
	});

	it('is all of the sky once the shadow is a pixel', () => {
		expect(shadowAngle(2000)).toBeGreaterThan(PIXEL);
		expect(skyPastView(2000, CENTRED, PIXEL)).toBe(Infinity);
		expect(skyPastView(1.01, CENTRED, PIXEL)).toBe(Infinity);
		expect(shadowAngle(3000)).toBeLessThan(PIXEL);
		expect(skyPastView(3000, CENTRED, PIXEL)).toBeLessThan(Infinity);
	});

	it('is the bend of the view’s nearest ray for a hole out of view', () => {
		// 0.2 rad outside: the ray a pixel inside the edge bends by cot(ψ / 2) / r.
		const bend = (r: number) => 1 / Math.tan(0.1005) / r;
		expect(skyPastView(1e4, -0.2, PIXEL)).toBeCloseTo(bend(1e4) - PIXEL, 5);
		expect(skyPastView(1e4, -0.2, PIXEL)).toBeLessThan(0);
		expect(skyPastView(100, -0.2, PIXEL)).toBeGreaterThan(0.09);
		// Behind the camera at the horizon, the view looks at the sky's small disc.
		expect(skyPastView(1.01, -2, PIXEL)).toBeGreaterThan(1);
	});

	it('reaches the glow through the quad, with the hole’s place on the view', () => {
		const { camera, at, frame } = setup();
		const past: number[] = [];
		const sky = (value: number) => (past.push(value), null);
		const pixel = (60 * Math.PI) / 180 / HEIGHT;
		for (const r of [5e5, 4000, 1000]) {
			at(r);
			frame(sky);
		}
		expect(past[0]).toBeCloseTo(skyPastView(5e5, CENTRED, pixel), 9);
		expect(past[0]).toBeLessThan(0);
		expect(past[1]).toBeGreaterThan(0);
		expect(past[2]).toBe(Infinity);
		// The same hole, a degree inside the view's top edge.
		at(5e4);
		camera.rotation.x = -(29 * Math.PI) / 180;
		camera.updateMatrixWorld();
		frame(sky);
		expect(past[3]).toBeCloseTo(skyPastView(5e4, Math.PI / 180, pixel), 9);
		expect(past[3]).toBeGreaterThan(0);
	});
});

describe('the angle to the view’s edge', () => {
	const camera = new PerspectiveCamera(60, 16 / 9, 0.1, 10);
	const TOP = Math.tan(Math.PI / 6);
	const RIGHT = (TOP * 16) / 9;
	const unit = (x: number, y: number, z: number) => {
		const k = 1 / Math.hypot(x, y, z);
		return [x * k, y * k, z * k] as const;
	};

	it('is to the nearest side of the view, in the view', () => {
		expect(viewEdgeAngle(0, 0, -1, camera)).toBeCloseTo(Math.PI / 6, 12);
		expect(viewEdgeAngle(...unit(0, TOP, -1), camera)).toBeCloseTo(0, 12);
		expect(viewEdgeAngle(...unit(RIGHT - 0.01, 0, -1), camera)).toBeCloseTo(
			Math.atan(RIGHT) - Math.atan(RIGHT - 0.01),
			12
		);
	});

	it('is under 0 out of view: to the side, or to the corner past both', () => {
		expect(viewEdgeAngle(...unit(0, Math.tan(Math.PI / 4), -1), camera)).toBeCloseTo(
			-Math.PI / 12,
			12
		);
		expect(viewEdgeAngle(1, 0, 0, camera)).toBeCloseTo(Math.atan(RIGHT) - Math.PI / 2, 12);
		// Behind the camera: the corners are the nearest of the view.
		expect(viewEdgeAngle(0, 0, 1, camera)).toBeCloseTo(
			Math.atan(Math.hypot(RIGHT, TOP)) - Math.PI,
			12
		);
		const corner = unit(RIGHT, TOP, -1);
		const past = unit(RIGHT * 3, TOP * 3, -1);
		const gap = Math.acos(corner[0] * past[0] + corner[1] * past[1] + corner[2] * past[2]);
		expect(viewEdgeAngle(...past, camera)).toBeCloseTo(-gap, 9);
	});
});
