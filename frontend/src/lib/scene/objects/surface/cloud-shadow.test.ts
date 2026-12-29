import { Group, Mesh, MeshStandardMaterial, SphereGeometry, Texture } from 'three';
import { describe, expect, it } from 'vitest';
import type { BodyObjects, TilePatch } from '#lib/scene/types.ts';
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

	it('shades the buildings on the ground with the same shadow', () => {
		const bo = body();
		const structure = new MeshStandardMaterial();
		bo.mesh!.position.set(5, 0, 0);
		bo.structures = { group: new Group(), materials: [structure], patch: {} as TilePatch };
		updateCloudShadow(bo);
		updateCloudShadow(bo);
		const shader = {
			uniforms: {} as Record<string, unknown>,
			vertexShader: '#include <common>\n#include <begin_vertex>\n#include <project_vertex>',
			fragmentShader: ''
		};
		structure.onBeforeCompile(shader as never, null as never);
		const { uniforms } = bo.cloudShadow!;
		expect(shader.uniforms.uCloudShadowMap).toBe(uniforms.uCloudShadowMap);
		expect(uniforms.uCloudShadowBody.value.elements[12]).toBe(-5);
		// Hooked once, and the building's place set after the ground's.
		expect(shader.vertexShader.split('uCloudShadowBody *')).toHaveLength(2);
		expect(shader.vertexShader.lastIndexOf('vCloudTileOff =')).toBeGreaterThan(
			shader.vertexShader.indexOf('vCloudTileOff = position')
		);
	});
});
