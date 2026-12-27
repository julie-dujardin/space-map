/**
 * The texture bundles a body ships beside its surface map. The load, the
 * credit and the release are the same for each, so they are written once here
 * and each layer declares only what is its own.
 */
import { type Mesh, type MeshStandardMaterial, type TextureLoader } from 'three';
import { reliefWanted } from '#lib/scene/render-tier.ts';
import { kmToScene } from '#lib/math/units.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { BodyObjects, TextureBundleMeta } from '#lib/scene/types.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';
import {
	CLOUD_RADIUS_OFFSET,
	cloudFrameForJd,
	cloudRadiusRatio,
	disposeCloudNode,
	loadCloudNode,
	type CloudMeta
} from '../surface/clouds';
import {
	attachDisplacementMap,
	disposeDisplacementFromMaterial,
	type DisplacementMeta
} from '../surface/displacement';
import { attachEclipseShadowToBody } from '../surface/eclipse-shadow';
import {
	attachEmissiveTexture,
	detachEmissiveTexture,
	loadEmissiveTexture,
	type EmissiveLayer
} from '../surface/night-lights';
import { syncReliefRamp } from '../surface/relief-ramp';
import { disposeReliefTiles, reliefTilesOf } from '../surface/relief-tiles';
import { disposeChain } from '../surface/tile-chain';
import { attachSelfShadowToBody, detachSelfShadow } from '../surface/self-shadow';
import { attachSpecularMap, disposeSpecularFromMaterial } from '../surface/specular';
import { attachSunTransmittanceToBody } from '../surface/sun-transmittance';
import { showsTerrain } from './surface-choice';

/** Metadata each sibling layer carries, keyed by its credit layer. */
interface SiblingMetas {
	specular: TextureBundleMeta;
	night: TextureBundleMeta;
	glow: TextureBundleMeta;
	topography: DisplacementMeta;
	clouds: CloudMeta;
}

/** The credited imagery layers served beside a body's surface texture. */
export type SiblingLayer = keyof SiblingMetas;

/** The sibling-bundle fields of a body's metadata — a system file entry, or a
 *  standalone body's global detail block. */
export interface SiblingBundles {
	clouds?: CloudMeta;
	specular?: TextureBundleMeta;
	night?: TextureBundleMeta;
	glow?: TextureBundleMeta;
	/** Credited as `topography`; the export keeps the file-level name. */
	displacement?: DisplacementMeta;
}

/** What a layer's load needs from the scene. */
export interface SiblingLoadEnv {
	textureLoader: TextureLoader;
	currentJd: number;
	ctx?: ContextManager;
}

interface LayerSpec<M extends TextureBundleMeta> {
	/** This layer's block, when the body ships it. */
	meta(bundles: SiblingBundles): M | undefined;
	/** Already attached — gates both the load and the unload. */
	loaded(bo: BodyObjects): boolean;
	/** Whether this client draws the layer. One that does not is never credited
	 *  for it. May log why it declined. */
	enabled?(bo: BodyObjects): boolean;
	load(bo: BodyObjects, meta: M, mesh: Mesh, env: SiblingLoadEnv): Promise<void>;
	/** `mesh` is null on a body downgraded back to a halo; only the cloud node
	 *  still owns resources then. */
	unload(bo: BodyObjects, mesh: Mesh | null): void;
}

/** A layer of the emissive slot. The slot has one owner: a second layer that
 *  loads while another owns it is dropped. A host's night picture keeps the
 *  material while it stands. */
function emissiveLayer(layer: EmissiveLayer): LayerSpec<TextureBundleMeta> {
	return {
		meta: (bundles) => bundles[layer],
		loaded: (bo) => bo.emissive?.layer === layer,
		async load(bo, meta, mesh, env) {
			const map = await loadEmissiveTexture(meta, 'low', env.textureLoader);
			if (!map) return;
			if (bo.emissive) return void map.dispose();
			bo.emissive = { layer, map, tiles: meta.tiles };
			if (bo.appearance?.nightUrl === undefined) {
				attachEmissiveTexture(mesh.material as MeshStandardMaterial, map, layer);
			}
		},
		unload(bo, mesh) {
			const own = bo.emissive;
			if (!own) return;
			const material = mesh?.material as MeshStandardMaterial | undefined;
			if (material?.emissiveMap === own.map) detachEmissiveTexture(material);
			if (bo.emissiveTiles) disposeChain(bo.emissiveTiles.chain);
			own.map.dispose();
			bo.emissive = null;
		}
	};
}

/** Record order is load order: the cheap single-frame masks before the DEM and
 *  the cloud sphere. */
const SIBLING_LAYERS: { [L in SiblingLayer]: LayerSpec<SiblingMetas[L]> } = {
	// Lowers roughness on ocean pixels.
	specular: {
		meta: (bundles) => bundles.specular,
		loaded: (bo) => bo.specularMap !== null,
		async load(bo, meta, mesh, env) {
			const tex = await attachSpecularMap(
				mesh.material as MeshStandardMaterial,
				meta,
				'low',
				env.textureLoader
			);
			if (!tex) return;
			if (bo.specularMap) {
				// A concurrent load finished first, and this one took its place.
				(mesh.material as MeshStandardMaterial).roughnessMap = bo.specularMap;
				tex.dispose();
				return;
			}
			bo.specularMap = tex;
		},
		unload(bo, mesh) {
			if (!mesh) return;
			disposeSpecularFromMaterial(mesh.material as MeshStandardMaterial);
			bo.specularMap = null;
		}
	},

	// City lights on the unlit hemisphere; the hook reuses the eclipse-shadow
	// sun direction, so the eclipse patch must already be attached.
	night: emissiveLayer('night'),

	// Emissive light of the surface itself, on both sides of the body.
	glow: emissiveLayer('glow'),

	// True-scale vertex relief, plus the self-shadow march over the same field.
	topography: {
		meta: (bundles) => bundles.displacement,
		loaded: (bo) => bo.displacementMap !== null,
		enabled(bo) {
			// A relief layer has nothing else to draw.
			if (bo.surfaceMap?.from) return true;
			if (!reliefWanted()) {
				console.info(`Low-end device: skipping DEM relief for ${bo.body.data.id}`);
				return false;
			}
			return sceneSettings().showDisplacement;
		},
		async load(bo, meta, mesh, env) {
			const material = mesh.material as MeshStandardMaterial;
			const tex = await attachDisplacementMap(
				material,
				meta,
				'low',
				env.textureLoader,
				bo.radiusScene
			);
			if (!tex) return;
			if (bo.displacementMap) {
				// A concurrent load finished first, and this one took its place.
				material.displacementMap = bo.displacementMap;
				tex.dispose();
				return;
			}
			bo.displacementMap = tex;
			bo.displacementMeta = meta;
			bo.displacementTier = 'low';
			// What stands on the ground gets its place again.
			if (env.ctx) env.ctx.bodies.dataVersion++;
			// Debug: self-shadow off → relief without in-shader cast shadows.
			if (!sceneSettings().showSelfShadow) {
				bo.selfShadow = null;
				syncReliefRamp(bo);
				return;
			}
			bo.reliefTiles = reliefTilesOf(material, meta.tiles, effectiveRadiusKm(bo.body.data));
			bo.selfShadow = attachSelfShadowToBody(
				material,
				tex,
				kmToScene(meta.scale_km),
				undefined,
				bo.reliefTiles
			);
			// After the self-shadow, whose shader declares the height tiles.
			syncReliefRamp(bo);
		},
		unload(bo, mesh) {
			if (!mesh) return;
			disposeDisplacementFromMaterial(mesh.material as MeshStandardMaterial);
			bo.displacementMap = null;
			bo.displacementMeta = undefined;
			syncReliefRamp(bo);
			bo.displacementTier = undefined;
			detachSelfShadow(bo.selfShadow);
			bo.selfShadow = null;
			disposeReliefTiles(bo);
			bo.reliefTiles = undefined;
		}
	},

	// A second sphere parented to the body's mesh rather than a map on its
	// material: the overlay carries its own frames, eclipse and sun tint.
	clouds: {
		meta: (bundles) => bundles.clouds,
		loaded: (bo) => bo.clouds !== null,
		async load(bo, meta, mesh, env) {
			const frame = cloudFrameForJd(env.currentJd, meta.frames, meta.coverage);
			// No exported snapshot yet — skip rather than park a frameless node.
			if (!frame) return;
			// At a deck the overlay is the march floor, so no ray marches on behind
			// it. Its direct light still sees only the haze above the usual
			// clearance: the disc's tuned look, the sun dimming the deck under the
			// whole column would be a different one.
			const cloudRatio = cloudRadiusRatio(
				bo.atmosphere?.params,
				bo.atmosphere?.surfaceRadiusKm ?? 1
			);
			const deckRatio = cloudRatio === CLOUD_RADIUS_OFFSET ? 1 : cloudRatio;
			const node = await loadCloudNode(mesh, bo.radiusScene, meta, frame, cloudRatio);
			if (!node) return;
			if (bo.clouds) {
				disposeCloudNode(node);
				return;
			}
			// The overlay shares the body's center, so it reuses the eclipse
			// self-skip uniform instead of a second per-frame write.
			if (bo.eclipseShadow) {
				attachEclipseShadowToBody(node.material, bo.eclipseShadow);
				if (bo.atmosphere) {
					node.sunTint = attachSunTransmittanceToBody(
						node.material,
						bo.atmosphere.params,
						bo.radiusScene,
						bo.atmosphere.surfaceRadiusKm,
						bo.eclipseShadow,
						bo.atmosphere,
						CLOUD_RADIUS_OFFSET * deckRatio
					);
					(bo.sunTint ??= []).push(node.sunTint);
				}
			}
			bo.clouds = node;
		},
		unload(bo) {
			if (!bo.clouds) return;
			const { sunTint } = bo.clouds;
			bo.sunTint = bo.sunTint?.filter((patch) => patch !== sunTint);
			disposeCloudNode(bo.clouds);
			bo.clouds = null;
		}
	}
};

const LAYER_ORDER = Object.keys(SIBLING_LAYERS) as SiblingLayer[];

/** Whether `layer` draws with the map of `bo`. All but the terrain belong to
 *  the default picture: another map would mix with their colours. */
function draws(layer: SiblingLayer, bo: BodyObjects): boolean {
	const fits = layer === 'topography' ? showsTerrain(bo.surfaceMap) : !bo.surfaceMap?.chosen;
	return fits && (SIBLING_LAYERS[layer].enabled?.(bo) ?? true);
}

/**
 * Load one sibling bundle onto `bo`, or nothing — returning null — when the
 * body ships no such bundle, it is already loaded, the body has no mesh, or the
 * layer is switched off or does not go with the body's map. The credit is
 * registered only when the load starts.
 */
export function loadSiblingLayer<L extends SiblingLayer>(
	layer: L,
	bodyId: string,
	systemId: string,
	bundles: SiblingBundles,
	bo: BodyObjects,
	env: SiblingLoadEnv
): Promise<void> | null {
	const spec = SIBLING_LAYERS[layer];
	const meta = spec.meta(bundles);
	if (!meta || !bo.mesh || spec.loaded(bo)) return null;
	if (!draws(layer, bo)) {
		// An earlier visit can have drawn it.
		env.ctx?.credits.dropImagery(layer, bodyId);
		return null;
	}
	env.ctx?.credits.registerImagery(layer, bodyId, systemId, meta);
	return spec.load(bo, meta, bo.mesh, env).then(() => {
		// The body took another map while the bundle was in flight.
		if (!draws(layer, bo)) unloadSiblingLayer(layer, bo);
	});
}

/** Every sibling bundle `bundles` declares, as the loads it started. */
export function loadSiblingLayers(
	bodyId: string,
	systemId: string,
	bundles: SiblingBundles,
	bo: BodyObjects,
	env: SiblingLoadEnv
): Promise<void>[] {
	const started: Promise<void>[] = [];
	for (const layer of LAYER_ORDER) {
		const load = loadSiblingLayer(layer, bodyId, systemId, bundles, bo, env);
		if (load) started.push(load);
	}
	return started;
}

/** Release one sibling bundle, keeping the body's mesh and geometry. No-op when
 *  the layer isn't loaded. */
export function unloadSiblingLayer(layer: SiblingLayer, bo: BodyObjects): void {
	const spec = SIBLING_LAYERS[layer];
	if (spec.loaded(bo)) spec.unload(bo, bo.mesh);
}

/** Release the bundles that do not draw with the map of `bo`, and their credits. */
export function dropUnfitLayers(bo: BodyObjects, ctx?: ContextManager): void {
	for (const layer of LAYER_ORDER) {
		if (draws(layer, bo)) continue;
		unloadSiblingLayer(layer, bo);
		ctx?.credits.dropImagery(layer, bo.body.data.id);
	}
}

/** Release every loaded sibling bundle. */
export function unloadSiblingLayers(bo: BodyObjects): void {
	for (const layer of LAYER_ORDER) unloadSiblingLayer(layer, bo);
}
