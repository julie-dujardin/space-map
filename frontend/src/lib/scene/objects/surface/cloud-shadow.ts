import { type MeshStandardMaterial, type Texture, Vector3 } from 'three';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { CLOUD_PARS, CLOUD_TILES, cloudTierGrey } from './cloud-tiles';
import { getEclipseSceneUniforms } from './eclipse-shadow';
import { type TileChain, createChain } from './tile-chain';
import { hookChain } from './tile-overlay';

/**
 * The shadow that a body's clouds cast on its ground. Each fragment of the
 * ground finds where its ray to the Sun meets the cloud sphere, and loses the
 * part of the direct light that the picture of the cloud reflects there.
 *
 * The light of the sky stays, so the ground under a thick cloud is not black.
 */

type ChainUniforms = TileChain['uniforms'];

export interface CloudShadow {
	material: MeshStandardMaterial;
	/** The tile windows as the ground's shader holds them. Each takes the value
	 *  of the cloud layer's own: the layer can be replaced, the shader stays. */
	tiles: ChainUniforms;
	/** What they hold while the clouds have no windows. */
	idle: ChainUniforms;
	uniforms: {
		uCloudShadowMap: { value: Texture | null };
		/** Radius of the cloud sphere in the mesh's own frame. 0: no shadow. */
		uCloudShadowRadius: { value: number };
		/** 1 for a grey tier: see `cloudTier`. */
		uCloudTierGrey: { value: number };
		uCloudShadowSunDir: { value: Vector3 };
	};
}

const SHADOW_PARS = /* glsl */ `
${CLOUD_PARS}
uniform sampler2D uCloudShadowMap;
uniform float uCloudShadowRadius;
varying vec3 vCloudShadowSun;

// Part of the direct sunlight that the clouds let through to the fragment.
float cloudShadowLight() {
	if ( uCloudShadowRadius <= 0.0 ) return 1.0;
	vec3 ground = uCloudTileAnchor + vCloudTileOff;
	float radius = length( ground );
	vec3 sunward = normalize( vCloudShadowSun );
	float rise = dot( ground, sunward );
	// The ground of the terrain grid has its height, and can stand above the clouds.
	float gap = max( uCloudShadowRadius - radius, 0.0 );
	vec3 shift = sunward * ( sqrt( rise * rise + gap * ( uCloudShadowRadius + radius ) ) - rise );

	// The place on the map, and its rates worked out apart from it: they have
	// no jump where the longitude wraps.
	vec3 dir = normalize( ground + shift );
	vec3 dx = dFdx( dir );
	vec3 dy = dFdy( dir );
	float flat2 = max( dir.x * dir.x + dir.z * dir.z, 1e-12 );
	vec2 uv = vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
	vec2 rate = vec2( 1.0 / ( 2.0 * PI * flat2 ), 1.0 / ( PI * sqrt( flat2 ) ) );
	vec2 gx = vec2( dir.z * dx.x - dir.x * dx.z, dx.y ) * rate;
	vec2 gy = vec2( dir.z * dy.x - dir.x * dy.z, dy.y ) * rate;
	vec4 cloud = cloudTexel( vCloudTileOff + shift, cloudTier( textureGrad( uCloudShadowMap, uv, gx, gy ) ) );
	return 1.0 - cloud.a * luminance( cloud.rgb );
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
		uCloudShadowSunDir: getEclipseSceneUniforms().uSunDir
	};
	hookChain(material, 'cloudShadow', 'CloudTile', { uniforms: tiles }, uniforms, (fragment) =>
		fragment
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${SHADOW_PARS}`)
			.replace(
				'#include <lights_fragment_end>',
				`#include <lights_fragment_end>
				float cloudLight = cloudShadowLight();
				reflectedLight.directDiffuse *= cloudLight;
				reflectedLight.directSpecular *= cloudLight;`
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
	return { material, tiles, idle, uniforms };
}

function bind(to: ChainUniforms, from: ChainUniforms): void {
	to.map.value = from.map.value;
	to.mask.value = from.mask.value;
	to.grid.value = from.grid.value;
	to.window.value = from.window.value;
	to.home.value = from.home.value;
	to.anchor.value = from.anchor.value;
	to.filter.value = from.filter.value;
}

/**
 * Per-frame, after the clouds took their pictures for the frame: give the
 * ground of `bo` what its clouds are drawn from. Under a cloud deck the gas
 * below already takes the direct light away.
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
	shadow.uniforms.uCloudShadowMap.value = casts ? node.material.map : null;
	shadow.uniforms.uCloudShadowRadius.value = casts ? bo.radiusScene * node.mesh.scale.x : 0;
	shadow.uniforms.uCloudTierGrey.value = cloudTierGrey(node);
	bind(shadow.tiles, (casts && node.tileChain?.uniforms) || shadow.idle);
}
