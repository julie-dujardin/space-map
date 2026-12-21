/**
 * Cloud-overlay layer parented to a body's mesh: a slightly larger sphere with
 * a transparent MeshStandardMaterial whose `map` carries cloud RGBA (alpha =
 * mask). Lit by the same scene lights, so terminator/dayside shading is free.
 */
import { Mesh, MeshStandardMaterial, SphereGeometry, SRGBColorSpace, Texture } from 'three';

import { versionedUrl } from '#lib/fetch/data-base.ts';
import { jdToDate } from '#lib/time/jd.ts';
import type { TextureBundleMeta, TilesBlock } from '#lib/scene/types.ts';
import { filterAnisotropic } from './anisotropy';
import type { AtmosphereParams } from './atmosphere';
import { disposeCloudTiles } from './cloud-tiles';
import type { TileChain } from './tile-chain';

/**
 * Runs of real coverage as `[firstSlot, lastSlot]` ids. Between two runs the
 * upstream published nothing, so no frame is valid there.
 */
export type CloudCoverage = [string, string][];

/** The tile pyramids of the snapshots, one each, from the snapshot `since` on. */
export type CloudTilesBlock = TilesBlock & { since: string };

/** Per-body cloud-overlay metadata — matches `clouds_block` in export/systems.py. */
export interface CloudMeta extends TextureBundleMeta {
	/** Sortable `YYYYMMDDHH` ids, ascending — only snapshots that differ from the one
	 *  before, so each is the start of the span it covers. Empty means none are available. */
	frames: string[];
	coverage?: CloudCoverage;
	tiles?: CloudTilesBlock;
}

export interface CloudNode {
	mesh: Mesh;
	material: MeshStandardMaterial;
	/** Export bundle id (e.g. `naif-399_clouds`) — base path for tier URLs.
	 *  Empty on a layer built for a host's own picture, which has no tiers. */
	id: string;
	availableTiers: string[];
	availableFrames: string[];
	availableCoverage?: CloudCoverage;
	textureTier?: string;
	textureFrame?: string;
	textureLoading?: boolean;
	lastSwapMs?: number;
	tiles?: CloudTilesBlock;
	tileChain?: TileChain;
	/** The snapshot due now, `performance.now()` since when, and whether it
	 *  came so soon after the last that the tiers serve it: see `cloud-tiles.ts`. */
	dueFrame?: string;
	dueSince?: number;
	timeLapse?: boolean;
	settleTimer?: ReturnType<typeof setTimeout>;
}

/** Clearance over the surface (multiplicative on parent scale): invisible, but enough to avoid coplanar depth-fighting. */
export const CLOUD_RADIUS_OFFSET = 1.002;

/**
 * Overlay radius over the solid body's. A deck body (Venus) has it on the
 * shell's render level, the cloud top: the usual clearance is lower than the
 * relief under it.
 */
export function cloudRadiusRatio(params: AtmosphereParams | undefined, surfaceKm: number): number {
	const deckKm = params?.referenceAltitudeKm ?? 0;
	return deckKm > 0 ? 1 + deckKm / surfaceKm : CLOUD_RADIUS_OFFSET;
}

/** Min interval between cloud-texture swaps. At high time-warp, a new 3h snapshot every render would cost fetch+decode+upload each frame. */
const CLOUD_SWAP_MIN_INTERVAL_MS = 1000;

function cloudTextureUrl(id: string, tier: string, frame: string): string {
	return versionedUrl(`/v1/textures/${id}/${tier}_${frame}.webp`, 'textures');
}

/**
 * Decode off-thread via `createImageBitmap`; `TextureLoader`'s `<img>` decode
 * visibly froze the renderer at high time-warp. Pre-flipping the bitmap lets
 * `texture.flipY = false` skip the UNPACK_FLIP_Y copy at upload. The colour
 * must come without the alpha in it: the blend multiplies by the alpha.
 */
async function fetchCloudTexture(id: string, tier: string, frame: string): Promise<Texture | null> {
	try {
		const response = await fetch(cloudTextureUrl(id, tier, frame));
		if (!response.ok) {
			throw new Error(`HTTP ${response.status}`);
		}
		const blob = await response.blob();
		const bitmap = await createImageBitmap(blob, {
			imageOrientation: 'flipY',
			premultiplyAlpha: 'none'
		});
		const texture = new Texture(bitmap);
		texture.flipY = false;
		texture.colorSpace = SRGBColorSpace;
		filterAnisotropic(texture);
		texture.needsUpdate = true;
		return texture;
	} catch (err) {
		console.warn(`Failed to load ${tier} cloud texture for ${id} @ ${frame}:`, err);
		return null;
	}
}

/** `YYYYMMDDHH` → Unix epoch ms (UTC). Frame ids are zero-padded. */
function frameIdToMs(frameId: string): number {
	const year = parseInt(frameId.slice(0, 4), 10);
	const month = parseInt(frameId.slice(4, 6), 10) - 1;
	const day = parseInt(frameId.slice(6, 8), 10);
	const hour = parseInt(frameId.slice(8, 10), 10);
	return Date.UTC(year, month, day, hour);
}

/** One upstream slot; the last frame of a coverage run holds for this long. Matches `CLOUDS_SLOT_HOURS`. */
const CLOUD_SLOT_MS = 3 * 60 * 60 * 1000;

/** Is `target` inside a run of real coverage? Without `coverage` (older export), the frame span stands in. */
function withinCoverage(target: number, frames: string[], coverage?: CloudCoverage): boolean {
	if (!coverage) {
		return target >= frameIdToMs(frames[0]) && target <= frameIdToMs(frames[frames.length - 1]);
	}
	return coverage.some(
		([from, to]) => target >= frameIdToMs(from) && target < frameIdToMs(to) + CLOUD_SLOT_MS
	);
}

/** A recording's one cloud date (JD): while set, every body wears that
 *  date's snapshot whatever the clock says. */
export const cloudHold: { jd?: number } = {};

/**
 * Pick a snapshot for `jd` (`frames` pre-sorted ascending), or for
 * {@link cloudHold}'s date while one is set.
 *
 * A frame holds until the next one is published, so in covered time the answer
 * is the last frame at or before `jd` — never the next one early, however long
 * the upstream stood still. Outside coverage there is no data: matching the
 * sim's hour-of-day keeps diurnal character instead of pinning the scene to
 * whatever frame sits at the boundary.
 */
export function cloudFrameForJd(
	jd: number,
	frames: string[],
	coverage?: CloudCoverage
): string | undefined {
	if (frames.length === 0) return undefined;
	const at = jdToDate(cloudHold.jd ?? jd);
	const target = at.getTime();
	const firstMs = frameIdToMs(frames[0]);

	if (withinCoverage(target, frames, coverage)) {
		// Binary search for the first frame after target, then step back to the
		// one holding over it; YYYYMMDDHH sorts identically to wall time.
		let lo = 0;
		let hi = frames.length;
		while (lo < hi) {
			const mid = (lo + hi) >>> 1;
			if (frameIdToMs(frames[mid]) <= target) lo = mid + 1;
			else hi = mid;
		}
		return frames[Math.max(0, lo - 1)];
	}

	// Outside the dataset — match the sim hour-of-day. `% 24` handles the wrap
	// when the sim hour rounds up past 21 (23 → 24 → slot 00).
	const simHour = at.getUTCHours();
	const slotHour = (Math.round(simHour / 3) * 3) % 24;
	const slotHourStr = String(slotHour).padStart(2, '0');
	const matching = frames.filter((f) => f.slice(8, 10) === slotHourStr);
	if (matching.length === 0) {
		// No frame at that hour anywhere — fall back to the closer boundary.
		return target < firstMs ? frames[0] : frames[frames.length - 1];
	}
	return target < firstMs ? matching[0] : matching[matching.length - 1];
}

/**
 * Build the cloud sphere as a child of `parentMesh`, load its `low`-tier
 * snapshot for `frame`. Inherits the parent's scale/quaternion so it tracks
 * the planet for free. `radiusRatio` places it over the surface. Returns null
 * on load failure.
 */
export async function loadCloudNode(
	parentMesh: Mesh,
	parentRadiusScene: number,
	meta: CloudMeta,
	frame: string,
	radiusRatio = CLOUD_RADIUS_OFFSET
): Promise<CloudNode | null> {
	const texture = await fetchCloudTexture(meta.id, 'low', frame);
	if (!texture) return null;
	const node = mountCloudSphere(parentMesh, parentRadiusScene, texture, radiusRatio);
	node.id = meta.id;
	node.availableTiers = meta.tiers;
	node.availableFrames = meta.frames;
	node.availableCoverage = meta.coverage;
	node.tiles = meta.tiles;
	node.textureTier = 'low';
	node.textureFrame = frame;
	return node;
}

/**
 * Build the sphere itself round `parentMesh` and hang `texture` on it, with no
 * tiers and no snapshots to choose among. The export's own layer fills those
 * in; a host's own cloud picture has none to fill in.
 */
export function mountCloudSphere(
	parentMesh: Mesh,
	parentRadiusScene: number,
	texture: Texture,
	radiusRatio = CLOUD_RADIUS_OFFSET
): CloudNode {
	const material = new MeshStandardMaterial({
		map: texture,
		transparent: true,
		depthWrite: false
	});
	const geometry = new SphereGeometry(parentRadiusScene, 64, 64);
	const mesh = new Mesh(geometry, material);
	// Inflate over the surface; combined with depthWrite=false this avoids
	// z-fighting without visibly puffing the sphere outward.
	mesh.scale.setScalar(radiusRatio);
	// Draw after the opaque planet so transparent alpha composites correctly.
	mesh.renderOrder = 1;
	parentMesh.add(mesh);

	return { mesh, material, id: '', availableTiers: [], availableFrames: [] };
}

/**
 * Swap the cloud texture to `(tier, frame)`. No-op when already at that pair,
 * when a load is in flight, or when the tier/frame isn't available.
 */
export async function loadCloudTexture(
	node: CloudNode,
	tier: string,
	frame: string
): Promise<void> {
	if (node.textureLoading) return;
	if (node.textureTier === tier && node.textureFrame === frame) return;
	if (!node.availableTiers.includes(tier)) return;
	if (!node.availableFrames.includes(frame)) return;
	const now = performance.now();
	if (node.lastSwapMs !== undefined && now - node.lastSwapMs < CLOUD_SWAP_MIN_INTERVAL_MS) return;
	node.lastSwapMs = now;
	node.textureLoading = true;
	try {
		const texture = await fetchCloudTexture(node.id, tier, frame);
		if (texture) {
			node.material.map?.dispose();
			node.material.map = texture;
			node.material.needsUpdate = true;
			node.textureTier = tier;
			node.textureFrame = frame;
		}
	} finally {
		node.textureLoading = false;
	}
}

/** Dispose all GPU resources owned by a cloud node and detach from its parent. */
export function disposeCloudNode(node: CloudNode): void {
	disposeCloudTiles(node);
	node.mesh.geometry.dispose();
	node.material.map?.dispose();
	node.material.dispose();
	node.mesh.parent?.remove(node.mesh);
}
