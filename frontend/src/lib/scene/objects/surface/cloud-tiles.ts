import {
	NoColorSpace,
	type PerspectiveCamera,
	RedFormat,
	Texture,
	UnsignedByteType,
	type WebGLRenderer
} from 'three';
import { FIRST_TILE_LEVEL, neededLevel } from '#lib/scene/lod/tile-window.ts';
import { currentGraphics } from '#lib/scene/graphics.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { CloudNode } from './clouds';
import {
	type LoadedTile,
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
import { hookChain, layerGlsl, tilesDrawable } from './tile-overlay';

/**
 * Cloud tiles over the low tier of a cloud layer. A tile is grey: its value is
 * the opacity of the cloud. Each snapshot is a pyramid of its own.
 */

/** A snapshot that shows for less time than this is part of a time-lapse,
 *  which the tiers serve: its tiles would not be in before the next one. */
const TIME_LAPSE_MS = 5000;

/** `cloudTexel`, for the clouds and for the ground in their shadow: the tiles
 *  at anchor + off over the texel of the tier there. */
export const CLOUD_PARS = /* glsl */ `
${layerGlsl('CloudTile', 'cloudTileLayer')}
vec4 cloudTexel( vec3 off, vec4 tier ) {
	float covered;
	float carried;
	float opacity = cloudTileLayer( off, tier.aaa, covered, carried ).r;
	// The browser decodes a tier with its white multiplied by its opacity.
	vec3 white = sRGBTransferEOTF( vec4( vec3( opacity ), 1.0 ) ).rgb;
	return vec4( mix( tier.rgb, white, covered ), opacity );
}
`;

const CLOUD_FRAGMENT = /* glsl */ `
#ifdef USE_MAP
	diffuseColor *= cloudTexel( vCloudTileOff, texture2D( map, vMapUv ) );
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

export const CLOUD_TILES: TileKind = {
	format: RedFormat,
	type: UnsignedByteType,
	colorSpace: NoColorSpace,
	load: loadCloudTile
};

/** Whether the tiles of snapshot `frame` carry the detail, so the low tier is
 *  enough under them. `frame` is the one due now; call once a frame. */
export function cloudTilesServe(
	node: CloudNode,
	frame: string | undefined,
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
		!!node.tiles &&
		frame >= node.tiles.since &&
		tilesDrawable(node.tiles) &&
		!node.tileChain?.dead
	);
}

function hookClouds(node: CloudNode): void {
	const chain = createChain(CLOUD_TILES);
	hookChain(node.material, 'cloudTiles', 'CloudTile', chain, {}, (shader) =>
		shader
			.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${CLOUD_PARS}`)
			.replace('#include <map_fragment>', CLOUD_FRAGMENT)
	);
	node.tileChain = chain;
}

/** Per-frame: keep the tile windows of the body's clouds on the ground under
 *  the camera. `serve` is what `cloudTilesServe` gave for this frame. */
export function updateCloudTiles(
	bo: BodyObjects,
	camera: PerspectiveCamera,
	renderer: WebGLRenderer,
	projScale: number,
	serve: boolean,
	invalidate: () => void
): void {
	const node = bo.clouds;
	if (!node) return;
	const tiles = node.tiles;
	// The tiles are of the tier that is drawn, which can be behind the one due.
	const frame = node.textureFrame;
	const ready = serve && node.mesh.visible && !!tiles && !!frame && frame >= tiles.since;
	const over = ready && bo.mesh ? pointUnderCamera(bo.mesh, camera) : undefined;
	let level = -1;
	if (tiles && over) {
		const finest = finestLevelAt(node.tileChain, tiles, over);
		level = neededLevel(bo.radiusScene, bo.cachedDist, projScale, finest);
	}
	if (!tiles || !over || level < FIRST_TILE_LEVEL) {
		if (node.tileChain) restChain(node.tileChain, performance.now());
		return;
	}
	if (!node.tileChain) hookClouds(node);
	const chain = node.tileChain;
	if (!chain) return;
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
