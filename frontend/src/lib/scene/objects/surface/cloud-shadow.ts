import { type Matrix3, Matrix4, type MeshStandardMaterial, type Texture, Vector3 } from 'three';
import { chainShaderHook, setDefine } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';
import { CLOUD_LIGHT_GLSL } from './cloud-light';
import { CLOUD_PARS, CLOUD_TILES, cloudTierGrey } from './cloud-tiles';
import {
	CLOUD_SHAPE_GLSL,
	SHADOW_WARP_GLSL,
	SHAPE_CONSTANTS,
	WEATHER_KM,
	glslFloat
} from './cloud-volume-shape';
import { kmToScene } from '#lib/math/units.ts';
import { getEclipseSceneUniforms } from './eclipse-shadow';
import { type TileChain, bindChain, createChain } from './tile-chain';
import { hookChain } from './tile-overlay';

/**
 * The shadow that a body's clouds cast on its ground. Each fragment of the
 * ground finds where its ray to the Sun meets the cloud, and loses the part of
 * the beam that the picture of the cloud reflects there. It gets back the
 * diffuse light of the cloud's base (`groundTransmit`), but the Sun's glint
 * does not. The light of the sky stays.
 *
 * The cloud is the sphere of the flat shell. Where the tier has the height of
 * the cloud tops (`CLOUD_SHADOW_TOPS`), it is the middle of the part of the
 * column that the volume fills (`formSlab`), the tops above sea level, on the
 * ground of the terrain grid where it is drawn and on the datum elsewhere. The
 * map is then the packed tier (`CloudNode.tops`).
 *
 * While the volume draws the clouds (`CLOUD_SHADOW_VOLUME`), its own map holds
 * the light through its elements on the plane of its weather map, and the
 * ground mixes it with the shell's by the volume's share, as the clouds
 * themselves mix. Past that map's edge the ground is under the horizon.
 */

/** The volume's shadow on the ground. `map` holds, at the place `shadowWarp`
 *  of the weather map's plane (`axes`, `tan`), the share of the sunlight
 *  that reaches the ground of the body's height map (R), that ground's height
 *  over `WEATHER_KM` (G), and the share still in the Sun's beam (B). */
export interface VolumeShadow {
	map: Texture;
	axes: Matrix3;
	tan: number;
	warp: number;
	/** The volume's share of the clouds' look. */
	share: number;
}

type ChainUniforms = TileChain['uniforms'];

export interface CloudShadow {
	material: MeshStandardMaterial;
	/** The buildings' materials that have the hook. */
	structures: WeakSet<MeshStandardMaterial>;
	/** The tile windows as the ground's shader holds them. Each takes the value
	 *  of the cloud layer's own: the layer can be replaced, the shader stays. */
	tiles: ChainUniforms;
	/** What they hold while the clouds have no windows. */
	idle: ChainUniforms;
	uniforms: {
		/** The tier, or its packed tops with `CLOUD_SHADOW_TOPS`. */
		uCloudShadowMap: { value: Texture | null };
		/** Radius of the cloud sphere in the mesh's own frame. 0: no shadow. */
		uCloudShadowRadius: { value: number };
		/** 1 for a grey tier: see `cloudTier`. */
		uCloudTierGrey: { value: number };
		/** The height of a top of 1. */
		uCloudShadowTopKm: { value: number };
		/** The radius the mesh is built at, and a km, in the mesh's own frame. */
		uCloudShadowDatum: { value: number };
		uCloudShadowPerKm: { value: number };
		uCloudShadowSunDir: { value: Vector3 };
		/** World space to the mesh's own frame. */
		uCloudShadowBody: { value: Matrix4 };
		/** {@link VolumeShadow}'s. */
		uCloudShadowVolume: { value: Texture | null };
		uCloudShadowAxes: { value: Matrix3 | null };
		uCloudShadowTan: { value: number };
		uCloudShadowWarp: { value: number };
		uCloudShadowShare: { value: number };
	};
}

const SHADOW_PARS = /* glsl */ `
#define CLOUD_SHADOW_LIGHT
${CLOUD_PARS}
${CLOUD_LIGHT_GLSL}
uniform sampler2D uCloudShadowMap;
uniform float uCloudShadowRadius;
uniform float uCloudShadowDatum;
uniform float uCloudShadowPerKm;
#ifdef CLOUD_SHADOW_TOPS
${CLOUD_SHAPE_GLSL}
uniform float uCloudShadowTopKm;
#endif
#ifdef CLOUD_SHADOW_VOLUME
${SHADOW_WARP_GLSL}
uniform sampler2D uCloudShadowVolume;
uniform mat3 uCloudShadowAxes;
uniform float uCloudShadowTan;
uniform float uCloudShadowWarp;
uniform float uCloudShadowShare;
#endif
varying vec3 vCloudShadowSun;

// Shift from the ground to where its ray to the Sun meets the sphere of radius sphere.
vec3 cloudShadowShift( vec3 ground, float radius, vec3 sunward, float sphere ) {
	float rise = dot( ground, sunward );
	// The ground of the terrain grid has its height, and can stand above the clouds.
	float gap = max( sphere - radius, 0.0 );
	return sunward * ( sqrt( rise * rise + gap * ( sphere + radius ) ) - rise );
}

vec2 cloudShadowUv( vec3 dir ) {
	return vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
}

// The flat shell's part of the sunlight at the ground: all of it, and the beam's.
vec2 cloudShellLight( vec3 ground, float radius, vec3 sunward ) {
	vec3 shift = cloudShadowShift( ground, radius, sunward, uCloudShadowRadius );
	// The place on the map, and its rates worked out apart from it: they have
	// no jump where the longitude wraps.
	vec3 dir = normalize( ground + shift );
	vec3 dx = dFdx( dir );
	vec3 dy = dFdy( dir );
	float flat2 = max( dir.x * dir.x + dir.z * dir.z, 1e-12 );
	vec2 uv = cloudShadowUv( dir );
	vec2 rate = vec2( 1.0 / ( 2.0 * PI * flat2 ), 1.0 / ( PI * sqrt( flat2 ) ) );
	vec2 gx = vec2( dir.z * dx.x - dir.x * dx.z, dx.y ) * rate;
	vec2 gy = vec2( dir.z * dy.x - dir.x * dy.z, dy.y ) * rate;
#ifdef CLOUD_SHADOW_TOPS
	// Read over the footprint, so the shift changes smoothly between fragments.
	vec2 tops = textureGrad( uCloudShadowMap, uv, gx, gy ).rg;
	vec2 column = satelliteColumn( tops.x, tops.y * uCloudShadowTopKm, ( radius - uCloudShadowDatum ) / uCloudShadowPerKm );
	vec2 slab = formSlab( tops.x, column, formKinds( tops.x, column.y, column.x ) );
	float middle = uCloudShadowDatum + 0.5 * ( slab.x + slab.y ) * uCloudShadowPerKm;
	shift = cloudShadowShift( ground, radius, sunward, middle );
	uv = cloudShadowUv( normalize( ground + shift ) );
#endif
	vec4 cloud = cloudTexel( vCloudTileOff + shift, cloudTier( textureGrad( uCloudShadowMap, uv, gx, gy ) ) );
	float beam = 1.0 - ${glslFloat(SHAPE_CONSTANTS.FULL_OPACITY)} * cloud.a * luminance( cloud.rgb );
	return vec2( groundTransmit( beam, - log( beam ) ), beam );
}

#ifdef CLOUD_SHADOW_VOLUME
// Place on the volume's map of the unit direction dir; x < 0 past its edge.
vec2 cloudVolumeUv( vec3 dir ) {
	vec3 m = dir * uCloudShadowAxes;
	vec2 g = m.xy / ( m.z * uCloudShadowTan );
	float gl = length( g );
	if ( m.z <= 0.0 || gl >= 1.0 ) return vec2( - 1.0 );
	return g * ( shadowWarp( gl, uCloudShadowWarp ) / max( gl, 1e-9 ) ) * 0.5 + 0.5;
}

// The volume's part, as the shell's; -1 past its map. The map's light starts
// at the ground of the body's height map: the fragment reads it where its own
// ray to the Sun rises to that ground, so a peak over a deck stays lit.
vec2 cloudVolumeLight( vec3 ground, float radius, vec3 sunward ) {
	vec2 at = cloudVolumeUv( normalize( ground ) );
	if ( at.x < 0.0 ) return vec2( - 1.0 );
	float start = texture( uCloudShadowVolume, at ).g * ${glslFloat(WEATHER_KM)};
	vec3 shift = cloudShadowShift( ground, radius, sunward, uCloudShadowDatum + start * uCloudShadowPerKm );
	at = cloudVolumeUv( normalize( ground + shift ) );
	return at.x < 0.0 ? vec2( - 1.0 ) : texture( uCloudShadowVolume, at ).rb;
}
#endif

// Part of the sunlight that the clouds let through to the fragment, and the beam's.
vec2 cloudShadowLight() {
	if ( uCloudShadowRadius <= 0.0 ) return vec2( 1.0 );
	vec3 ground = uCloudTileAnchor + vCloudTileOff;
	float radius = length( ground );
	vec3 sunward = normalize( vCloudShadowSun );
#ifdef CLOUD_SHADOW_VOLUME
	vec2 volume = cloudVolumeLight( ground, radius, sunward );
	if ( uCloudShadowShare >= 1.0 ) return volume.x < 0.0 ? vec2( 1.0 ) : volume;
	vec2 shell = cloudShellLight( ground, radius, sunward );
	return volume.x < 0.0 ? shell : mix( shell, volume, uCloudShadowShare );
#else
	return cloudShellLight( ground, radius, sunward );
#endif
}
`;

function attach(material: MeshStandardMaterial): CloudShadow {
	const idle = createChain(CLOUD_TILES).uniforms;
	// The ground is counted from the anchor also where no window is drawn.
	idle.anchor.value.set(0, 0, 0);
	const tiles = createChain(CLOUD_TILES).uniforms;
	const uniforms: CloudShadow['uniforms'] = {
		uCloudShadowMap: { value: null },
		uCloudShadowRadius: { value: 0 },
		uCloudTierGrey: { value: 0 },
		uCloudShadowTopKm: { value: 0 },
		uCloudShadowDatum: { value: 1 },
		uCloudShadowPerKm: { value: 1 },
		uCloudShadowSunDir: getEclipseSceneUniforms().uSunDir,
		uCloudShadowBody: { value: new Matrix4() },
		uCloudShadowVolume: { value: null },
		uCloudShadowAxes: { value: null },
		uCloudShadowTan: { value: 1 },
		uCloudShadowWarp: { value: 1 },
		uCloudShadowShare: { value: 0 }
	};
	const shadow = {
		material,
		structures: new WeakSet<MeshStandardMaterial>(),
		tiles,
		idle,
		uniforms
	};
	hook(material, shadow);
	return shadow;
}

/** Shade `material` by `shadow`. */
function hook(material: MeshStandardMaterial, { tiles, uniforms }: CloudShadow): void {
	hookChain(material, 'cloudShadow', 'CloudTile', { uniforms: tiles }, uniforms, (fragment) =>
		fragment
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${SHADOW_PARS}`)
			.replace(
				'#include <lights_fragment_end>',
				`#include <lights_fragment_end>
				vec2 cloudParts = cloudShadowLight();
				float cloudLight = cloudParts.x;
				reflectedLight.directDiffuse *= cloudLight;
				reflectedLight.directSpecular *= cloudParts.y;`
			)
	);
	chainShaderHook(material, 'cloudShadowSun', (shader) => {
		shader.vertexShader = shader.vertexShader
			.replace(
				'#include <common>',
				'#include <common>\nvarying vec3 vCloudShadowSun;\nuniform vec3 uCloudShadowSunDir;'
			)
			.replace(
				'#include <begin_vertex>',
				'#include <begin_vertex>\nvCloudShadowSun = normalize( inverse( mat3( modelMatrix ) ) * uCloudShadowSunDir );'
			);
	});
}

/** Buildings have a frame of their own: take them to the ground's, after
 *  `begin_vertex`, where the other hooks count from `position`. */
function hookStructure(material: MeshStandardMaterial, shadow: CloudShadow): void {
	hook(material, shadow);
	chainShaderHook(material, 'cloudShadowStructure', (shader) => {
		shader.uniforms.uCloudShadowBody = shadow.uniforms.uCloudShadowBody;
		shader.vertexShader = shader.vertexShader
			.replace('#include <common>', '#include <common>\nuniform mat4 uCloudShadowBody;')
			.replace(
				'#include <project_vertex>',
				`vCloudTileOff = ( uCloudShadowBody * modelMatrix * vec4( position, 1.0 ) ).xyz - uCloudTileAnchor;
				vCloudShadowSun = normalize( mat3( uCloudShadowBody ) * uCloudShadowSunDir );
				#include <project_vertex>`
			);
	});
}

/**
 * Per-frame, after the clouds took their pictures and the volume its shadow
 * for the frame: give the ground of `bo` what its clouds are drawn from. Under
 * a cloud deck the gas below already takes the direct light away.
 */
export function updateCloudShadow(bo: BodyObjects): void {
	const node = bo.clouds;
	const material = bo.mesh?.material as MeshStandardMaterial | undefined;
	const casts =
		!!node?.mesh.visible &&
		!!node.material.map &&
		!!bo.eclipseShadow &&
		!bo.atmosphere?.params.referenceAltitudeKm;
	// A rebuilt mesh has a new material, without the hook.
	if (bo.cloudShadow && bo.cloudShadow.material !== material) bo.cloudShadow = undefined;
	if (!material || (!casts && !bo.cloudShadow)) return;
	const shadow = (bo.cloudShadow ??= attach(material));
	const u = shadow.uniforms;
	u.uCloudShadowRadius.value = casts ? bo.radiusScene * node.mesh.scale.x : 0;
	u.uCloudTierGrey.value = cloudTierGrey(node);
	const tops = casts && u.uCloudTierGrey.value && node.heightKm ? node.tops : undefined;
	const volume = casts ? node.volumeShadow : undefined;
	const structures = bo.structures?.materials ?? [];
	for (const structure of structures) {
		if (shadow.structures.has(structure)) continue;
		shadow.structures.add(structure);
		hookStructure(structure, shadow);
	}
	if (structures.length) {
		bo.mesh!.updateWorldMatrix(true, false);
		u.uCloudShadowBody.value.copy(bo.mesh!.matrixWorld).invert();
	}
	for (const shaded of [material, ...structures]) {
		setDefine(shaded, 'CLOUD_SHADOW_TOPS', !!tops);
		setDefine(shaded, 'CLOUD_SHADOW_VOLUME', !!volume);
	}
	u.uCloudShadowMap.value = tops ? tops.texture : casts ? node.material.map : null;
	u.uCloudShadowVolume.value = volume?.map ?? null;
	if (volume) {
		u.uCloudShadowAxes.value = volume.axes;
		u.uCloudShadowTan.value = volume.tan;
		u.uCloudShadowWarp.value = volume.warp;
		u.uCloudShadowShare.value = volume.share;
	}
	u.uCloudShadowTopKm.value = (tops && node?.heightKm) || 0;
	if (tops || volume) {
		// The datum and the km of the volume (`CloudVolume.update`).
		const radiusKm = effectiveRadiusKm(bo.body.data);
		u.uCloudShadowDatum.value = kmToScene(radiusKm);
		u.uCloudShadowPerKm.value = kmToScene(radiusKm) / (bo.atmosphere?.surfaceRadiusKm ?? radiusKm);
	}
	bindChain(shadow.tiles, (casts && node.tileChain?.uniforms) || shadow.idle);
}
