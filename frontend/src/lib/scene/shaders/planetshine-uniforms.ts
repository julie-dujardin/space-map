import { Color, type MeshStandardMaterial, type Texture } from 'three';
import type { BodyObjects } from '#lib/scene/types.ts';
import { SUN_ID } from '#lib/constants.ts';
import { SUN_LIGHT_INTENSITY, sunIrradianceFactor } from '#lib/scene/lighting.ts';
import { shinerAlbedo } from '#lib/scene/objects/body/surface-albedo.ts';
import { mapMeans } from '#lib/scene/objects/body/texture-tint.ts';
import {
	PHYSICAL_SHINE_FLOOR,
	SHINE_FLOOR,
	selectShiners,
	type Shiner
} from '#lib/scene/objects/surface/planetshine.ts';

const _shiners: Shiner[] = [];

interface ShineAlbedo {
	color?: string;
	geometricAlbedo?: number;
	map: Texture | null;
	albedo: Color | null;
}
const _albedos = new WeakMap<BodyObjects, ShineAlbedo>();

/** {@link shinerAlbedo} of a body, made again when its colour, its albedo or its map changes. */
function measuredShinerAlbedo(bo: BodyObjects, map: Texture | null): Color | null {
	const { color, geometricAlbedo } = bo.body.data;
	let entry = _albedos.get(bo);
	if (
		!entry ||
		entry.color !== color ||
		entry.geometricAlbedo !== geometricAlbedo ||
		entry.map !== map
	) {
		entry = { color, geometricAlbedo, map, albedo: shinerAlbedo(bo.body.data, map, new Color()) };
		_albedos.set(bo, entry);
	}
	return entry.albedo;
}

/** Lambert albedo of a body as a source of light: measured, else the colour
 *  the scene draws it with. */
export function shineAlbedo(bo: BodyObjects, material: MeshStandardMaterial, out: Color): Color {
	const measured = measuredShinerAlbedo(bo, material.map);
	if (measured) return out.copy(measured);
	out.copy(material.color);
	const mean = material.map && mapMeans(material.map);
	return mean ? out.multiply(mean.color) : out;
}

/**
 * Fill the planetshine uniforms of each receiver for the frame. The shiners
 * are the `occluders` of the eclipse pass that draw a mesh, so every planet is
 * a shiner for its moons. A shiner has its measured albedo, which for Earth
 * includes the clouds. A body with no albedo has the colour the scene draws it
 * with. Each has the sunlight of the direct light at its own distance from the
 * Sun. `physical` keeps fainter shiners: the physical exposure has no ambient
 * fill to hide them.
 */
export function updatePlanetshineUniforms(
	bodyObjects: Map<string, BodyObjects>,
	occluders: readonly BodyObjects[],
	realistic: boolean,
	sunScale: number,
	physical: boolean
): void {
	const sunPos = bodyObjects.get(SUN_ID)?.body.position;
	let n = 0;
	if (sunPos) {
		for (const bo of occluders) {
			if (!bo.mesh) continue;
			const material = bo.mesh.material as MeshStandardMaterial;
			const [x, y, z] = bo.body.position!;
			const sx = sunPos[0] - x;
			const sy = sunPos[1] - y;
			const sz = sunPos[2] - z;
			const sunDist = Math.hypot(sx, sy, sz);
			const s = (_shiners[n++] ??= {
				x: 0,
				y: 0,
				z: 0,
				radius: 0,
				sunX: 0,
				sunY: 0,
				sunZ: 0,
				sunlight: 0,
				albedo: new Color()
			});
			s.x = x;
			s.y = y;
			s.z = z;
			s.radius = bo.radiusScene;
			s.sunX = sx / sunDist;
			s.sunY = sy / sunDist;
			s.sunZ = sz / sunDist;
			s.sunlight = SUN_LIGHT_INTENSITY * sunScale * (realistic ? sunIrradianceFactor(sunDist) : 1);
			shineAlbedo(bo, material, s.albedo);
		}
	}

	for (const bo of bodyObjects.values()) {
		const shine = bo.planetshine;
		const at = bo.body.position;
		if (!shine || !at) continue;
		// A body this small draws no fragments. The eclipse pass skips it too.
		if (bo.cachedDist > 0 && bo.radiusScene < bo.cachedDist * 1e-4) continue;
		selectShiners(
			shine,
			at[0],
			at[1],
			at[2],
			_shiners,
			n,
			physical ? PHYSICAL_SHINE_FLOOR : SHINE_FLOOR
		);
	}
}
