import { NoColorSpace, RedFormat, Texture, UnsignedByteType, type WebGLRenderer } from 'three';
import { FIRST_TILE_LEVEL, neededLevel } from '#lib/scene/lod/tile-window.ts';
import { currentGraphics } from '#lib/scene/graphics.ts';
import type { GroundInView } from '#lib/scene/lod/ground-in-view.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { CloudNode, CloudTilesBlock } from './clouds';
import { CLOUD_TIER_GLSL, decodeStack } from './cloud-stack';
import {
	type LoadedTile,
	type TileKind,
	chainLength,
	createChain,
	disposeChain,
	finestLevelAt,
	horizonOf,
	restChain,
	updateChain
} from './tile-chain';
import { hookChain, layerGlsl, tilesDrawable } from './tile-overlay';

/**
 * Cloud tiles over the low tier of a cloud layer. A tile is grey: its value is
 * the opacity of the cloud, which is white. Each snapshot is a pyramid of its
 * own. A tile of the stacked set has the height of the cloud tops under the
 * opacity (`cloud-stack.ts`). Its chain holds them only while a reader asks
 * for them.
 */

/** A snapshot that shows for less time than this is part of a time-lapse,
 *  which the tiers serve: its tiles would not be in before the next one. */
const TIME_LAPSE_MS = 5000;

/** `cloudTexel`, for the clouds and for the ground in their shadow: the tiles
 *  at anchor + off over the texel of the tier there, as colour and opacity.
 *  `cloudTier` turns a raw texel of the tier into the same. */
export const CLOUD_PARS = /* glsl */ `
${CLOUD_TIER_GLSL}
${layerGlsl('CloudTile', 'cloudTileLayer')}
vec4 cloudTexel( vec3 off, vec4 tier ) {
	float covered;
	float carried;
	float opacity = cloudTileLayer( off, tier.aaa, covered, carried ).r;
	return vec4( mix( tier.rgb, vec3( 1.0 ), covered ), opacity );
}
`;

/** `cloudTexel` that also gives `top`, the share of `height_km` of the cloud
 *  tops: of the tiles where they cover, of `tierTop` where not. */
export const CLOUD_TOP_PARS = /* glsl */ `
${CLOUD_TIER_GLSL}
${layerGlsl('CloudTile', 'cloudTileLayer', true)}
vec4 cloudTexel( vec3 off, vec4 tier, float tierTop, out float top ) {
	float covered;
	float carried;
	float opacity = cloudTileLayer( off, tier.aaa, covered, carried, top ).r;
	top += ( 1.0 - covered ) * tierTop;
	return vec4( mix( tier.rgb, vec3( 1.0 ), covered ), opacity );
}
`;

const CLOUD_FRAGMENT = /* glsl */ `
#ifdef USE_MAP
	diffuseColor *= cloudTexel( vCloudTileOff, cloudTier( texture2D( map, vMapUv ) ) );
#endif
`;

async function loadCloudTile(url: string, signal: AbortSignal): Promise<LoadedTile> {
	const response = await fetch(url, { signal });
	if (!response.ok) throw new Error(`tile ${response.status}`);
	const bitmap = await createImageBitmap(await response.blob(), {
		imageOrientation: 'flipY',
		colorSpaceConversion: 'none'
	});
	const texture = new Texture(bitmap);
	texture.format = RedFormat;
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

/** A stacked tile's opacity, and its height where `heights`. */
async function loadStackTile(
	url: string,
	signal: AbortSignal,
	heights: boolean
): Promise<LoadedTile> {
	const response = await fetch(url, { signal });
	if (!response.ok) throw new Error(`tile ${response.status}`);
	const halves = await decodeStack(await response.blob(), heights);
	const plane = (bitmap: ImageBitmap) => {
		const texture = new Texture(bitmap);
		texture.format = RedFormat;
		texture.flipY = false;
		texture.generateMipmaps = false;
		return texture;
	};
	const texture = plane(halves.opacity);
	const height = halves.height && plane(halves.height);
	return {
		texture,
		heights: height,
		release() {
			texture.dispose();
			height?.dispose();
			halves.opacity.close();
			halves.height?.close();
		}
	};
}

const GREY = { format: RedFormat, type: UnsignedByteType, colorSpace: NoColorSpace } as const;

export const CLOUD_TILES: TileKind = { ...GREY, load: loadCloudTile };

/** Tiles of a layer with heights: the opacity alone, or with the heights. */
const STACK_TILES: TileKind = {
	...GREY,
	load: (url, signal) => loadStackTile(url, signal, false)
};
const STACK_HEIGHT_TILES: TileKind = {
	...GREY,
	heights: true,
	load: (url, signal) => loadStackTile(url, signal, true)
};

/** The kind of the tiles of `node`. `heights`: hold their heights, where they have them. */
export function cloudTileKind(node: CloudNode, heights: boolean): TileKind {
	if (!node.heightKm) return CLOUD_TILES;
	return heights ? STACK_HEIGHT_TILES : STACK_TILES;
}

/** Whether `tiles`, the pyramids of the set of snapshot `frame`, carry its
 *  detail, so the low tier is enough under them. `frame` is the one due now;
 *  call once a frame. */
export function cloudTilesServe(
	node: CloudNode,
	frame: string | undefined,
	tiles: CloudTilesBlock | undefined,
	now: number,
	invalidate: () => void
): boolean {
	if (frame !== node.dueFrame) {
		node.timeLapse = node.dueSince !== undefined && now - node.dueSince < TIME_LAPSE_MS;
		node.dueFrame = frame;
		node.dueSince = now;
		clearTimeout(node.settleTimer);
		// A stopped clock draws no frame that would notice the end of the lapse.
		if (node.timeLapse) node.settleTimer = setTimeout(invalidate, TIME_LAPSE_MS);
	} else if (node.timeLapse && now - (node.dueSince ?? now) >= TIME_LAPSE_MS) {
		node.timeLapse = false;
	}
	return (
		!!frame &&
		!node.timeLapse &&
		!!tiles &&
		frame >= tiles.since &&
		tilesDrawable(tiles) &&
		!node.tileChain?.dead
	);
}

/** 1 where the shell draws the bundle's grey tier. 0 for an RGBA picture: a
 *  tier of the older layout, or a host's own picture. */
export function cloudTierGrey(node: CloudNode | null | undefined): number {
	return node?.material.map?.format === RedFormat ? 1 : 0;
}

/** Hook the tiles into the shell. Its tier read goes through the hook too, so
 *  a grey tier hooks it at once. */
export function hookClouds(node: CloudNode): void {
	if (node.tileChain) return;
	const chain = createChain(cloudTileKind(node, false));
	// Read at each draw: a host's picture can replace the tier at any time.
	const grey = {
		get value() {
			return cloudTierGrey(node);
		}
	};
	hookChain(node.material, 'cloudTiles', 'CloudTile', chain, { uCloudTierGrey: grey }, (shader) =>
		shader
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${CLOUD_PARS}`)
			.replace('#include <map_fragment>', CLOUD_FRAGMENT)
	);
	node.tileChain = chain;
}

/** Per-frame: keep the tile windows of the body's clouds on `inView`, the
 *  nearest ground in view. `serve` is what `cloudTilesServe` gave for this frame.
 *  `heights`: the windows hold the heights too, where the tiles have them. */
export function updateCloudTiles(
	bo: BodyObjects,
	inView: GroundInView | undefined,
	renderer: WebGLRenderer,
	projScale: number,
	serve: boolean,
	heights: boolean,
	invalidate: () => void
): void {
	const node = bo.clouds;
	if (!node) return;
	const tiles = node.tiles;
	// The tiles are of the tier that is drawn, which can be behind the one due.
	const frame = node.textureFrame;
	const ready = serve && node.mesh.visible && !!tiles && !!frame && frame >= tiles.since;
	const ground = ready ? inView : undefined;
	const over = ground?.over;
	let level = -1;
	if (tiles && ground && over) {
		const finest = finestLevelAt(node.tileChain, tiles, over);
		level = neededLevel(bo.radiusScene, ground.range, projScale, finest);
	}
	if (!tiles || !over || level < FIRST_TILE_LEVEL) {
		if (node.tileChain) restChain(node.tileChain, performance.now());
		return;
	}
	hookClouds(node);
	const chain = node.tileChain;
	if (!chain) return;
	// Another kind starts the store over.
	chain.kind = cloudTileKind(node, heights);
	updateChain(
		chain,
		tiles,
		chainLength(tiles, currentGraphics().surfaceWindows),
		level,
		over,
		bo.radiusScene,
		horizonOf(bo),
		frame,
		renderer,
		invalidate
	);
}

/** Free what the tiles of a cloud layer hold. */
export function disposeCloudTiles(node: CloudNode): void {
	clearTimeout(node.settleTimer);
	if (node.tileChain) disposeChain(node.tileChain);
}
