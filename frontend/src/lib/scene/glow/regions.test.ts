import { describe, expect, it } from 'vitest';
import {
	Matrix3,
	Matrix4,
	PerspectiveCamera,
	Scene,
	Texture,
	Vector3,
	type Mesh,
	type ShaderMaterial
} from 'three';
import type { EmissionRegions, GlowEmission } from './emission';
import { ViewRays } from './composite';
import {
	BANDS,
	GlowRegions,
	HANDOVER_FAR,
	HANDOVER_NEAR,
	ballSprites,
	glowBands,
	handoverShare,
	gaussianCut
} from './regions';
import { glslFloat } from '#lib/scene/dust/glsl.ts';

const EMISSION = {
	lines: { colour: [0.793347, 0.071671, 0.134982], k_rgb: [0.7954, 1.2237, 1.2237] }
} as GlowEmission;

const ROWS: EmissionRegions = {
	x: new Float32Array([3000, -2000]),
	y: new Float32Array([0, 500]),
	z: new Float32Array([0, -40]),
	sigma: new Float32Array([5, 20]),
	light: new Float32Array([1e3, 4e3])
};

function make() {
	const scene = new Scene();
	const rays = new ViewRays(new Matrix3());
	const regions = new GlowRegions(scene, ballSprites(ROWS), glowBands(EMISSION), rays);
	const mesh = scene.getObjectByName('glow-regions') as Mesh<never, ShaderMaterial>;
	return { scene, regions, mesh, rays };
}

describe('the far H II regions', () => {
	it('draw one sprite a row, after the glow and before every opaque object', () => {
		const { mesh } = make();
		expect((mesh.geometry as { instanceCount: number }).instanceCount).toBe(2);
		expect(mesh.renderOrder).toBe(-1e6 + 1);
		expect(mesh.material.depthTest).toBe(false);
		expect(mesh.material.depthWrite).toBe(false);
		expect(mesh.visible).toBe(false);
	});

	it('turn nest axes into the view’s, so a region the camera looks at is ahead of it', () => {
		const { regions, mesh, rays } = make();
		const camera = new PerspectiveCamera(60, 16 / 9, 0.1, 10);
		camera.lookAt(1, 0, 0);
		camera.updateMatrixWorld();
		rays.set(camera, new Matrix4());
		const columns = {
			map: new Texture(),
			origin: [0, 0, 0] as [number, number, number],
			sun: new Texture()
		};
		regions.show([0, 0, 0], columns, 1, 1, 1e-3);
		const toView = mesh.material.uniforms.uNestToView.value as Matrix3;
		const ahead = new Vector3(3000, 0, 0).applyMatrix3(toView);
		expect(ahead.z).toBeCloseTo(-3000, 6);
		expect(Math.hypot(ahead.x, ahead.y)).toBeLessThan(1e-6);
		expect(mesh.visible).toBe(true);
	});

	it('put a region where the camera’s projection puts it, through the rays’ lens', () => {
		const { regions, mesh, rays } = make();
		const camera = new PerspectiveCamera(50, 16 / 9, 0.1, 1e5);
		camera.setViewOffset(1600, 900, 120, -40, 1600, 900);
		camera.position.set(0, 0, 0);
		camera.lookAt(1, 0.2, -0.1);
		camera.updateMatrixWorld();
		rays.set(camera, new Matrix4());
		regions.show(
			[0, 0, 0],
			{ map: new Texture(), origin: [0, 0, 0], sun: new Texture() },
			1,
			1,
			1e-3
		);
		const u = mesh.material.uniforms;
		const region = new Vector3(3000, 400, -200);
		const v = region.clone().applyMatrix3(u.uNestToView.value as Matrix3);
		const lens = u.uLens.value as { x: number; y: number; z: number; w: number };
		// As the vertex shader: (v.xy / -v.z) / uLens.xy - uLens.zw.
		const at = [v.x / -v.z / lens.x - lens.z, v.y / -v.z / lens.y - lens.w];
		const seen = region.clone().project(camera);
		expect(at[0]).toBeCloseTo(seen.x, 9);
		expect(at[1]).toBeCloseTo(seen.y, 9);
		expect(mesh.material.vertexShader).toContain('(v.xy / -v.z) / uLens.xy - uLens.zw');
	});

	it('take the dust’s column map and its origin, and hide with no share', () => {
		const { regions, mesh } = make();
		const map = new Texture();
		regions.show([1, 2, 3], { map, origin: [4, 5, 6], sun: map }, 2, 0.5, 1e-3);
		const u = mesh.material.uniforms;
		expect(u.uColumns.value).toBe(map);
		expect((u.uColumnOrigin.value as Vector3).toArray()).toEqual([4, 5, 6]);
		expect((u.uCamera.value as Vector3).toArray()).toEqual([1, 2, 3]);
		expect(u.uShare.value).toBe(0.5);
		regions.show([1, 2, 3], { map, origin: [4, 5, 6], sun: map }, 2, 0, 1e-3);
		expect(mesh.visible).toBe(false);
	});

	it('dim each band at its K and keep its light whatever its size on screen', () => {
		const { mesh } = make();
		const text = mesh.material.vertexShader;
		const depth = mesh.material.uniforms.uDepth.value as { toArray(): number[] };
		expect(depth.toArray()[0]).toBeCloseTo(0.4 * Math.LN10 * 0.7954, 6);
		expect(depth.toArray()[3]).toBe(0);
		expect(text).toContain('weight * exp(-column * uDepth)');
		expect(text).toContain('max(sqrt(mean + spread), uPixel)');
		expect(text).toContain('max(sqrt(max(mean - spread, 0.0)), uPixel)');
		expect(text).toContain('smoothstep(1.0, 3.0, d / sigma)');
		// Far off the axis the projection's derivative streaks it across the view.
		expect(text).toContain('smoothstep(0.1, 0.2, slant)');
	});

	it('take a ball as three axes of its sigma, its light in every band', () => {
		const { axes, at, weights } = ballSprites(ROWS);
		expect([...at.subarray(3, 6)]).toEqual([-2000, 500, -40]);
		expect([...axes.subarray(9, 18)]).toEqual([20, 0, 0, 0, 20, 0, 0, 0, 20]);
		expect([...weights.subarray(BANDS, 2 * BANDS)]).toEqual([4e3, 4e3, 4e3, 4e3]);
	});

	it('take the glow’s lines as one band a channel', () => {
		const bands = glowBands(EMISSION);
		expect(bands.colour).toEqual([
			[0.793347, 0, 0],
			[0, 0.071671, 0],
			[0, 0, 0.134982]
		]);
		expect(bands.k).toEqual([0.7954, 1.2237, 1.2237]);
	});

	it('read the Sun’s columns only for a band that holds the Sun’s dust', () => {
		const { regions, mesh } = make();
		expect(mesh.material.vertexShader).not.toContain('uSunColumns');
		const observed = { ...glowBands(EMISSION), observed: [false, true, false] };
		regions.setBands(observed);
		expect(mesh.material.vertexShader).toContain(
			'column -= uObserved * dustColumn(uSunColumns, vec3(0.0), p + uCamera)'
		);
		const flags = mesh.material.uniforms.uObserved.value as { toArray(): number[] };
		expect(flags.toArray()).toEqual([0, 1, 0, 0]);
	});

	it('place a set by its frame and its origin from the camera, taken in float64', () => {
		const { regions, mesh } = make();
		const frame = new Matrix3().set(0, -2, 0, 2, 0, 0, 0, 0, 2);
		const far = 1234.5678901;
		regions.place(frame, [far, 20, 30]);
		const map = new Texture();
		regions.show([far - 0.001, 2, 3], { map, origin: [0, 0, 0], sun: map }, 1, 1, 1e-3);
		const u = mesh.material.uniforms;
		expect((u.uFrame.value as Matrix3).equals(frame)).toBe(true);
		const [x, y, z] = (u.uOrigin.value as Vector3).toArray();
		// A float32 at 1234 pc rounds to 1e-4 pc; this keeps 1e-12.
		expect(x).toBeCloseTo(0.001, 12);
		expect([y, z]).toEqual([18, 27]);
		expect(mesh.material.vertexShader).toContain('uOrigin + uFrame * region');
		expect(mesh.material.vertexShader).toContain('v = uNestToView * p;');
		expect(mesh.material.vertexShader).toContain('dustColumn(uColumns, uColumnOrigin, p + uCamera');
	});

	it('fade a Gaussian wide on the view off its axis, where its projection streaks', () => {
		const { mesh } = make();
		expect(mesh.material.vertexShader).toContain('1.0 - smoothstep(0.1, 0.25, stretch)');
	});

	it('hand a sprite over between its near and far scale, as the shader does', () => {
		expect(handoverShare(1000, 0)).toBe(1);
		expect(handoverShare(HANDOVER_FAR * 2, 2)).toBe(1);
		expect(handoverShare(HANDOVER_NEAR * 2, 2)).toBe(0);
		expect(handoverShare(((HANDOVER_NEAR + HANDOVER_FAR) / 2) * 2, 2)).toBeCloseTo(0.5, 12);
		const { mesh } = make();
		expect(mesh.material.vertexShader).toContain(
			`smoothstep(${glslFloat(HANDOVER_NEAR)} * handover, ${glslFloat(HANDOVER_FAR)} * handover, d)`
		);
	});

	it('take a new set of sprites in place of the old', () => {
		const { regions, mesh } = make();
		const one = {
			at: new Float32Array(3),
			axes: new Float32Array(9),
			weights: new Float32Array(BANDS)
		};
		regions.set(one);
		const geometry = mesh.geometry as unknown as { instanceCount: number };
		expect(geometry.instanceCount).toBe(1);
		regions.set({
			at: new Float32Array(0),
			axes: new Float32Array(0),
			weights: new Float32Array(0)
		});
		regions.show(
			[0, 0, 0],
			{ map: new Texture(), origin: [0, 0, 0], sun: new Texture() },
			1,
			1,
			1e-3
		);
		expect(mesh.visible).toBe(false);
	});

	it('share one buffer of axes, and draw a sprite with no size as a point', () => {
		const { mesh } = make();
		const geometry = mesh.geometry as unknown as {
			getAttribute(name: string): { data: unknown; offset: number };
		};
		const [a, b, c] = ['axisA', 'axisB', 'axisC'].map((n) => geometry.getAttribute(n));
		expect(b.data).toBe(a.data);
		expect(c.data).toBe(a.data);
		expect([a.offset, b.offset, c.offset]).toEqual([0, 3, 6]);
		expect(mesh.material.vertexShader).toContain('length(c)), 1e-9)');
	});

	it('keep the light of a sprite per solid angle, on the view axis and off it', () => {
		// The vertex shader's peak, summed over the view plane by the solid
		// angle of each patch: cos³ of its angle off the axis per unit area.
		const total = (v: [number, number, number], sigma: number): number => {
			const iz = 1 / -v[2];
			const [ux, uy] = [v[0] * iz, v[1] * iz];
			const axes = [
				[sigma, 0, 0],
				[0, sigma, 0],
				[0, 0, sigma]
			].map(([x, y, z]) => [(x + ux * z) * iz, (y + uy * z) * iz]);
			const sxx = axes.reduce((t, p) => t + p[0] * p[0], 0);
			const sxy = axes.reduce((t, p) => t + p[0] * p[1], 0);
			const syy = axes.reduce((t, p) => t + p[1] * p[1], 0);
			const d = Math.hypot(...v);
			const slant = -v[2] / d;
			const det = sxx * syy - sxy * sxy;
			const peak = 1 / (2 * Math.PI * Math.sqrt(det) * slant ** 3);
			const step = Math.sqrt(Math.max(sxx, syy)) / 40;
			let sum = 0;
			for (let i = -200; i <= 200; i++) {
				for (let j = -200; j <= 200; j++) {
					const [dx, dy] = [i * step, j * step];
					const r2 = (syy * dx * dx - 2 * sxy * dx * dy + sxx * dy * dy) / det;
					const cos = 1 / Math.hypot(ux + dx, uy + dy, 1);
					sum += peak * Math.exp(-0.5 * r2) * cos ** 3 * step * step;
				}
			}
			return sum;
		};
		expect(total([0, 0, -1000], 20)).toBeCloseTo(1, 2);
		const off = (40 * Math.PI) / 180;
		expect(total([1000 * Math.sin(off), 0, -1000 * Math.cos(off)], 20)).toBeCloseTo(1, 2);
	});

	it('end a Gaussian where its light falls under a display step, with no rim, and keep its light', () => {
		// The cut Gaussian over the plane, in sigma: its light times 1 / kept.
		const light = (peak: number): number => {
			const { extent, edge, kept } = gaussianCut(peak);
			let sum = 0;
			const step = extent / 400;
			for (let r = step / 2; r < extent; r += step) {
				sum += (Math.exp(-0.5 * r * r) - edge) * 2 * Math.PI * r * step;
			}
			return sum / kept / (2 * Math.PI);
		};
		for (const peak of [1e-6, 0.01, 1, 100, 1e9]) expect(light(peak)).toBeCloseTo(1, 4);
		// A bright one reaches past 3 sigma, a faint one stops short of it.
		const bright = gaussianCut(100);
		expect(bright.extent).toBeGreaterThan(4.5);
		expect(100 * bright.edge).toBeCloseTo(1 / 1024, 9);
		expect(gaussianCut(1e-6).extent).toBe(2);
		expect(gaussianCut(1e30).extent).toBe(6);
		const { mesh } = make();
		expect(mesh.material.fragmentShader).toContain('exp(-0.5 * dot(vAt, vAt)) - vEdge');
	});

	it('leave the scene when disposed', () => {
		const { scene, regions } = make();
		regions.dispose();
		expect(scene.getObjectByName('glow-regions')).toBeUndefined();
	});
});
