import type { Scene, TextureLoader, WebGLRenderer } from 'three';
import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
import {
	loadPlanetMaps,
	loadSystemData,
	unloadSystemTextures
} from '#lib/scene/objects/body/system.ts';
import { isTopLevelParent } from '#lib/scene/state/bodies.svelte.ts';

/** Tracks which system's textures + orientation are resident, plus a
 *  deferred-unload queue so a reversing focus-fly doesn't thrash the GPU.
 *  Caller drains via {@link drainPendingUnloads} once the fly settles. */
export class SystemDataLoader {
	private lastBaryId: string | null = null;
	private readonly pendingUnloads = new Set<string>();
	/** Systems warmed for the approaching trajectory craft, not yet focused. */
	private readonly prefetched = new Set<string>();
	/** System loads in flight. */
	private loads = 0;

	constructor(
		private readonly scene: Scene,
		private readonly ctx: ContextManager,
		private readonly renderer: WebGLRenderer,
		private readonly textureLoader: TextureLoader,
		private readonly bodyObjects: Map<string, BodyObjects>,
		private readonly clock: SimClock,
		private readonly onLoaded: () => void
	) {}

	/** On barycenter change, queue the prior system for unload and load the new one. */
	syncToFocus(): void {
		const sysId = this.ctx.visibility.focusedSystemId;
		const baryId = sysId ? this.resolveBaryId(sysId) : null;
		if (!baryId) {
			// Standalone focus (Sun, a small-body sub-system…): queue any prior
			// system for unload.
			if (this.lastBaryId) {
				this.pendingUnloads.add(this.lastBaryId);
				this.lastBaryId = null;
			}
			return;
		}
		if (baryId === this.lastBaryId) return;
		// Drop it from pending unloads in case the user re-enters mid-fly.
		if (this.lastBaryId) this.pendingUnloads.add(this.lastBaryId);
		this.pendingUnloads.delete(baryId);
		// Now the focus, not the prefetch's, to unload.
		this.prefetched.delete(baryId);
		this.lastBaryId = baryId;
		this.load(baryId);
	}

	/** Warm a system the trajectory craft is approaching so entering it doesn't
	 *  land on white spheres. Balanced by {@link discardPrefetch}. */
	prefetch(sysId: string): void {
		const baryId = this.resolveBaryId(sysId);
		if (!baryId || baryId === this.lastBaryId || this.prefetched.has(baryId)) return;
		this.prefetched.add(baryId);
		this.pendingUnloads.delete(baryId);
		this.load(baryId);
	}

	/** Queue a warmed-but-never-entered system back for unload. */
	discardPrefetch(sysId: string): void {
		const baryId = this.resolveBaryId(sysId);
		if (!baryId || !this.prefetched.delete(baryId)) return;
		if (baryId !== this.lastBaryId) this.pendingUnloads.add(baryId);
	}

	/** Resolve sysId to its barycenter (planet → parent, barycenter → itself),
	 *  or null for a small-body sub-system (Bennu, 67P) — those resolve to the
	 *  Sun/SSB, which has no per-system file; textures load standalone. */
	private resolveBaryId(sysId: string): string | null {
		const body = this.ctx.getBody(sysId);
		if (body?.data.objectType === ObjectType.BARYCENTER) return sysId;
		const baryId = body?.data.parentId ?? sysId;
		return isTopLevelParent(baryId) ? null : baryId;
	}

	private load(baryId: string): void {
		this.loads++;
		loadSystemData(
			baryId,
			this.bodyObjects,
			this.scene,
			this.textureLoader,
			this.clock.jd,
			this.renderer.capabilities.maxTextureSize,
			this.ctx
		)
			.then(() => {
				this.onLoaded();
				this.ctx.bodies.orientationVersion++;
			})
			.finally(() => this.loads--);
	}

	/** Load the maps of the planets of another star among `bodies`. A planet
	 *  leaves with its body, so it has no unload here. */
	loadPlanets(bodies: readonly PositionedBody[]): void {
		const started = loadPlanetMaps(bodies, {
			bodyObjects: this.bodyObjects,
			textureLoader: this.textureLoader,
			currentJd: this.clock.jd,
			ctx: this.ctx
		});
		if (!started) return;
		this.loads++;
		started.then(() => this.onLoaded()).finally(() => this.loads--);
	}

	isLoading(): boolean {
		return this.loads > 0;
	}

	/** Release the GPU textures of every queued system. Gate on focus-fly settled. */
	drainPendingUnloads(): void {
		if (this.pendingUnloads.size === 0) return;
		for (const baryId of this.pendingUnloads) {
			unloadSystemTextures(baryId, this.bodyObjects, this.scene, this.ctx);
		}
		this.pendingUnloads.clear();
	}

	hasPendingUnloads(): boolean {
		return this.pendingUnloads.size > 0;
	}
}
