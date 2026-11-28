import {
	type MeshStandardMaterial,
	type PerspectiveCamera,
	RGBAFormat,
	SRGBColorSpace,
	Texture,
	UnsignedByteType,
	type Vector3,
	type WebGLRenderer
} from 'three';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { opaqueWebpBlob } from '#lib/fetch/webp-opaque.ts';
import { textureAllowed } from '#lib/host.ts';
import { FIRST_TILE_LEVEL, WINDOW_TILES, neededLevel } from '#lib/scene/lod/tile-window.ts';
import { maxTileWindows } from '#lib/scene/render-tier.ts';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects, TilesBlock } from '#lib/scene/types.ts';
import {
	MAX_DRAWN,
	TILE_CHAIN_GLSL,
	type LoadedTile,
	type TileChain,
	type TileKind,
	chainLength,
	createChain,
	disposeChain,
	finestLevelAt,
	horizonOf,
	pointUnderCamera,
	restChain,
	updateChain
} from './tile-chain';
import { probeTileAlpha, tileAlphaKept } from './tile-alpha';

/**
 * Surface tiles drawn over a body's whole-globe map, from the first distance
 * at which the screen needs more than its low tier.
 *
 * The map stays bound as it is. On top of it sits a chain of tile windows
 * (see `tile-chain.ts`). A fragment blends the two windows on either side of
 * the level its own footprint asks for, and takes the map where no window
 * covers it or a tile is missing.
 *
 * A pyramid with `alpha: 'specular'` holds the water mask in the alpha of its
 * tiles. The shader then gives that mask to the specular patch in place of
 * the whole-globe mask, where the tiles cover the fragment.
 */

export interface TileOverlay {
	material: MeshStandardMaterial;
	chain: TileChain;
	water: { value: number };
}

const PARS = /* glsl */ `
#define SURFACE_TILES
varying vec3 vTileOff;
uniform float uTileWater;
float tileWater = 0.0;
float tileCovered = 0.0;
uniform sampler2DArray uTileMap;
uniform sampler2DArray uTileMask;
uniform vec4 uTileGrid[ ${MAX_DRAWN} ];
uniform vec4 uTileWindow[ ${MAX_DRAWN} ];
uniform vec2 uTileHome[ ${MAX_DRAWN} ];
uniform vec3 uTileAnchor;
uniform vec2 uTileFilter;
${TILE_CHAIN_GLSL}
vec3 tileColour( vec3 below ) {
	if ( uTileWindow[ 0 ].w < 0.5 ) return below;
	mat3x2 map;
	mat3x2 cap;
	float side;
	tileChartsFrom( uTileAnchor, vTileOff, map, cap, side );

	float rows = ${WINDOW_TILES.toFixed(1)};
	vec3 colour = vec3( 0.0 );
	float water = 0.0;
	float covered = 0.0;
	for ( int i = 0; i < ${MAX_DRAWN}; i ++ ) {
		vec4 window = uTileWindow[ i ];
		if ( window.w < 0.5 ) break;
		vec2 spot;
		vec2 major;
		vec2 minor;
		float alpha = tileWindowWeight( map, cap, side, window, uTileGrid[ i ], uTileHome[ i ], uTileFilter, spot, major, minor );
		if ( alpha <= 0.0 ) continue;
		ivec3 slot = ivec3( int( mod( spot.x, rows ) ), int( mod( spot.y, rows ) ), int( window.y ) );
		alpha *= texelFetch( uTileMask, slot, 0 ).r;
		if ( alpha <= 0.0 ) continue;

		vec3 st = vec3( spot.x / rows, - spot.y / rows, window.y );
		vec2 texel = vec2( 1.0, - 1.0 ) / ( rows * uTileFilter.y );
		vec4 texelTile = textureGrad( uTileMap, st, major * texel, minor * texel );
		colour += ( 1.0 - covered ) * alpha * texelTile.rgb;
		water += ( 1.0 - covered ) * alpha * texelTile.a;
		covered += ( 1.0 - covered ) * alpha;
		if ( covered > 0.995 ) break;
	}
	tileWater = water * uTileWater;
	tileCovered = covered * uTileWater;
	return colour + ( 1.0 - covered ) * below;
}
// The part of the fragment under water, from the tiles where they cover it.
float tileWaterOver( float below ) {
	return tileWater + ( 1.0 - tileCovered ) * below;
}
`;

const MAP_FRAGMENT = /* glsl */ `
#ifdef USE_MAP
	vec4 sampledDiffuseColor = texture2D( map, vMapUv );
	sampledDiffuseColor.rgb = tileColour( sampledDiffuseColor.rgb );
	diffuseColor *= sampledDiffuseColor;
#endif
`;

async function loadColourTile(url: string, signal: AbortSignal): Promise<LoadedTile> {
	const response = await fetch(url, { signal });
	if (!response.ok) throw new Error(`tile ${response.status}`);
	const blob = (await probeTileAlpha()) ? await response.blob() : await opaqueWebpBlob(response);
	// Flipped at decode: a bitmap ignores the upload's flip flag.
	const bitmap = await createImageBitmap(blob, {
		imageOrientation: 'flipY',
		premultiplyAlpha: 'none',
		colorSpaceConversion: 'none'
	});
	const texture = new Texture(bitmap);
	texture.colorSpace = SRGBColorSpace;
	texture.flipY = false;
	texture.generateMipmaps = false;
	return {
		texture,
		release() {
			texture.dispose();
			bitmap.close();
		}
	};
}

const COLOUR_TILES: TileKind = {
	format: RGBAFormat,
	type: UnsignedByteType,
	colorSpace: SRGBColorSpace,
	load: loadColourTile
};

function createOverlay(material: MeshStandardMaterial): TileOverlay {
	const chain = createChain(COLOUR_TILES);
	const water = { value: 0 };
	chainShaderHook(material, 'surfaceTiles', (shader) => {
		Object.assign(shader.uniforms, {
			uTileWater: water,
			uTileMap: chain.uniforms.map,
			uTileMask: chain.uniforms.mask,
			uTileGrid: chain.uniforms.grid,
			uTileWindow: chain.uniforms.window,
			uTileHome: chain.uniforms.home,
			uTileAnchor: chain.uniforms.anchor,
			uTileFilter: chain.uniforms.filter
		});
		shader.vertexShader = shader.vertexShader
			.replace(
				'#include <common>',
				'#include <common>\nvarying vec3 vTileOff;\nuniform vec3 uTileAnchor;'
			)
			.replace(
				'#include <begin_vertex>',
				'#include <begin_vertex>\nvTileOff = position - uTileAnchor;'
			);
		shader.fragmentShader = shader.fragmentShader
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${PARS}`)
			.replace('#include <map_fragment>', MAP_FRAGMENT);
	});
	return { material, chain, water };
}

/** Free a body's tile windows. The shader hook stays, switched off. */
export function disposeTileOverlay(bo: BodyObjects): void {
	if (bo.tileOverlay) disposeChain(bo.tileOverlay.chain);
}

/** Whether surface tiles draw at all: they need a tile host, and memory this
 *  device does not always have. */
export function surfaceTilesEnabled(): boolean {
	return tilesBase() !== '' && maxTileWindows() > 0;
}

/** Whether this embed draws the pyramid `tiles` on this device. A body can
 *  still rule it out. */
export function tilesDrawable(tiles: TilesBlock | undefined): boolean {
	return (
		!!tiles &&
		tiles.max_level >= FIRST_TILE_LEVEL &&
		surfaceTilesEnabled() &&
		textureAllowed(tiles.distribution)
	);
}

/** Whether tiles carry this body's surface detail, so the largest whole-globe
 *  tier need not load. False once the tile host has failed it, and for a
 *  shape model, which takes the sphere's map and no windows. */
export function tilesServe(bo: BodyObjects): boolean {
	return tilesDrawable(bo.surfaceTiles) && !bo.model && !bo.tileOverlay?.chain.dead;
}

/**
 * Per-frame: keep `bo`'s tile windows on the ground under the camera, at the
 * levels the screen needs. `projScale` is in device pixels. `drawable` is
 * false where the surface map must not be touched (hidden, replaced by a
 * host's picture).
 */
export function updateTileOverlay(
	bo: BodyObjects,
	camera: PerspectiveCamera,
	renderer: WebGLRenderer,
	projScale: number,
	drawable: boolean,
	invalidate: () => void
): void {
	const tiles = bo.surfaceTiles;
	const mesh = bo.mesh;
	const material = mesh?.material as MeshStandardMaterial | undefined;
	let over: Vector3 | undefined;
	let level = -1;
	if (tiles && mesh && material?.map && drawable && tilesServe(bo)) {
		over = pointUnderCamera(mesh, camera);
		const finest = finestLevelAt(bo.tileOverlay?.chain, tiles, over);
		level = neededLevel(bo.radiusScene, bo.cachedDist, projScale, finest);
	}

	if (!tiles || !over || !material || level < FIRST_TILE_LEVEL) {
		if (bo.tileOverlay) restChain(bo.tileOverlay.chain, performance.now());
		return;
	}

	// A rebuilt mesh has a new material, without the hook.
	if (bo.tileOverlay && bo.tileOverlay.material !== material) {
		disposeTileOverlay(bo);
		bo.tileOverlay = undefined;
	}
	const overlay = (bo.tileOverlay ??= createOverlay(material));
	overlay.water.value = tiles.alpha === 'specular' && tileAlphaKept() ? 1 : 0;
	updateChain(
		overlay.chain,
		tiles,
		chainLength(tiles, maxTileWindows()),
		level,
		over,
		bo.radiusScene,
		horizonOf(bo),
		tiles.frames ? bo.textureFrame : undefined,
		renderer,
		invalidate
	);
}
