/**
 * Cloud-overlay layer parented to a body's mesh: a slightly larger sphere with
 * a transparent MeshStandardMaterial. Its `map` is the tier: grey with the
 * opacity in red, of the bundle's stacked set (`cloud-stack.ts`), or white with
 * the opacity in the alpha, of a bundle without one. Lit by the same scene
 * lights, so terminator/dayside shading is free.
 */
import {
	LinearFilter,
	LinearMipmapLinearFilter,
	Mesh,
	MeshStandardMaterial,
	NoColorSpace,
	RedFormat,
	RGFormat,
	ShaderMaterial,
	SphereGeometry,
	SRGBColorSpace,
	Texture,
	UnsignedByteType,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';

import { versionedUrl } from '#lib/fetch/data-base.ts';
import { jdToDate } from '#lib/time/jd.ts';
import type { TextureBundleMeta, TilesBlock } from '#lib/scene/types.ts';
import { filterAnisotropic } from './anisotropy';
import type { AtmosphereParams } from './atmosphere';
import type { SunTransmittanceUniforms } from './sun-transmittance';
import {
	type CloudModel,
	type CloudModelMeta,
	disposeCloudModel,
	fetchCloudModel,
	modelFrameFor,
	modelReadable
} from './cloud-model';
import type { VolumeShadow } from './cloud-shadow';
import { decodeStack } from './cloud-stack';
import { disposeCloudTiles, hookClouds } from './cloud-tiles';
import type { TileChain } from './tile-chain';

/**
 * Runs of real coverage as `[firstSlot, lastSlot]` ids. Between two runs the
 * upstream published nothing, so no frame is valid there.
 */
export type CloudCoverage = [string, string][];

/** The tile pyramids of the snapshots, one each, from the snapshot `since` on. */
export type CloudTilesBlock = TilesBlock & { since: string };

/** The bundle's snapshots that have the height of their cloud tops, in the
 *  stacked layout: that height, 0 to `height_km`, below the opacity of each
 *  tier and tile. */
export interface CloudStackMeta {
	id: string;
	tiers: string[];
	frames: string[];
	height_km: number;
	tiles?: CloudTilesBlock;
	/** The snapshots that have a picture of the weather model's layers. */
	model?: CloudModelMeta;
}

/** Per-body cloud-overlay metadata — matches `clouds_block` in export/systems.py.
 *  Its own `id`, `tiers`, `frames` and `tiles` are the older layout, which
 *  deployed readers decode. Its `frames` are every snapshot, of either set. */
export interface CloudMeta extends TextureBundleMeta {
	/** Sortable `YYYYMMDDHH` ids, ascending — only snapshots that differ from the one
	 *  before, so each is the start of the span it covers. Empty means none are available. */
	frames: string[];
	coverage?: CloudCoverage;
	tiles?: CloudTilesBlock;
	stack?: CloudStackMeta;
}

/** The set of a bundle that draws one snapshot. */
export interface CloudLayer {
	id: string;
	tiers: string[];
	tiles?: CloudTilesBlock;
	/** Height of the value 255 in the stacked pictures. Unset: the older layout. */
	heightKm?: number;
	model?: CloudModelMeta;
}

/** The set of `meta` that draws snapshot `frame`: the stacked set where it has
 *  the snapshot, else the older set, as deployed readers draw it. */
export function cloudLayer(
	meta: Pick<CloudMeta, 'id' | 'tiers' | 'tiles' | 'stack'>,
	frame: string
): CloudLayer {
	const { stack } = meta;
	if (!stack?.frames.includes(frame)) return { id: meta.id, tiers: meta.tiers, tiles: meta.tiles };
	return {
		id: stack.id,
		tiers: stack.tiers,
		tiles: stack.tiles,
		heightKm: stack.height_km,
		model: stack.model
	};
}

export interface CloudNode {
	mesh: Mesh;
	material: MeshStandardMaterial;
	/** The bundle whose sets the node draws. Unset on a layer built for a
	 *  host's own picture. */
	meta?: CloudMeta;
	/** Export bundle id of the set drawn (e.g. `naif-399_cloudstack`) — base
	 *  path for tier and model URLs. Empty on a layer built for a host's own
	 *  picture, which has no tiers. `availableTiers`, `heightKm`, `modelMeta`
	 *  and `tiles` are of the same set: that of `textureFrame`. */
	id: string;
	availableTiers: string[];
	/** The snapshots to choose among, of either set. */
	availableFrames: string[];
	availableCoverage?: CloudCoverage;
	/** Height of the value 255 in the height planes. Unset: the older layout,
	 *  with no heights. */
	heightKm?: number;
	/** The tier drawn, while a reader asks for its heights: the opacity in red,
	 *  the height of the tops in green. One texture, so the ground's shader
	 *  reads both through one sampler. */
	tops?: WebGLRenderTarget;
	textureTier?: string;
	textureFrame?: string;
	textureLoading?: boolean;
	/** The set's weather model, where the renderer can read it. */
	modelMeta?: CloudModelMeta;
	/** Its packed fields for the snapshot drawn, while a reader asks for them. */
	model?: CloudModel;
	modelLoading?: boolean;
	/** Counts the drops of the model: a load started before one is discarded. */
	modelEpoch?: number;
	/** The snapshot and width whose model failed to load, asked again after `retryMs`. */
	modelFailed?: { frame: string; width: number; retryMs: number };
	/** The light of the body's air on the clouds. */
	sunTint?: SunTransmittanceUniforms;
	/** The volume's shadow on the ground, while the volume draws this layer. */
	volumeShadow?: VolumeShadow;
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

/** Segments round the sphere and from pole to pole. A facet's middle sags under
 *  the radius: on Earth these keep it 11 km up, over the highest mountains. */
const CLOUD_SEGMENTS = [192, 96] as const;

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

/** A tier's opacity, and the height of its cloud tops where it has them and
 *  they were asked for. */
interface CloudTier {
	map: Texture;
	tops?: WebGLRenderTarget;
}

const PACK_FRAGMENT = /* glsl */ `
uniform sampler2D uOpacity;
uniform sampler2D uTop;
varying vec2 vUv;
void main() {
	gl_FragColor = vec4( texture2D( uOpacity, vUv ).r, texture2D( uTop, vUv ).r, 0.0, 1.0 );
}
`;

/** The opacity and the heights of a tier in one RG texture, drawn on the GPU. */
function packTops(renderer: WebGLRenderer, opacity: Texture, heights: Texture): WebGLRenderTarget {
	const { width, height } = opacity.image as ImageBitmap;
	const target = new WebGLRenderTarget(width, height, {
		format: RGFormat,
		type: UnsignedByteType,
		colorSpace: NoColorSpace,
		depthBuffer: false,
		generateMipmaps: true,
		minFilter: LinearMipmapLinearFilter,
		magFilter: LinearFilter
	});
	filterAnisotropic(target.texture);
	const material = new ShaderMaterial({
		vertexShader:
			'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }',
		fragmentShader: PACK_FRAGMENT,
		uniforms: { uOpacity: { value: opacity }, uTop: { value: heights } },
		depthTest: false,
		depthWrite: false
	});
	const quad = new FullScreenQuad(material);
	const before = renderer.getRenderTarget();
	renderer.setRenderTarget(target);
	quad.render(renderer);
	renderer.setRenderTarget(before);
	quad.dispose();
	material.dispose();
	return target;
}

function tierTexture(bitmap: ImageBitmap, grey: boolean): Texture {
	const texture = new Texture(bitmap);
	texture.flipY = false;
	if (grey) {
		texture.format = RedFormat;
		texture.colorSpace = NoColorSpace;
	} else {
		texture.colorSpace = SRGBColorSpace;
	}
	filterAnisotropic(texture);
	texture.needsUpdate = true;
	return texture;
}

/** A texture and the bitmap it holds, freed together. */
function disposeTier(texture: Texture | null | undefined): void {
	texture?.dispose();
	(texture?.image as { close?: () => void } | undefined)?.close?.();
}

/**
 * Fetch and decode a tier with `createImageBitmap`, which decodes off the main
 * thread. The bitmap comes south row first, so the upload needs no flip. The
 * colour comes without the alpha in it: the blend multiplies by the alpha.
 * `stacked`: a tier of the stacked set. `heights`: the renderer that packs its
 * heights with the opacity, where they are asked for.
 */
async function fetchCloudTier(
	id: string,
	tier: string,
	frame: string,
	stacked: boolean,
	heights: WebGLRenderer | false
): Promise<CloudTier | null> {
	try {
		const response = await fetch(cloudTextureUrl(id, tier, frame));
		if (!response.ok) {
			throw new Error(`HTTP ${response.status}`);
		}
		const blob = await response.blob();
		if (stacked) {
			const halves = await decodeStack(blob, !!heights);
			const map = tierTexture(halves.opacity, true);
			if (!heights || !halves.height) return { map };
			const plane = tierTexture(halves.height, true);
			const tops = packTops(heights, map, plane);
			disposeTier(plane);
			return { map, tops };
		}
		const bitmap = await createImageBitmap(blob, {
			imageOrientation: 'flipY',
			premultiplyAlpha: 'none'
		});
		return { map: tierTexture(bitmap, false) };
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

/** Draw the set `layer` from now on; the last set's model goes. The caller
 *  hangs the set's tier and tops. */
function wearLayer(node: CloudNode, layer: CloudLayer): void {
	node.id = layer.id;
	node.availableTiers = layer.tiers;
	node.heightKm = layer.heightKm;
	node.tiles = layer.tiles;
	node.modelMeta = modelReadable(layer.model) ? layer.model : undefined;
	dropCloudModel(node);
	// The grey tier is read through the tiles' hook.
	if (layer.heightKm) hookClouds(node);
}

/**
 * Build the cloud sphere of `meta` as a child of `parentMesh`, load the
 * `low`-tier snapshot `frame` of its set. Inherits the parent's
 * scale/quaternion so it tracks the planet for free. `radiusRatio` places it
 * over the surface. Returns null on load failure.
 */
export async function loadCloudNode(
	parentMesh: Mesh,
	parentRadiusScene: number,
	meta: CloudMeta,
	frame: string,
	radiusRatio = CLOUD_RADIUS_OFFSET
): Promise<CloudNode | null> {
	const layer = cloudLayer(meta, frame);
	const tier = await fetchCloudTier(layer.id, 'low', frame, !!layer.heightKm, false);
	if (!tier) return null;
	const node = mountCloudSphere(parentMesh, parentRadiusScene, tier.map, radiusRatio);
	node.meta = meta;
	node.availableFrames = meta.frames;
	node.availableCoverage = meta.coverage;
	wearLayer(node, layer);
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
	const geometry = new SphereGeometry(parentRadiusScene, ...CLOUD_SEGMENTS);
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
 * Swap the cloud texture to `(tier, frame)`, of the set that draws `frame`
 * (`cloudLayer`). No-op when already at that pair, when a load is in flight,
 * or when the tier/frame isn't available. `heights`: the renderer that packs
 * the tops, where the set has them and a reader asks for them.
 */
export async function loadCloudTexture(
	node: CloudNode,
	tier: string,
	frame: string,
	heights: WebGLRenderer | false = false
): Promise<void> {
	if (node.textureLoading || !node.meta) return;
	if (!(heights && node.heightKm) && node.tops) {
		node.tops.dispose();
		node.tops = undefined;
	}
	if (!node.availableFrames.includes(frame)) return;
	const layer = cloudLayer(node.meta, frame);
	const wantsHeights = layer.heightKm ? heights : false;
	const missing = wantsHeights && !node.tops;
	if (node.textureTier === tier && node.textureFrame === frame && !missing) return;
	if (!layer.tiers.includes(tier)) return;
	const now = performance.now();
	if (node.lastSwapMs !== undefined && now - node.lastSwapMs < CLOUD_SWAP_MIN_INTERVAL_MS) return;
	node.lastSwapMs = now;
	node.textureLoading = true;
	try {
		const loaded = await fetchCloudTier(layer.id, tier, frame, !!layer.heightKm, wantsHeights);
		if (loaded) {
			disposeTier(node.material.map);
			node.material.map = loaded.map;
			node.material.needsUpdate = true;
			node.tops?.dispose();
			node.tops = loaded.tops;
			if (layer.id !== node.id) wearLayer(node, layer);
			node.textureTier = tier;
			node.textureFrame = frame;
		}
	} finally {
		node.textureLoading = false;
	}
}

/** Wait before a snapshot whose model failed to load is asked again. */
const MODEL_RETRY_MS = 60_000;

/**
 * Load the weather model's fields for the snapshot drawn, `width` wide at
 * most, where `renderer` asks for them; free them where it does not or the
 * model has none for it. The fields of another snapshot or width stay until
 * the new ones are packed.
 */
export async function loadCloudModel(
	node: CloudNode,
	renderer: WebGLRenderer | false,
	width: number
): Promise<void> {
	const drawn = node.textureFrame;
	const frame =
		renderer && node.modelMeta && drawn ? modelFrameFor(drawn, node.modelMeta) : undefined;
	if (!renderer || !frame) {
		dropCloudModel(node);
		return;
	}
	if ((node.model?.frame === frame && node.model.width === width) || node.modelLoading) return;
	const failed = node.modelFailed;
	if (failed?.frame === frame && failed.width === width && performance.now() < failed.retryMs)
		return;
	const epoch = node.modelEpoch ?? 0;
	node.modelLoading = true;
	try {
		const model = await fetchCloudModel(node.id, node.modelMeta!, frame, renderer, width);
		// The node can be gone by then, or its context lost.
		if (node.mesh.parent && (node.modelEpoch ?? 0) === epoch) {
			disposeCloudModel(node.model);
			node.model = model;
			node.modelFailed = undefined;
		} else disposeCloudModel(model);
	} catch (err) {
		console.warn(`Failed to load the cloud model for ${node.id} @ ${frame}:`, err);
		node.modelFailed = { frame, width, retryMs: performance.now() + MODEL_RETRY_MS };
	} finally {
		node.modelLoading = false;
	}
}

/** Free the weather model's fields and forget its failures; a load under way is dropped. */
export function dropCloudModel(node: CloudNode): void {
	disposeCloudModel(node.model);
	node.model = undefined;
	node.modelFailed = undefined;
	if (node.modelLoading) node.modelEpoch = (node.modelEpoch ?? 0) + 1;
}

/**
 * After a context restore, free what has no source to upload from, so the
 * next LOD pass loads it again: the packed tops, the weather model and the
 * tiles' planes. The tier keeps its bitmap, which three uploads again.
 */
export function restoreCloudNode(node: CloudNode): void {
	dropCloudModel(node);
	node.tops?.dispose();
	node.tops = undefined;
	node.lastSwapMs = undefined;
	disposeCloudTiles(node);
}

/** Dispose all GPU resources owned by a cloud node and detach from its parent. */
export function disposeCloudNode(node: CloudNode): void {
	dropCloudModel(node);
	disposeCloudTiles(node);
	node.mesh.geometry.dispose();
	disposeTier(node.material.map);
	node.tops?.dispose();
	node.material.dispose();
	node.mesh.parent?.remove(node.mesh);
}
