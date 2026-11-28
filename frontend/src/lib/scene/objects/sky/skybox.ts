/**
 * Celestial-sphere skybox (`scene.background`). Cube faces from the NASA SVS
 * Deep Star Maps 2020 EXR (equatorial equirectangular, via py360convert),
 * tier auto-selected from `renderer.capabilities.maxTextureSize`.
 *
 * The SVS map is J2000 equatorial; the scene is J2000 ecliptic.
 */
import {
	CubeTexture,
	LinearFilter,
	Quaternion,
	SRGBColorSpace,
	Vector3,
	type Scene,
	type WebGLRenderer
} from 'three';

import { versionedUrl } from '#lib/fetch/data-base.ts';
import { eagerMinorsDone } from '#lib/scene/setup/load-gates.ts';
import { fetchMetadata, type SkyboxMetadata } from '#lib/fetch/metadata.ts';
import { EARTH_OBLIQUITY_DEG } from '#lib/math/units.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { currentRenderTier } from '#lib/scene/render-tier.ts';

const DEG2RAD = Math.PI / 180;
const OBLIQUITY_RAD = EARTH_OBLIQUITY_DEG * DEG2RAD;

/**
 * The shader must get `Rᵧ(π/2) · Rₓ(ε)`, but three.js converts
 * `scene.backgroundRotation` to XYZ Euler angles and negates x for a cube
 * texture. This value has x negated, so that three.js restores it. Without
 * that, the sky turns 180° about RA 18h.
 */
export const SKYBOX_BASE_ROTATION = new Quaternion()
	.setFromAxisAngle(new Vector3(0, 0, 1), -Math.PI / 2)
	.premultiply(new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), Math.PI / 2 - OBLIQUITY_RAD))
	.premultiply(new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), -Math.PI / 2));

/** Face order Three.js' `CubeTextureLoader` expects: +X −X +Y −Y +Z −Z.
 *  Matches the exporter's `{tier}_{face}.webp` naming. */
const FACE_ORDER = ['px', 'nx', 'py', 'ny', 'pz', 'nz'] as const;

/**
 * Largest tier whose per-face edge is ≤ `maxTextureSize`, falling back to the
 * smallest tier rather than going blank on very constrained devices.
 */
function pickTier(meta: SkyboxMetadata, maxTextureSize: number): string | null {
	if (meta.tiers.length === 0) return null;
	const ordered = [...meta.tiers].sort(
		(a, b) => (meta.tier_face_size[b] ?? 0) - (meta.tier_face_size[a] ?? 0)
	);
	for (const tier of ordered) {
		if ((meta.tier_face_size[tier] ?? Infinity) <= maxTextureSize) return tier;
	}
	return ordered[ordered.length - 1];
}

function faceUrl(id: string, tier: string, face: string): string {
	return versionedUrl(`/v1/textures/${id}/${tier}_${face}.webp`, 'textures');
}

/**
 * Fetch + decode one tier's six faces as ImageBitmaps, off-thread via
 * `createImageBitmap` — avoids the ~1s main-thread stall `texSubImage2D`
 * pays converting the 4k tier. `imageOrientation: 'none'` matches the
 * `<img>` path's flipY=false upload, keeping SKYBOX_BASE_ROTATION valid.
 */
async function loadTierBitmaps(
	id: string,
	tier: string,
	priority?: RequestPriority
): Promise<ImageBitmap[]> {
	return Promise.all(
		FACE_ORDER.map(async (face) => {
			const res = await fetch(faceUrl(id, tier, face), { priority });
			if (!res.ok) throw new Error(`Skybox face fetch failed (${res.status}): ${tier}_${face}`);
			const blob = await res.blob();
			return createImageBitmap(blob, { imageOrientation: 'none', premultiplyAlpha: 'none' });
		})
	);
}

/** Fetch+decode promises, shared so the early prefetch and the install reuse
 *  one fetch per tier. Entries are dropped (and bitmaps closed) once the tier
 *  is on the GPU — the decoded faces are ~480MB across tiers, far too much to
 *  keep as a CPU-side copy for the whole session. */
const tierPrefetch = new Map<string, Promise<ImageBitmap[]>>();
/** Installs still to upload each shared tier. Two maps on a page share one
 *  decode, and the first to upload must not close faces the second has yet to. */
const tierClaims = new Map<string, number>();

function tierKey(id: string, tier: string): string {
	return `${id}:${tier}`;
}

/** `claim` is an install that will upload the faces and release them; a
 *  prefetch only warms the cache. */
function tierBitmaps(
	id: string,
	tier: string,
	priority?: RequestPriority,
	claim = true
): Promise<ImageBitmap[]> {
	const key = tierKey(id, tier);
	let p = tierPrefetch.get(key);
	if (!p) {
		const loading = loadTierBitmaps(id, tier, priority);
		p = loading;
		tierPrefetch.set(key, p);
		// A failed fetch is not kept: the next install tries again, and the
		// claims on this one have nothing left to release.
		loading.catch(() => {
			if (tierPrefetch.get(key) !== loading) return;
			tierPrefetch.delete(key);
			tierClaims.delete(key);
		});
	}
	if (claim) tierClaims.set(key, (tierClaims.get(key) ?? 0) + 1);
	return p;
}

/** Drop this install's claim, and once no install is left to upload them,
 *  the cache entry and the decoded faces. The CubeTexture keeps referencing
 *  the closed bitmaps, so it can never re-upload — context restore must go
 *  through a full skybox reload instead. */
function releaseTierBitmaps(id: string, tier: string, bitmaps: ImageBitmap[]): void {
	const key = tierKey(id, tier);
	const left = (tierClaims.get(key) ?? 1) - 1;
	if (left > 0) {
		tierClaims.set(key, left);
		return;
	}
	tierClaims.delete(key);
	tierPrefetch.delete(key);
	for (const b of bitmaps) b.close();
}

/** The exposure of a skybox whose export does not state it. Shipped exports are such. */
const SHIPPED_EXPOSURE = 4;

function makeCube(bitmaps: ImageBitmap[], exposure?: number): CubeTexture {
	const cube = new CubeTexture(bitmaps);
	cube.colorSpace = SRGBColorSpace;
	// The faces are freed after upload; the glow reads the cube's mips by this.
	cube.userData.faceTexels = bitmaps[0]?.width ?? 0;
	// A star chart takes the faces back to the light of the star map by this.
	cube.userData.exposure = exposure;
	cube.needsUpdate = true;
	return cube;
}

/** The tiers this device may upload, the smallest first. */
export function skyboxTiers(meta: SkyboxMetadata, maxTextureSize: number): string[] {
	const limit = Math.min(maxTextureSize, currentRenderTier().maxSkyboxFace);
	const sorted = [...meta.tiers].sort(
		(a, b) => (meta.tier_face_size[a] ?? 0) - (meta.tier_face_size[b] ?? 0)
	);
	const fits = sorted.filter((tier) => (meta.tier_face_size[tier] ?? Infinity) <= limit);
	return fits.length ? fits : sorted.slice(0, 1);
}

/** One tier of the skybox as a cube on `renderer`. The faces go once it holds them. */
export async function loadSkyboxTier(
	renderer: WebGLRenderer,
	meta: SkyboxMetadata,
	tier: string
): Promise<CubeTexture> {
	const bitmaps = await tierBitmaps(meta.id, tier);
	const cube = makeCube(bitmaps, meta.exposure ?? SHIPPED_EXPOSURE);
	try {
		renderer.initTexture(cube);
	} finally {
		releaseTierBitmaps(meta.id, tier, bitmaps);
	}
	return cube;
}

/** Smallest declared tier, for the fast first paint. */
function pickLowTier(meta: SkyboxMetadata): string | null {
	if (meta.tiers.length === 0) return null;
	return [...meta.tiers].sort(
		(a, b) => (meta.tier_face_size[a] ?? 0) - (meta.tier_face_size[b] ?? 0)
	)[0];
}

/**
 * Start fetching the low skybox tier as soon as metadata is known, without
 * waiting for the renderer. Low only: the full tier is an order of magnitude
 * larger and waits behind the eager-minors gate (see {@link loadFromMeta}).
 */
export function prefetchSkyboxTiers(meta: SkyboxMetadata): void {
	const low = pickLowTier(meta);
	if (low) void tierBitmaps(meta.id, low, undefined, false).catch(() => {});
}

/** Full-res tier load waits on the eager point cloud, but never longer than this. */
const FULL_TIER_GATE_TIMEOUT_MS = 12_000;

async function loadFromMeta(
	scene: Scene,
	renderer: WebGLRenderer,
	meta: SkyboxMetadata,
	disposed: () => boolean,
	installed: () => void
): Promise<void> {
	const tier = pickTier(
		meta,
		Math.min(renderer.capabilities.maxTextureSize, currentRenderTier().maxSkyboxFace)
	);
	if (!tier) {
		console.warn(`Skybox ${meta.id}: no tiers declared`);
		return;
	}
	// `scene.backgroundRotation` is owned by the renderer (SceneRenderer.
	// setSkyboxAdjust), which seeds it synchronously at init — writing it here
	// would risk clobbering a user adjustment that raced ahead of this load.
	const lowTier = pickLowTier(meta);
	// Holder: TS can't narrow an async-race assignment through a plain `let`.
	const lowRef: { cube: CubeTexture | null; bitmaps: ImageBitmap[] | null } = {
		cube: null,
		bitmaps: null
	};
	let fullInstalled = false;
	if (lowTier && lowTier !== tier) {
		// Install low only if it wins the race, so a cached full tier goes straight up.
		void tierBitmaps(meta.id, lowTier)
			.then((bitmaps) => {
				// Full already up, or the map gone: the low faces were fetched for
				// nothing — free them.
				if (fullInstalled || disposed()) {
					releaseTierBitmaps(meta.id, lowTier, bitmaps);
					return;
				}
				lowRef.cube = makeCube(bitmaps, meta.exposure ?? SHIPPED_EXPOSURE);
				lowRef.bitmaps = bitmaps;
				scene.background = lowRef.cube;
				installed();
				performance.mark('sm-skybox-low');
				if (fullFailed) keepLow();
			})
			.catch(() => {});
	}
	// The low tier is the sky for good: uploaded now, as its faces are closed.
	let fullFailed = false;
	const keepLow = () => {
		if (!lowTier || !lowRef.cube || !lowRef.bitmaps) return;
		renderer.initTexture(lowRef.cube);
		releaseTierBitmaps(meta.id, lowTier, lowRef.bitmaps);
		lowRef.bitmaps = null;
	};
	// Full tier is large (≈11MB) — hold it until the eager minor wave has its
	// bandwidth, bounded by a timeout so a stalled load doesn't strand us on low.
	// A tier capped to low is small and goes up at once.
	if (tier !== lowTier) {
		await Promise.race([
			eagerMinorsDone,
			new Promise<void>((resolve) => setTimeout(resolve, FULL_TIER_GATE_TIMEOUT_MS))
		]);
	}
	// Low priority: the minor-body long tail is still streaming and matters more.
	let fullBitmaps: ImageBitmap[];
	try {
		fullBitmaps = await tierBitmaps(meta.id, tier, tier === lowTier ? undefined : 'low');
	} catch (err) {
		fullFailed = true;
		if (!disposed()) keepLow();
		else if (lowTier && lowRef.bitmaps) {
			lowRef.cube?.dispose();
			releaseTierBitmaps(meta.id, lowTier, lowRef.bitmaps);
			lowRef.bitmaps = null;
		}
		throw err;
	}
	// Upload during idle time so the first sampling render doesn't absorb the cost.
	await new Promise<void>((resolve) =>
		'requestIdleCallback' in window
			? requestIdleCallback(() => resolve(), { timeout: 2000 })
			: setTimeout(resolve, 500)
	);
	// A map removed while its sky loaded uploads nothing into its dead context,
	// and gives up its claims so another map's faces are not held open for it.
	if (disposed()) {
		fullInstalled = true;
		lowRef.cube?.dispose();
		releaseTierBitmaps(meta.id, tier, fullBitmaps);
		if (lowTier && lowTier !== tier && lowRef.bitmaps)
			releaseTierBitmaps(meta.id, lowTier, lowRef.bitmaps);
		return;
	}
	const full = makeCube(fullBitmaps, meta.exposure ?? SHIPPED_EXPOSURE);
	renderer.initTexture(full);
	fullInstalled = true;
	const prevBackground = scene.background;
	scene.background = full;
	installed();
	performance.mark('sm-skybox-high');
	lowRef.cube?.dispose();
	// A context-restore reload replaces an earlier full cube; free its GL slot.
	if (prevBackground && prevBackground !== lowRef.cube && prevBackground instanceof CubeTexture)
		prevBackground.dispose();
	// The GPU now holds the only copy that matters; the decoded faces would
	// otherwise pin ~480MB of CPU RAM for the session.
	releaseTierBitmaps(meta.id, tier, fullBitmaps);
	if (lowTier && lowTier !== tier && lowRef.bitmaps)
		releaseTierBitmaps(meta.id, lowTier, lowRef.bitmaps);
}

/**
 * Fetch metadata, pick a tier, and install the cubemap skybox as
 * `scene.background`. Publishes credit fields onto `ctx.credits.skybox` when
 * given. Fire-and-forget from renderer init — errors are swallowed with a
 * warning so the scene falls back to black instead of breaking.
 */
export async function loadSkybox(
	scene: Scene,
	renderer: WebGLRenderer,
	ctx?: ContextManager,
	disposed: () => boolean = () => false,
	installed: () => void = () => {}
): Promise<void> {
	// Switched off before the map opened: the six faces are never fetched, so
	// there is nothing to switch back on.
	if (ctx?.layers.skipped.has('stars')) return;
	await ctx?.solarSystemShown;
	try {
		const meta = await fetchMetadata();
		if (!meta.skybox) return;
		if (ctx)
			ctx.credits.skybox = {
				source: meta.skybox.source,
				organisation: meta.skybox.organisation,
				license: meta.skybox.license,
				attribution: meta.skybox.attribution,
				description: meta.skybox.description
			};
		await loadFromMeta(scene, renderer, meta.skybox, disposed, installed);
	} catch (err) {
		console.warn('Failed to load skybox:', err);
	}
}

/**
 * The sky without its bright stars, as the glow reads it past the solar system,
 * or null where the export has none. Its faces are small, so they stay with the
 * cube and three uploads them again after a context restore.
 */
export async function loadStarlessSky(): Promise<CubeTexture | null> {
	const starless = (await fetchMetadata()).skybox?.starless;
	const tier = starless?.tiers[0];
	if (!starless || !tier) return null;
	const cube = makeCube(await loadTierBitmaps(starless.id, tier));
	// The glow reads its first level, which is the size it needs.
	cube.generateMipmaps = false;
	cube.minFilter = LinearFilter;
	return cube;
}
