import type { MeshStandardMaterial } from 'three';
import type { BodyObjects } from '#lib/scene/types.ts';
import { mapAlbedoScale } from '#lib/scene/objects/body/surface-albedo.ts';

/** The factor of a body and what it was made from. */
interface Scaled {
	source: unknown;
	clouds: unknown;
	color?: string;
	geometricAlbedo?: number;
	lunarWeightScale?: number;
	scale: number;
}
const _scaled = new WeakMap<BodyObjects, Scaled>();

/**
 * {@link mapAlbedoScale} of a body. It is made again when the source of the
 * map, the cloud layer or the measured albedo changes. A tier or a frame of the
 * same map moves the mean little, so it keeps the factor. 1 until the maps are
 * readable and the clouds that the body ships are in.
 */
function albedoScale(bo: BodyObjects, material: MeshStandardMaterial): number {
	const map = material.map;
	if (!map) return 1;
	const clouds = bo.clouds?.material.map ?? null;
	const source = bo.appearance?.surfaceMap ?? bo.textureBundleId ?? bo.body.data.id;
	// A host's cloud picture replaces the body's own layer on the same node.
	const cloudSource = clouds && (bo.appearance?.cloudsMap ?? true);
	const { color, geometricAlbedo, lunarWeightScale } = bo.body.data;
	const entry = _scaled.get(bo);
	if (
		entry &&
		entry.source === source &&
		entry.clouds === cloudSource &&
		entry.color === color &&
		entry.geometricAlbedo === geometricAlbedo &&
		entry.lunarWeightScale === lunarWeightScale
	) {
		return entry.scale;
	}
	if (bo.cloudsShipped && !clouds) return 1;
	const scale = mapAlbedoScale(bo.body.data, map, material.color, clouds);
	if (scale === null) return 1;
	_scaled.set(bo, {
		source,
		clouds: cloudSource,
		color,
		geometricAlbedo,
		lunarWeightScale,
		scale
	});
	return scale;
}

/**
 * Give the ground and the clouds of each mapped body its measured albedo under
 * the physical exposure, and the published brightness of its maps otherwise.
 * The sphere and the shape model share the photometry uniform.
 */
export function updateSurfaceAlbedo(
	bodyObjects: Map<string, BodyObjects>,
	physical: boolean
): void {
	for (const bo of bodyObjects.values()) {
		if (!bo.photometry || !bo.mesh) continue;
		const scale = physical ? albedoScale(bo, bo.mesh.material as MeshStandardMaterial) : 1;
		bo.photometry.uAlbedoScale.value = scale;
		bo.clouds?.material.color.setScalar(scale);
	}
}
