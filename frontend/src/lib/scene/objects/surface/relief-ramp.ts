import {
	ClampToEdgeWrapping,
	DataTexture,
	LinearFilter,
	type MeshStandardMaterial,
	RGBAFormat,
	SRGBColorSpace,
	UnsignedByteType,
	Vector2
} from 'three';
import type { NumericScale } from '#lib/fetch/surface-maps.ts';
import { WINDOW_TILES } from '#lib/scene/lod/tile-window.ts';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { RAMP_SIZE, bakeRamp, datumTerms, isNumeric, rampRange } from './colour-ramp';
import { MAX_DRAWN } from './tile-chain';

/**
 * A relief layer: the ground takes its colour from its height. The heights
 * are those the relief already has, the whole-globe map and the windows of
 * height tiles over it, so the colours are as sharp as the relief at every
 * distance. The light and the shadows of the ground stay.
 */
interface ReliefRamp {
	/** The scale that the shader draws; undefined while it draws none. */
	scale: NumericScale | undefined;
	uniforms: {
		uRampColours: { value: DataTexture | null };
		/** Gain and offset from a texel of the height map to a place on the ramp. */
		uRampMap: { value: Vector2 };
		/** The same from a value of the tiles. */
		uRampTiles: { value: Vector2 };
		/** The `datumTerms` of the layer, the radius as a part of the ramp. */
		uRampDatum: { value: Vector2 };
	};
}

/** The height of the tiles at the fragment, times the part they cover. */
const TILE_HEIGHT = /* glsl */ `
float rampTileValue( out float covered ) {
	covered = 0.0;
	float value = 0.0;
	if ( uReliefWindow[ 0 ].w < 0.5 ) return value;
	mat3x2 map;
	mat3x2 cap;
	float side;
	tileChartsFrom( uReliefAnchor, vReliefOff, map, cap, side );
	float rows = ${WINDOW_TILES.toFixed(1)};
	for ( int i = 0; i < ${MAX_DRAWN}; i ++ ) {
		vec4 window = uReliefWindow[ i ];
		if ( window.w < 0.5 ) break;
		vec2 spot;
		vec2 major;
		vec2 minor;
		float alpha = tileWindowWeight( map, cap, side, window, uReliefGrid[ i ], uReliefHome[ i ], uReliefFilter, spot, major, minor );
		if ( alpha <= 0.0 ) continue;
		// As for the slope: a pixel beside a missing tile would read its blank slot.
		alpha *= smoothstep( 0.51, 0.55, texture( uReliefMask, vec3( spot / rows, window.y ) ).r );
		if ( alpha <= 0.0 ) continue;
		vec3 st = vec3( spot.x / rows, - spot.y / rows, window.y );
		vec2 texel = vec2( 1.0, - 1.0 ) / ( rows * uReliefFilter.y );
		value += ( 1.0 - covered ) * alpha * reliefValue( textureGrad( uReliefMap, st, major * texel, minor * texel ) );
		covered += ( 1.0 - covered ) * alpha;
		if ( covered > 0.995 ) break;
	}
	return value;
}
`;

/** The radius of a datum at `v` of the height map, from its `datumTerms`. */
export const DATUM_GLSL = /* glsl */ `
float datumRadius( vec2 datum, float v ) {
	float sinLat = sin( PI * ( v - 0.5 ) );
	return datum.x / sqrt( 1.0 + datum.y * sinLat * sinLat );
}
`;

const pars = (tiles: boolean): string => /* glsl */ `
uniform sampler2D displacementMap;
uniform sampler2D uRampColours;
uniform vec2 uRampMap;
uniform vec2 uRampTiles;
uniform vec2 uRampDatum;
varying vec2 vRampUv;
${DATUM_GLSL}
${tiles ? TILE_HEIGHT : ''}
vec3 rampColour() {
	float covered = 0.0;
	float at = 0.0;
	${tiles ? 'at = rampTileValue( covered ) * uRampTiles.x + covered * uRampTiles.y;' : ''}
	at += ( 1.0 - covered ) * ( texture2D( displacementMap, vRampUv ).r * uRampMap.x + uRampMap.y );
	at -= datumRadius( uRampDatum, vRampUv.y );
	// The ends of the scale are on the middle of the end texels.
	float u = ( clamp( at, 0.0, 1.0 ) * ${(RAMP_SIZE - 1).toFixed(1)} + 0.5 ) / ${RAMP_SIZE.toFixed(1)};
	return texture2D( uRampColours, vec2( u, 0.5 ) ).rgb;
}
`;

function attach(material: MeshStandardMaterial): ReliefRamp {
	const ramp: ReliefRamp = {
		scale: undefined,
		uniforms: {
			uRampColours: { value: null },
			uRampMap: { value: new Vector2() },
			uRampTiles: { value: new Vector2() },
			uRampDatum: { value: new Vector2() }
		}
	};
	material.userData.reliefRamp = ramp;
	chainShaderHook(
		material,
		() => (ramp.scale ? 'reliefRamp' : 'reliefRampOff'),
		(shader) => {
			// Off too: a program that comes back from the cache gets no new uniforms.
			Object.assign(shader.uniforms, ramp.uniforms);
			if (!ramp.scale) return;
			shader.vertexShader = shader.vertexShader
				.replace('#include <common>', '#include <common>\nvarying vec2 vRampUv;')
				.replace('#include <begin_vertex>', '#include <begin_vertex>\nvRampUv = uv;');
			// The self-shadow declares the height tiles, where the body has some.
			const tiles = shader.fragmentShader.includes('vec3 reliefTileSlope(');
			shader.fragmentShader = shader.fragmentShader
				.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${pars(tiles)}`)
				.replace(
					'#include <color_fragment>',
					'diffuseColor.rgb = rampColour();\n#include <color_fragment>'
				);
		}
	);
	return ramp;
}

function makeColours(scale: NumericScale): DataTexture {
	const texture = new DataTexture(bakeRamp(scale), RAMP_SIZE, 1, RGBAFormat, UnsignedByteType);
	texture.colorSpace = SRGBColorSpace;
	texture.magFilter = texture.minFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return texture;
}

/** Colour the ground of `bo` by its height where the map it draws is a relief
 *  layer and its heights are in, and stop where not. Call it when either changes. */
export function syncReliefRamp(bo: BodyObjects): void {
	const material = bo.mesh?.material as MeshStandardMaterial | undefined;
	if (!material) return;
	const map = bo.surfaceMap;
	const meta = bo.displacementMap ? bo.displacementMeta : undefined;
	const scale =
		meta && map?.from === 'displacement' && isNumeric(map.scale) ? map.scale : undefined;
	const held = material.userData.reliefRamp as ReliefRamp | undefined;
	if (held?.scale === scale) return;
	const ramp = held ?? attach(material);
	ramp.scale = scale;
	ramp.uniforms.uRampColours.value?.dispose();
	ramp.uniforms.uRampColours.value = scale ? makeColours(scale) : null;
	if (meta && scale) {
		const [low, high] = rampRange(scale);
		const span = high - low;
		ramp.uniforms.uRampMap.value.set(meta.scale_km / span, (meta.bias_km - low) / span);
		const { scale_km = 0, bias_km = 0 } = meta.tiles ?? {};
		ramp.uniforms.uRampTiles.value.set(scale_km / span, (bias_km - low) / span);
		const [radius, bulge] = datumTerms(map?.datum);
		ramp.uniforms.uRampDatum.value.set(radius / span, bulge);
	}
	material.needsUpdate = true;
}
