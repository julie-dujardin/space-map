import {
	DataTexture,
	type MeshStandardMaterial,
	type PerspectiveCamera,
	RGBAFormat,
	SRGBColorSpace,
	Texture,
	UnsignedByteType,
	Vector2,
	type Vector3,
	type WebGLRenderer
} from 'three';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { fetchTile } from '#lib/fetch/tile-fetch.ts';
import { opaqueWebpBlob } from '#lib/fetch/webp-opaque.ts';
import { textureAllowed } from '#lib/host.ts';
import {
	CAP_EDGE,
	type Chart,
	FIRST_TILE_LEVEL,
	MAP,
	SOUTH,
	WINDOW_TILES,
	chartPoint,
	neededLevel
} from '#lib/scene/lod/tile-window.ts';
import { currentGraphics } from '#lib/scene/graphics.ts';
import { maxEmissiveWindows } from '#lib/scene/render-tier.ts';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import type { GroundInView } from '#lib/scene/lod/ground-in-view.ts';
import type { BodyObjects, TilesBlock } from '#lib/scene/types.ts';
import {
	MAX_DRAWN,
	TILE_CHAIN_GLSL,
	type LoadedTile,
	type TileChain,
	type TileKind,
	bindChain,
	chainLength,
	createChain,
	disposeChain,
	finestLevelAt,
	horizonOf,
	restChain,
	updateChain
} from './tile-chain';
import { nightInView } from './night-lights';
import { textureFrameForJd } from '../body/textures';
import { probeTileAlpha, tileAlphaKept } from './tile-alpha';

/**
 * Surface tiles drawn over a body's whole-globe maps, from the first distance
 * at which the screen needs more than their low tier: the colour map, and the
 * emissive map of night lights or a glow.
 *
 * The maps stay bound as they are. On top of each sits a chain of tile windows
 * (see `tile-chain.ts`). A fragment blends the two windows on either side of
 * the level its own footprint asks for, and takes the map where no window
 * covers it or a tile is missing.
 *
 * A colour pyramid with `alpha: 'specular'` holds the water mask in the alpha
 * of its tiles. The shader then gives that mask to the specular patch in place
 * of the whole-globe mask, where the tiles cover the fragment.
 *
 * The frames of a pyramid need not be those of the tiers: each picks its own
 * for the date.
 */

/** One chain of tile windows hooked into a material's shader. */
export interface TileLayer {
	material: MeshStandardMaterial;
	chain: TileChain;
}

export interface TileOverlay extends TileLayer {
	water: { value: number };
}

/**
 * The uniforms of the chain whose names start with `u${name}`, and `fn`. `fn`
 * blends the tiles at anchor + off over the map's own value. It also gives the
 * share of the fragment they cover and the alpha they carry there. With
 * `heights`, it gives the red of the height plane too, as the tiles blend it.
 * The caller adds the uncovered share of its own height. `${fn}At` does the same
 * for a fragment whose place on the charts is known.
 */
export function layerGlsl(name: string, fn: string, heights = false): string {
	return /* glsl */ `
varying vec3 v${name}Off;
uniform sampler2DArray u${name}Map;
${heights ? `uniform sampler2DArray u${name}Heights;` : ''}
uniform sampler2DArray u${name}Mask;
uniform vec4 u${name}Grid[ ${MAX_DRAWN} ];
uniform vec4 u${name}Window[ ${MAX_DRAWN} ];
uniform vec2 u${name}Home[ ${MAX_DRAWN} ];
uniform vec3 u${name}Anchor;
uniform vec2 u${name}Filter;
${TILE_CHAIN_GLSL}
vec3 ${fn}At( mat3x2 map, mat3x2 cap, float side, vec3 below, out float covered, out float carried${heights ? ', out float height' : ''} ) {
	covered = 0.0;
	carried = 0.0;
	${heights ? 'height = 0.0;' : ''}
	float rows = ${WINDOW_TILES.toFixed(1)};
	vec3 colour = vec3( 0.0 );
	for ( int i = 0; i < ${MAX_DRAWN}; i ++ ) {
		vec4 window = u${name}Window[ i ];
		if ( window.w < 0.5 ) break;
		vec2 spot;
		vec2 major;
		vec2 minor;
		float alpha = tileWindowWeight( map, cap, side, window, u${name}Grid[ i ], u${name}Home[ i ], u${name}Filter, spot, major, minor );
		if ( alpha <= 0.0 ) continue;
		ivec3 slot = ivec3( int( mod( spot.x, rows ) ), int( mod( spot.y, rows ) ), int( window.y ) );
		alpha *= texelFetch( u${name}Mask, slot, 0 ).r * tileShown( texture( u${name}Mask, vec3( spot / rows, window.y ) ).g );
		if ( alpha <= 0.0 ) continue;

		// Beside a missing tile the filter would mix in its blank slot.
		float inset = 0.5 / u${name}Filter.y;
		vec2 inside = floor( spot ) + clamp( fract( spot ), inset, 1.0 - inset );
		ivec2 past = ivec2( mod( spot + sign( spot - inside ) * inset, rows ) );
		if ( past.x != slot.x && texelFetch( u${name}Mask, ivec3( past.x, slot.yz ), 0 ).r < 0.5 ) spot.x = inside.x;
		if ( past.y != slot.y && texelFetch( u${name}Mask, ivec3( slot.x, past.y, slot.z ), 0 ).r < 0.5 ) spot.y = inside.y;

		vec3 st = vec3( spot.x / rows, - spot.y / rows, window.y );
		vec2 texel = vec2( 1.0, - 1.0 ) / ( rows * u${name}Filter.y );
		vec4 texelTile = textureGrad( u${name}Map, st, major * texel, minor * texel );
		colour += ( 1.0 - covered ) * alpha * texelTile.rgb;
		carried += ( 1.0 - covered ) * alpha * texelTile.a;
		${heights ? `height += ( 1.0 - covered ) * alpha * textureGrad( u${name}Heights, st, major * texel, minor * texel ).r;` : ''}
		covered += ( 1.0 - covered ) * alpha;
		if ( covered > 0.995 ) break;
	}
	return colour + ( 1.0 - covered ) * below;
}
vec3 ${fn}( vec3 off, vec3 below, out float covered, out float carried${heights ? ', out float height' : ''} ) {
	mat3x2 map = mat3x2( 0.0 );
	mat3x2 cap = mat3x2( 0.0 );
	float side = 1.0;
	if ( u${name}Window[ 0 ].w > 0.5 ) tileChartsFrom( u${name}Anchor, off, map, cap, side );
	return ${fn}At( map, cap, side, below, covered, carried${heights ? ', height' : ''} );
}
`;
}

const COLOUR_PARS = /* glsl */ `
#define SURFACE_TILES
uniform float uTileWater;
float tileWater = 0.0;
float tileCovered = 0.0;
${layerGlsl('Tile', 'tileLayer')}
vec3 tileColour( vec3 below ) {
	float covered;
	float water;
	vec3 colour = tileLayer( vTileOff, below, covered, water );
	tileWater = water * uTileWater;
	tileCovered = covered * uTileWater;
	return colour;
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

const EMISSIVE_PARS = layerGlsl('EmissiveTile', 'emissiveTileLayer');

// The night lights' gate comes after this, so it covers the tiles too.
const EMISSIVE_FRAGMENT = /* glsl */ `
#ifdef USE_EMISSIVEMAP
	float emissiveCovered;
	float emissiveCarried;
	vec4 emissiveColor = texture2D( emissiveMap, vEmissiveMapUv );
	totalEmissiveRadiance *= emissiveTileLayer( vEmissiveTileOff, emissiveColor.rgb, emissiveCovered, emissiveCarried );
#endif
`;

async function loadColourTile(url: string, signal: AbortSignal): Promise<LoadedTile> {
	const response = await fetchTile(url, signal);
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

/** Hook a chain into `material`: its uniforms under `u${name}`, its varying
 *  `v${name}Off`, and `fragment` for the rest of the fragment shader. */
export function hookChain(
	material: MeshStandardMaterial,
	mod: string,
	name: string,
	chain: Pick<TileChain, 'uniforms'>,
	uniforms: Record<string, { value: unknown }>,
	fragment: (shader: string) => string
): void {
	chainShaderHook(material, mod, (shader) => {
		Object.assign(shader.uniforms, uniforms, {
			[`u${name}Map`]: chain.uniforms.map,
			[`u${name}Heights`]: chain.uniforms.heights,
			[`u${name}Mask`]: chain.uniforms.mask,
			[`u${name}Grid`]: chain.uniforms.grid,
			[`u${name}Window`]: chain.uniforms.window,
			[`u${name}Home`]: chain.uniforms.home,
			[`u${name}Anchor`]: chain.uniforms.anchor,
			[`u${name}Filter`]: chain.uniforms.filter
		});
		shader.vertexShader = shader.vertexShader
			.replace(
				'#include <common>',
				`#include <common>\nvarying vec3 v${name}Off;\nuniform vec3 u${name}Anchor;`
			)
			.replace(
				'#include <begin_vertex>',
				`#include <begin_vertex>\nv${name}Off = position - u${name}Anchor;`
			);
		shader.fragmentShader = fragment(shader.fragmentShader);
	});
}

function createOverlay(material: MeshStandardMaterial): TileOverlay {
	const chain = createChain(COLOUR_TILES);
	const water = { value: 0 };
	hookChain(material, 'surfaceTiles', 'Tile', chain, { uTileWater: water }, (fragment) =>
		fragment
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${COLOUR_PARS}`)
			.replace('#include <map_fragment>', MAP_FRAGMENT)
	);
	return { material, chain, water };
}

/** The ground's own picture on what stands on the ground: roofs and trees. */
export interface GroundPhoto {
	material: MeshStandardMaterial;
	tiles: TileChain['uniforms'];
	/** What `tiles` holds where the ground draws no windows. */
	idle: TileChain['uniforms'];
	map: { value: Texture };
	/** 0 where the places are on the map, else 1 on the north cap and -1 on the south. */
	side: { value: number };
	/** The windows' anchor on that chart, as fractions of it. */
	anchor: { value: Vector2 };
	/** From there to the point that the `photo` attribute counts from. */
	from: { value: Vector2 };
}

const PHOTO_PARS = /* glsl */ `
varying vec2 vPhoto;
uniform sampler2D uPhotoMap;
uniform vec2 uPhotoAnchor;
uniform float uPhotoSide;
${layerGlsl('Tile', 'tileLayer')}
vec3 groundPhoto() {
	vec2 at = uPhotoAnchor + vPhoto;
	mat3x2 here = mat3x2( vPhoto, dFdx( vPhoto ), dFdy( vPhoto ) );
	// Outside every window of the chart that the place is not on: off the edge
	// of a cap, and with too wide a footprint for the map.
	mat3x2 map = mat3x2( 0.0, 0.0, 1.0, 0.0, 0.0, 1.0 );
	mat3x2 cap = mat3x2( vec2( - 10.0 ), vec2( 0.0 ), vec2( 0.0 ) );
	if ( uPhotoSide == 0.0 ) {
		map = here;
	} else {
		cap = here;
		vec2 plane = ( at - 0.5 ) * ${(2 * CAP_EDGE).toFixed(8)};
		float drop = 2.0 * atan( length( plane ) ) / PI;
		at = vec2( atan( uPhotoSide * plane.y, - plane.x ) / ( 2.0 * PI ), uPhotoSide > 0.0 ? drop : 1.0 - drop );
	}
	// The place in the map wraps to the east of 180 degrees.
	vec3 below = texture2D( uPhotoMap, vec2( fract( at.x ), 1.0 - at.y ) ).rgb;
	float covered;
	float carried;
	return tileLayerAt( map, cap, uPhotoSide, below, covered, carried );
}
`;

/** For a ground of one colour: an empty sampler reads black. */
const WHITE = new DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
WHITE.needsUpdate = true;

/** Colour `material` by the ground's picture, at the place its geometry's
 *  `photo` attribute gives: fractions of a chart, from a point of the caller's. */
export function attachGroundPhoto(material: MeshStandardMaterial): GroundPhoto {
	const photo: GroundPhoto = {
		material,
		tiles: createChain(COLOUR_TILES).uniforms,
		idle: createChain(COLOUR_TILES).uniforms,
		map: { value: WHITE },
		side: { value: 0 },
		anchor: { value: new Vector2() },
		from: { value: new Vector2() }
	};
	const uniforms = {
		uPhotoMap: photo.map,
		uPhotoSide: photo.side,
		uPhotoAnchor: photo.anchor,
		uPhotoFrom: photo.from
	};
	hookChain(material, 'groundPhoto', 'Tile', { uniforms: photo.tiles }, uniforms, (fragment) =>
		fragment
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${PHOTO_PARS}`)
			.replace('#include <map_fragment>', 'diffuseColor.rgb *= groundPhoto();')
	);
	chainShaderHook(material, 'groundPhotoPlace', (shader) => {
		shader.vertexShader = shader.vertexShader
			.replace(
				'#include <common>',
				'#include <common>\nattribute vec2 photo;\nuniform vec2 uPhotoFrom;\nvarying vec2 vPhoto;'
			)
			.replace('#include <begin_vertex>', '#include <begin_vertex>\nvPhoto = photo + uPhotoFrom;');
	});
	return photo;
}

/** Per-frame, after {@link updateTileOverlay}: read the picture `bo`'s ground
 *  has now. `from` is the point of `chart` that the `photo` attribute counts from. */
export function updateGroundPhoto(
	photo: GroundPhoto,
	bo: BodyObjects,
	chart: Chart,
	from: { x: number; y: number }
): void {
	const ground = bo.mesh!.material as MeshStandardMaterial;
	photo.map.value = ground.map ?? WHITE;
	photo.material.color.copy(ground.color);
	bindChain(photo.tiles, bo.tileOverlay?.chain.uniforms ?? photo.idle);
	const { x, y, z } = photo.tiles.anchor.value;
	const range = Math.hypot(x, y, z);
	photo.side.value = chart === MAP ? 0 : chart === SOUTH ? -1 : 1;
	const at = chartPoint(chart, x / range, y / range, z / range);
	photo.anchor.value.set(at.x, at.y);
	photo.from.value.set(from.x - at.x, from.y - at.y);
}

function createEmissiveLayer(material: MeshStandardMaterial): TileLayer {
	const chain = createChain(COLOUR_TILES);
	hookChain(material, 'emissiveTiles', 'EmissiveTile', chain, {}, (fragment) =>
		fragment
			.replace(
				'#include <emissivemap_pars_fragment>',
				`#include <emissivemap_pars_fragment>\n${EMISSIVE_PARS}`
			)
			.replace('#include <emissivemap_fragment>', EMISSIVE_FRAGMENT)
	);
	return { material, chain };
}

/** Free a body's tile windows. The shader hooks stay, switched off. */
export function disposeTileOverlay(bo: BodyObjects): void {
	if (bo.tileOverlay) disposeChain(bo.tileOverlay.chain);
	if (bo.emissiveTiles) disposeChain(bo.emissiveTiles.chain);
}

/** Whether surface tiles draw at all: they need a tile host, and memory this
 *  device does not always have. */
export function surfaceTilesEnabled(): boolean {
	return tilesBase() !== '' && currentGraphics().surfaceWindows > 0;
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
 * Per-frame: keep `bo`'s tile windows on `inView`, the nearest ground in view,
 * at the levels the screen needs. `projScale` is in device pixels. `drawable` is
 * false where the surface map must not be touched (hidden, replaced by a
 * host's picture). `jd` picks the frame of a map with frames.
 */
export function updateTileOverlay(
	bo: BodyObjects,
	inView: GroundInView | undefined,
	camera: PerspectiveCamera,
	renderer: WebGLRenderer,
	projScale: number,
	drawable: boolean,
	jd: number,
	invalidate: () => void
): void {
	const material = bo.mesh?.material as MeshStandardMaterial | undefined;
	// A shape model takes the sphere's maps and no windows.
	const ground = material && !bo.model ? inView : undefined;
	const over = ground?.over;
	const range = ground?.range ?? 0;
	updateColour(bo, material, over, range, drawable, renderer, projScale, jd, invalidate);
	updateEmissive(bo, camera, material, over, range, renderer, projScale, invalidate);
}

function updateColour(
	bo: BodyObjects,
	material: MeshStandardMaterial | undefined,
	over: Vector3 | undefined,
	range: number,
	drawable: boolean,
	renderer: WebGLRenderer,
	projScale: number,
	jd: number,
	invalidate: () => void
): void {
	const tiles = bo.surfaceTiles;
	let level = -1;
	if (tiles && over && material?.map && drawable && tilesServe(bo)) {
		const finest = finestLevelAt(bo.tileOverlay?.chain, tiles, over);
		level = neededLevel(bo.radiusScene, range, projScale, finest);
	}

	if (!tiles || !over || !material || level < FIRST_TILE_LEVEL) {
		if (bo.tileOverlay) restChain(bo.tileOverlay.chain, performance.now());
		return;
	}

	// A rebuilt mesh has a new material, without the hook.
	if (bo.tileOverlay && bo.tileOverlay.material !== material) {
		disposeChain(bo.tileOverlay.chain);
		bo.tileOverlay = undefined;
	}
	const overlay = (bo.tileOverlay ??= createOverlay(material));
	overlay.water.value = tiles.alpha === 'specular' && tileAlphaKept() ? 1 : 0;
	updateChain(
		overlay.chain,
		tiles,
		chainLength(tiles, currentGraphics().surfaceWindows),
		level,
		over,
		bo.radiusScene,
		horizonOf(bo),
		textureFrameForJd(jd, tiles.frames),
		renderer,
		invalidate
	);
}

/** The emissive map's windows: only while night lights can show, or for a
 *  glow, which shows on both sides. */
function updateEmissive(
	bo: BodyObjects,
	camera: PerspectiveCamera,
	material: MeshStandardMaterial | undefined,
	over: Vector3 | undefined,
	range: number,
	renderer: WebGLRenderer,
	projScale: number,
	invalidate: () => void
): void {
	const own = bo.emissive;
	const tiles = own?.tiles;
	let level = -1;
	if (
		own &&
		tiles &&
		over &&
		bo.mesh &&
		// A host's night picture can stand on the material in the map's place.
		material?.emissiveMap === own.map &&
		tilesDrawable(tiles) &&
		!bo.emissiveTiles?.chain.dead &&
		(own.layer === 'glow' || nightInView(bo.mesh, camera, horizonOf(bo)))
	) {
		const finest = finestLevelAt(bo.emissiveTiles?.chain, tiles, over);
		level = neededLevel(bo.radiusScene, range, projScale, finest);
	}

	if (!tiles || !over || !material || level < FIRST_TILE_LEVEL) {
		if (bo.emissiveTiles) restChain(bo.emissiveTiles.chain, performance.now());
		return;
	}

	if (bo.emissiveTiles && bo.emissiveTiles.material !== material) {
		disposeChain(bo.emissiveTiles.chain);
		bo.emissiveTiles = undefined;
	}
	const layer = (bo.emissiveTiles ??= createEmissiveLayer(material));
	updateChain(
		layer.chain,
		tiles,
		chainLength(tiles, maxEmissiveWindows()),
		level,
		over,
		bo.radiusScene,
		horizonOf(bo),
		undefined,
		renderer,
		invalidate
	);
}
