import { describe, expect, it } from 'vitest';
import { DataUtils } from 'three';
import { K_RGB, MAG_LN } from '#lib/scene/dust/extinction.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { glslVec3 } from '#lib/scene/dust/glsl.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import {
	CLOUD_LAYERS,
	applyCloudDust,
	checkCloudMaps,
	cloudDustUniforms,
	cloudCorners,
	cloudLightGlsl,
	cloudOf,
	cloudPlanes,
	halfCloud,
	type CloudMapEntry,
	type CloudTextures
} from './cloud-maps';

const ENTRY: CloudMapEntry = {
	path: 'lmc.bin.gz',
	bytes: 1,
	texture: 6,
	size: 2,
	half_kpc: 12,
	frame: [
		[7.5748, -41.0121, -26.829],
		[0.819, -0.211, 0.533],
		[-0.565, -0.139, 0.813],
		[-0.0976, -0.9676, -0.2328]
	],
	outside_diffuse_share: 0.0004,
	layers: CLOUD_LAYERS,
	foreground_a0: 0.2
};

/** A map of `size` whose texels all hold `layers`, but texel 0 of layer 0
 *  channel 0, which holds `first`. */
function texels(size: number, layers: number[][], first = layers[0][0]): Uint16Array {
	const plane = size * size * 4;
	return Uint16Array.from({ length: 4 * plane }, (_, i) =>
		DataUtils.toHalfFloat(i === 0 ? first : layers[Math.floor(i / plane)][i % 4])
	);
}

const LIT = [
	[10, 5, 1, 0.8],
	[0.7, 0.2, 0.5, 0.25],
	[1, 0.5, -1, 2],
	[0.6, 0.9, 0, 0]
];

const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

describe('the Cloud maps', () => {
	it('refuse a block the march cannot read', () => {
		expect(() => checkCloudMaps({ lmc: ENTRY })).not.toThrow();
		expect(() => checkCloudMaps({})).toThrow(NestFormatError);
		const layers = [...CLOUD_LAYERS.slice(0, 3), ['mu', 'near_share', null, null]];
		expect(() => checkCloudMaps({ lmc: { ...ENTRY, layers } })).toThrow(NestFormatError);
		const frame = ENTRY.frame.slice(0, 3) as CloudMapEntry['frame'];
		expect(() => checkCloudMaps({ lmc: { ...ENTRY, frame } })).toThrow(NestFormatError);
		const unread: Partial<CloudMapEntry> = { ...ENTRY };
		delete unread.foreground_a0;
		expect(() => checkCloudMaps({ lmc: unread as CloudMapEntry })).toThrow(NestFormatError);
	});

	it('hold their light and dust between the heights of four sigmas of their profiles', () => {
		const cloud = cloudOf('lmc', ENTRY, 2, texels(2, LIT));
		// Near 1 ± 2 kpc, far -1 ± 8 kpc, dust 0.5 ± 1 kpc.
		expect(cloud.low).toBeCloseTo(-9000, -1);
		expect(cloud.high).toBeCloseTo(7000, -1);
		expect(cloud.matched).toBe(false);
		expect(cloud.centre[0]).toBeCloseTo(7574.8, 1);
		expect(cloud.memberLimit).toBeCloseTo(20.5 - 5 * Math.log10(Math.hypot(...cloud.centre) / 10));
	});

	it('take the dust as the light where it follows the near profile', () => {
		const matched = LIT.map((row) => [...row]);
		matched[1][2] = matched[2][0];
		matched[1][3] = matched[2][1];
		expect(cloudOf('lmc', ENTRY, 2, texels(2, matched)).matched).toBe(true);
	});

	it('refuse profiles that reach the Sun', () => {
		const deep = LIT.map((row) => [...row]);
		deep[2][2] = -50;
		expect(() => cloudOf('lmc', ENTRY, 2, texels(2, deep))).toThrow(NestFormatError);
	});

	it('halve to the mean of each four texels', () => {
		const cloud = cloudOf('lmc', ENTRY, 2, texels(2, LIT, 2));
		const half = halfCloud(cloud);
		expect(half.size).toBe(1);
		expect(DataUtils.fromHalfFloat(half.texels[0])).toBeCloseTo((2 + 3 * 10) / 4, 2);
		expect(DataUtils.fromHalfFloat(half.texels[4])).toBeCloseTo(0.7, 2);
	});

	it('bound the region about their map, and the region holds its corners', () => {
		const cloud = cloudOf('lmc', ENTRY, 2, texels(2, LIT));
		const planes = cloudPlanes(cloud);
		const inside = (p: Vec3) =>
			planes.every(
				([x, y, z, c]) => x * p[0] + y * p[1] + z * p[2] + c >= -1e-6 * Math.hypot(...p)
			);
		expect(inside(cloud.centre)).toBe(true);
		const beside: Vec3 = cloud.centre.map((c, i) => c + 2 * cloud.halfPc * cloud.u[i]) as Vec3;
		expect(inside(beside)).toBe(false);
		const above: Vec3 = cloud.centre.map((c, i) => c + 2 * cloud.high * cloud.n[i]) as Vec3;
		expect(inside(above)).toBe(false);
		for (const corner of cloudCorners(cloud)) expect(inside(corner)).toBe(true);
		const heights = cloudCorners(cloud).map((p) => dot(p, cloud.n) - dot(cloud.centre, cloud.n));
		expect(Math.min(...heights)).toBeCloseTo(cloud.low, 3);
		expect(Math.max(...heights)).toBeCloseTo(cloud.high, 3);
	});

	it('give back the Galaxy dust in front of each Cloud, in every march', () => {
		const cloud = cloudOf('lmc', ENTRY, 2, texels(2, LIT));
		cloud.foreground.forEach((g, i) => expect(g).toBeCloseTo(Math.exp(MAG_LN * K_RGB[i] * 0.2)));
		const clear = cloudOf('lmc', { ...ENTRY, foreground_a0: 0 }, 2, texels(2, LIT));
		expect(clear.foreground).toEqual([1, 1, 1]);
		const glsl = cloudLightGlsl([cloud], 8, {
			magnitudes: [0, 1],
			share: [
				[1, 1, 1],
				[0, 0, 0]
			]
		});
		expect(glsl).toContain(glslVec3(cloud.foreground));
	});

	it('dim their stars at the nest dust’s share, and not at all with it off', () => {
		const cloud = cloudOf('lmc', ENTRY, 2, texels(2, LIT));
		const textures = { clouds: [cloud], external: [{}] } as unknown as CloudTextures;
		const frame = {
			rotation_to_icrs: [
				[1, 0, 0],
				[0, 1, 0],
				[0, 0, 1]
			]
		} as StarDust['frame'];
		const uniforms = cloudDustUniforms();
		applyCloudDust(uniforms, textures, { frame, share: 0.25 }, [1, 2, 3]);
		expect(uniforms.uCloudCount.value).toBe(1);
		expect(uniforms.uCloudShare.value).toBe(0.25);
		expect(uniforms.uCloudCam.value.toArray()).toEqual([1, 2, 3]);
		applyCloudDust(uniforms, textures, { frame, share: 0 }, [1, 2, 3]);
		expect(uniforms.uCloudCount.value).toBe(0);
		expect(uniforms.uCloudMap0.value).toBeNull();
	});

	it('write GLSL for each Cloud', () => {
		const clouds = [cloudOf('lmc', ENTRY, 2, texels(2, LIT))];
		const fainter = {
			magnitudes: [-20, 0, 20],
			share: [
				[1, 1, 1],
				[0.5, 0.5, 0.5],
				[0, 0, 0]
			] as [number, number, number][]
		};
		const light = cloudLightGlsl(clouds, 8, fainter);
		expect(light).toContain('vec3 cloudMarch0(');
		expect(light).toContain('uniform highp sampler2DArray uCloudMap0;');
		expect(light).not.toMatch(/Infinity|NaN/);
	});
});
