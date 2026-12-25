import { host } from '#lib/host.ts';
import { tilePath } from './tile-path';

/** Root of the data export, as the host configured it. */
export function dataBase(): string {
	return host().dataUrl;
}

/** Root of the image export; its own origin in production so the
 *  frequently-redeployed data tree stays small. */
export function imagesBase(): string {
	return host().imagesUrl;
}

/** Root of the surface tile pyramids; empty where this host serves none. */
export function tilesBase(): string {
	return host().tilesUrl;
}

/** Folder of a pyramid on the tile host, or of one frame of it: `frame` is
 *  from 1, the frames dividing the year into equal parts from January, or the
 *  `YYYYMMDDHH` id of a cloud snapshot. */
export function tileRoot(tiles: { id: string }, frame?: number | string): string {
	const folder = frame === undefined ? '' : `${String(frame).padStart(2, '0')}/`;
	return `${tilesBase()}/v1/tiles/${tiles.id}/${folder}`;
}

/**
 * URL of one tile of a pyramid. The pyramid's own version rides along, so a
 * rebuilt pyramid is never served from cache.
 */
export function tileUrl(
	tiles: { id: string; version: string },
	cap: '' | 'north' | 'south',
	level: number,
	x: number,
	y: number,
	frame?: number | string
): string {
	return `${tileRoot(tiles, frame)}${tilePath(cap, level, x, y)}?v=${tiles.version}`;
}

/** URL of a file of the buildings and trees that stand on the ground of `patch`. */
export function structureUrl(
	patch: { id: string; structures: { version: string } },
	file: string
): string {
	return `${tilesBase()}/v1/structures/${patch.id}/${file}?v=${patch.structures.version}`;
}

/**
 * Per-content-class cache-busting tokens from `metadata.json → versions`.
 * Populated once metadata resolves (see `fetchMetadata`); every versioned
 * fetch is downstream of that, so the map is set before any `versionedUrl`.
 */
let versions: Record<string, string> = {};

export function setDataVersions(v: Record<string, string> | undefined): void {
	versions = v ?? {};
}

/** The live per-class version tokens. The version-skew watcher compares these
 *  against a freshly-fetched metadata.json to detect a redeploy mid-session. */
export function getDataVersions(): Record<string, string> {
	return versions;
}

/**
 * Data URL with its content class's cache-busting token appended as `?v=`,
 * for files under an immutable `Cache-Control` rule. Roots on the
 * revalidating default build straight off `dataBase()` instead.
 */
export function versionedUrl(path: string, cls: string): string {
	return buildVersionedUrl(dataBase(), path, cls);
}

/** Like `versionedUrl` but against the images origin (always the `images`
 *  content class). */
export function versionedImageUrl(path: string): string {
	return buildVersionedUrl(imagesBase(), path, 'images');
}

function buildVersionedUrl(base: string, path: string, cls: string): string {
	const token = versions[cls];
	if (!token) {
		// Before metadata resolves, or on a legacy export: an unversioned URL
		// risks a stale cache entry under the immutable header, so surface it.
		console.error(`versionedUrl: missing '${cls}' token for ${path}`);
		return `${base}${path}`;
	}
	return `${base}${path}?v=${token}`;
}
