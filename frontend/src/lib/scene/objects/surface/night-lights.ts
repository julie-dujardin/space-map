import {
	type Camera,
	Color,
	SRGBColorSpace,
	type MeshStandardMaterial,
	type Object3D,
	type Texture,
	type TextureLoader,
	Vector3
} from 'three';
import { versionedUrl } from '#lib/fetch/data-base.ts';
import { filterAnisotropic } from './anisotropy';
import { getEclipseSceneUniforms } from './eclipse-shadow';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import type { TextureBundleMeta } from '#lib/scene/types.ts';

/** Display gain on the night lights under the fixed lights. At 1.0 the cities of
 *  Black Marble read as a second lit hemisphere. */
const NIGHT_INTENSITY = 0.2;

/**
 * Luminance (cd/m²) of a night-light texel of 1 under the physical exposure.
 * A look choice. Black Marble is at its top in the cores of cities, where the
 * VIIRS day/night band reads of the order of 100 nW/cm²/sr. At about 300 lm
 * per watt in that band this is 0.3 cd/m², the luminance of a lit road
 * (EN 13201 classes M6 to M1: 0.3 to 2 cd/m²).
 */
export const CITY_LUMINANCE = 0.3;

/** Linear level of the dim blue land under the lights of Black Marble: 99%
 *  of its blue land texels are below it. The land sends no light of its own,
 *  so the physical exposure takes this level off every texel. */
const NIGHT_MAP_BASE = 0.06;

/** Gain on the night lights of every material, and the level taken off first. */
const NIGHT_LEVEL = { value: NIGHT_INTENSITY };
const NIGHT_BASE = { value: 0 };

/**
 * Set the gain on the night lights. With `exposure` null it is the display
 * gain on the whole map. Otherwise the lights are the map over its base, and
 * a texel of 1 is a luminance of `luminance` (cd/m²) under the exposure
 * `exposure`.
 */
export function setNightLightLevel(exposure: number | null, luminance: number): void {
	NIGHT_LEVEL.value = exposure === null ? NIGHT_INTENSITY : luminance * exposure;
	NIGHT_BASE.value = exposure === null ? 0 : NIGHT_MAP_BASE;
}
/**
 * Soft cutoff (`dot(outward, sunDir)`, negative = unlit) around the
 * terminator, biased onto the lit side so emission reaches full strength by
 * the time Lambert falloff kills the diffuse term — otherwise a black wedge
 * appears between them.
 */
const TERMINATOR_LOW = -0.125;
export const TERMINATOR_HIGH = 0.1;

/** GLSL of the cut to the unlit side at `sunDot`, the same for the ground and
 *  the clouds over it. */
const NIGHT_SIDE_GLSL = (sunDot: string) =>
	`( 1.0 - smoothstep( ${TERMINATOR_LOW.toFixed(2)}, ${TERMINATOR_HIGH.toFixed(2)}, ${sunDot} ) )`;

const NIGHT_HOOK = Symbol('night-lights-hook');

/** The material's night gate: 1 masks the emissive map to the unlit side. */
type PatchedMaterial = MeshStandardMaterial & { [NIGHT_HOOK]?: { value: number } };

/**
 * The layers that draw on a material's emissive map, one at a time. Night
 * lights show on the unlit side only. A glow shows on both sides at full
 * strength.
 */
export type EmissiveLayer = 'night' | 'glow';

const toCamera = new Vector3();

/** Whether the camera sees any of the night side of `mesh`, out to the
 *  horizon whose cosine from the point under the camera is `horizon`. */
export function nightInView(mesh: Object3D, camera: Camera, horizon: number): boolean {
	mesh.getWorldPosition(toCamera);
	toCamera.subVectors(camera.position, toCamera).normalize();
	const sunDir = getEclipseSceneUniforms().uSunDir.value;
	const fromSun = Math.acos(Math.min(Math.max(toCamera.dot(sunDir), -1), 1));
	return Math.cos(Math.min(Math.PI, fromSun + Math.acos(horizon))) < TERMINATOR_HIGH;
}

/** Load an emissive bundle's map at `tier`. Null when it fails to load. */
export async function loadEmissiveTexture(
	meta: TextureBundleMeta,
	tier: string,
	textureLoader: TextureLoader
): Promise<Texture | null> {
	const url = versionedUrl(`/v1/textures/${meta.id}/${tier}.webp`, 'textures');
	try {
		const texture = await textureLoader.loadAsync(url);
		texture.colorSpace = SRGBColorSpace;
		return texture;
	} catch (err) {
		console.warn(`Failed to load emissive map ${url}:`, err);
		return null;
	}
}

/**
 * Put a loaded map on the material's emissive slot as `layer`. Night lights
 * install the unlit-side shader hook once per material; the hook reuses
 * eclipse-shadow's `uSunDir`, so `attachEclipseShadowToBody` must run first.
 * A glow turns the gate of an installed hook off.
 */
export function attachEmissiveTexture(
	material: MeshStandardMaterial,
	texture: Texture,
	layer: EmissiveLayer
): void {
	filterAnisotropic(texture);
	material.emissiveMap = texture;
	// White so totalEmissiveRadiance passes the raw texture colour unchanged.
	material.emissive = new Color(0xffffff);
	const patched = material as PatchedMaterial;
	if (layer === 'night' && !patched[NIGHT_HOOK]) installNightHook(patched);
	const gate = patched[NIGHT_HOOK];
	if (gate) gate.value = layer === 'night' ? 1 : 0;
	material.needsUpdate = true;
}

/**
 * Unset the emissive map. The texture is the caller's to dispose. The shader
 * hook stays: three.js drops `USE_EMISSIVEMAP` once the map is null, so the
 * patched chunk is a no-op.
 */
export function detachEmissiveTexture(material: MeshStandardMaterial): void {
	if (!material.emissiveMap) return;
	material.emissiveMap = null;
	material.emissive.setRGB(0, 0, 0);
	material.needsUpdate = true;
}

/** The night lights' map of `material`, null when it has none. */
export function nightLightMap(material: MeshStandardMaterial): Texture | null {
	return (material as PatchedMaterial)[NIGHT_HOOK]?.value === 1 ? material.emissiveMap : null;
}

/** Linear hue of the night lights, at a luminance of 1: as the ground draws
 *  them where they are not clipped. A coarse texel of the map mixes them with
 *  the blue land, so it does not keep their hue. */
export const NIGHT_HUE = [1.13, 0.98, 0.81];

/** The radiance that the night lights send from a texel of their map, in GLSL,
 *  under the gain of {@link NIGHT_LIGHT_UNIFORMS}: the texel's luminance with
 *  the land's level off, also where the ground draws the land, in the lights'
 *  hue, cut to the unlit side at `sunDot`, the cosine of the Sun's zenith angle. */
export const NIGHT_LIGHT_GLSL = /* glsl */ `
uniform float uNightIntensity;
vec3 nightRadiance( vec3 texel, float sunDot ) {
	float level = dot( max( texel - ${NIGHT_MAP_BASE.toFixed(2)}, 0.0 ), vec3( 0.2126, 0.7152, 0.0722 ) );
	return level * vec3( ${NIGHT_HUE.join(', ')} ) * uNightIntensity * ${NIGHT_SIDE_GLSL('sunDot')};
}
`;

export const NIGHT_LIGHT_UNIFORMS = { uNightIntensity: NIGHT_LEVEL };

function installNightHook(material: PatchedMaterial): void {
	const gate = { value: 1 };
	material[NIGHT_HOOK] = gate;
	const sunUniforms = getEclipseSceneUniforms();
	chainShaderHook(material, 'nightLights', (shader) => {
		// Shared uSunDir reference keeps a single source of truth for the sun direction.
		shader.uniforms.uSunDir = sunUniforms.uSunDir;
		shader.uniforms.uNightIntensity = NIGHT_LEVEL;
		shader.uniforms.uNightBase = NIGHT_BASE;
		shader.uniforms.uNightGate = gate;

		// World-space outward direction: unit-sphere `position` is already
		// outward; mat3(modelMatrix) carries rotation + scale to world space.
		shader.vertexShader = shader.vertexShader
			.replace('#include <common>', '#include <common>\nvarying vec3 vNightOutwardWorld;')
			.replace(
				'#include <begin_vertex>',
				'#include <begin_vertex>\nvNightOutwardWorld = mat3(modelMatrix) * position;'
			);

		shader.fragmentShader = shader.fragmentShader
			.replace(
				'#include <common>',
				// uSunDir is declared by the chained eclipse-shadow hook; redeclaring fails compilation.
				`#include <common>
				uniform float uNightIntensity;
				uniform float uNightBase;
				uniform float uNightGate;
				varying vec3 vNightOutwardWorld;`
			)
			// Past the emissive map's own chunk, which the tiles' hook replaces.
			.replace(
				'#include <lights_physical_fragment>',
				`#ifdef USE_EMISSIVEMAP
					// Modulate by unlit-side factor: 1 night, 0 day. A glow has the gate off.
					vec3 nightOutward = normalize(vNightOutwardWorld);
					float nightDot = dot(nightOutward, uSunDir);
					float nightFactor = ${NIGHT_SIDE_GLSL('nightDot')};
					totalEmissiveRadiance = max(totalEmissiveRadiance - uNightBase * uNightGate, 0.0);
					totalEmissiveRadiance *= mix(1.0, nightFactor * uNightIntensity, uNightGate);
				#endif
				#include <lights_physical_fragment>`
			);
	});
}
