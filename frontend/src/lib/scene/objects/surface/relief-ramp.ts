import {
	ClampToEdgeWrapping,
	Color,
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
import { NO_DATA_GREY, RAMP_SIZE, bakeRamp, datumTerms, isNumeric, rampRange } from './colour-ramp';
import { MAX_DRAWN } from './tile-chain';

/**
 * A relief layer: the ground takes its colour from its height. The heights
 * are those the relief already has, the whole-globe map and the windows of
 * height tiles over it, so the colours are as sharp as the relief at every
 * distance. The light and the shadows of the ground stay. Unmapped ground is
 * grey.
 */
interface ReliefRamp {
	/** The scale that the shader draws; undefined while it draws none. */
	scale: NumericScale | undefined;
	/** The height map has unmapped ground. */
	nulls: boolean;
	uniforms: {
		uRampColours: { value: DataTexture | null };
		/** Gain and offset from a texel of the height map to a place on the ramp. */
		uRampMap: { value: Vector2 };
		/** The same from a value of the tiles. */
		uRampTiles: { value: Vector2 };
		/** The `datumTerms` of the layer, the radius as a part of the ramp. */
		uRampDatum: { value: Vector2 };
		/** The stand-in for unmapped ground in the height map that is drawn. */
		uRampNull: { readonly value: number };
	};
}

/** The height of the tiles at the fragment, times the part they cover. With
 *  `nulls`, times the part that is mapped ground, which is `known`. */
const tileHeight = (nulls: boolean): string => /* glsl */ `
float rampTileValue( out float covered${nulls ? ', out float known' : ''} ) {
	covered = 0.0;${nulls ? '\n\tknown = 0.0;' : ''}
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
		vec2 mask = texture( uReliefMask, vec3( spot / rows, window.y ) ).rg;
		alpha *= smoothstep( 0.51, 0.55, mask.r ) * tileShown( mask.g );
		if ( alpha <= 0.0 ) continue;
		vec3 st = vec3( spot.x / rows, - spot.y / rows, window.y );
		vec2 texel = vec2( 1.0, - 1.0 ) / ( rows * uReliefFilter.y );
		${
			nulls
				? `vec4 height = textureGrad( uReliefMap, st, major * texel, minor * texel );
		value += ( 1.0 - covered ) * alpha * reliefValue( height );
		known += ( 1.0 - covered ) * alpha * height.b;`
				: 'value += ( 1.0 - covered ) * alpha * reliefValue( textureGrad( uReliefMap, st, major * texel, minor * texel ) );'
		}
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

/** Sets `at`, the place of the fragment on the ramp from its datum's zero. */
const heightGlsl = (tiles: boolean): string => `float covered = 0.0;
	float at = 0.0;
	${tiles ? 'at = rampTileValue( covered ) * uRampTiles.x + covered * uRampTiles.y;' : ''}
	at += ( 1.0 - covered ) * ( texture2D( displacementMap, vRampUv ).r * uRampMap.x + uRampMap.y );`;

const GREY = `vec3( ${new Color().setRGB(NO_DATA_GREY / 255, 0, 0, SRGBColorSpace).r.toFixed(6)} )`;

/** The same, and `known`, the part of the fragment on mapped ground. */
const knownHeightGlsl = (tiles: boolean): string => `float covered = 0.0;
	float known = 0.0;
	float at = 0.0;
	${tiles ? 'at = rampTileValue( covered, known ) * uRampTiles.x + known * uRampTiles.y;' : ''}
	vec2 height = texture2D( displacementMap, vRampUv ).rg;
	height.r -= ( 1.0 - height.g ) * uRampNull;
	at += ( 1.0 - covered ) * ( height.r * uRampMap.x + height.g * uRampMap.y );
	known += ( 1.0 - covered ) * height.g;
	if ( known < 0.004 ) return ${GREY};
	at /= known;`;

const pars = (tiles: boolean, nulls: boolean): string => /* glsl */ `
uniform sampler2D displacementMap;
uniform sampler2D uRampColours;
uniform vec2 uRampMap;
uniform vec2 uRampTiles;
uniform vec2 uRampDatum;
varying vec2 vRampUv;${nulls ? '\nuniform float uRampNull;' : ''}
${DATUM_GLSL}
${tiles ? tileHeight(nulls) : ''}
vec3 rampColour() {
	${nulls ? knownHeightGlsl(tiles) : heightGlsl(tiles)}
	at -= datumRadius( uRampDatum, vRampUv.y );
	// The ends of the scale are on the middle of the end texels.
	float u = ( clamp( at, 0.0, 1.0 ) * ${(RAMP_SIZE - 1).toFixed(1)} + 0.5 ) / ${RAMP_SIZE.toFixed(1)};
	${
		nulls
			? `return mix( ${GREY}, texture2D( uRampColours, vec2( u, 0.5 ) ).rgb, known );`
			: 'return texture2D( uRampColours, vec2( u, 0.5 ) ).rgb;'
	}
}
`;

function attach(material: MeshStandardMaterial): ReliefRamp {
	const ramp: ReliefRamp = {
		scale: undefined,
		nulls: false,
		uniforms: {
			uRampColours: { value: null },
			uRampMap: { value: new Vector2() },
			uRampTiles: { value: new Vector2() },
			uRampDatum: { value: new Vector2() },
			uRampNull: {
				get value() {
					return (material.displacementMap?.userData.nullTexel as number | undefined) ?? 0;
				}
			}
		}
	};
	material.userData.reliefRamp = ramp;
	chainShaderHook(
		material,
		() => (ramp.scale ? (ramp.nulls ? 'reliefRampNulls' : 'reliefRamp') : 'reliefRampOff'),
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
				.replace(
					'#include <map_pars_fragment>',
					`#include <map_pars_fragment>\n${pars(tiles, ramp.nulls)}`
				)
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
	ramp.nulls = meta?.null_km !== undefined;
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
