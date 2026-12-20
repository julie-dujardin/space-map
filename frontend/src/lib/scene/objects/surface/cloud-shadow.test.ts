import { Mesh, MeshStandardMaterial, SphereGeometry, Texture } from 'three';
import { describe, expect, it } from 'vitest';
import type { BodyObjects } from '#lib/scene/types.ts';
import { updateCloudShadow } from './cloud-shadow';
import { CLOUD_TILES } from './cloud-tiles';
import { CLOUD_RADIUS_OFFSET, mountCloudSphere } from './clouds';
import { createChain } from './tile-chain';

function body(atmosphere: unknown = null): BodyObjects {
	const mesh = new Mesh(new SphereGeometry(2, 4, 4), new MeshStandardMaterial());
	return {
		mesh,
		radiusScene: 2,
		atmosphere,
		eclipseShadow: {},
		clouds: mountCloudSphere(mesh, 2, new Texture())
	} as unknown as BodyObjects;
}

const radius = (bo: BodyObjects) => bo.cloudShadow?.uniforms.uCloudShadowRadius.value;

describe('updateCloudShadow', () => {
	it('casts from the sphere and the picture the clouds are drawn at', () => {
		const bo = body();
		updateCloudShadow(bo);
		expect(radius(bo)).toBeCloseTo(2 * CLOUD_RADIUS_OFFSET);
		expect(bo.cloudShadow?.uniforms.uCloudShadowMap.value).toBe(bo.clouds?.material.map);
	});

	it('goes with the clouds when they are hidden or unloaded', () => {
		const bo = body();
		updateCloudShadow(bo);
		bo.clouds!.mesh.visible = false;
		updateCloudShadow(bo);
		expect(radius(bo)).toBe(0);
		bo.clouds = null;
		updateCloudShadow(bo);
		expect(bo.cloudShadow?.uniforms.uCloudShadowMap.value).toBeNull();
	});

	it('leaves the ground under a cloud deck alone', () => {
		const bo = body({ params: { referenceAltitudeKm: 70 } });
		updateCloudShadow(bo);
		expect(bo.cloudShadow).toBeUndefined();
	});

	it('follows the tile windows of the layer that is drawn now', () => {
		const bo = body();
		const chain = createChain(CLOUD_TILES);
		bo.clouds!.tileChain = chain;
		updateCloudShadow(bo);
		const { tiles, idle } = bo.cloudShadow!;
		expect(tiles.window.value).toBe(chain.uniforms.window.value);
		bo.clouds = mountCloudSphere(bo.mesh!, 2, new Texture());
		updateCloudShadow(bo);
		expect(tiles.window.value).toBe(idle.window.value);
	});

	it('hooks the material of a rebuilt mesh', () => {
		const bo = body();
		updateCloudShadow(bo);
		const first = bo.cloudShadow;
		bo.mesh!.material = new MeshStandardMaterial();
		updateCloudShadow(bo);
		expect(bo.cloudShadow).not.toBe(first);
	});
});
