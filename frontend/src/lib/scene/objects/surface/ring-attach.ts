/**
 * Build a body's ring annuli and wire the two shadow directions. Shared
 * because bundles reach the renderer two ways — giants via their system's
 * metadata file, ringed small bodies via their own global JSON on focus —
 * but what happens once a bundle is in hand is identical.
 */
import type { Material, MeshStandardMaterial, Scene } from 'three';
import { kmToScene } from '#lib/math/units.ts';
import type { BodyObjects } from '../../types';
import type { ContextManager } from '../../state/context-manager.svelte';
import { attachRingShadowToAtmosphere } from './atmosphere';
import { attachRingShadowToPlanet, loadRingNode, type RingMeta } from './rings';
import { attachRingshine, peakRingshine, type Spheroid } from './ring-light';
import { SHINE_FLOOR } from './planetshine';

/** SPICE/occultation triaxial semi-axes, km along body-fixed X, Y, Z. */
export interface BodyRadii {
	a: number;
	b: number;
	c: number;
}

export function attachRingBundles(
	bodyId: string,
	/** Barycentre for a system body, the body itself otherwise — credits only. */
	systemId: string,
	rings: RingMeta[],
	radii: BodyRadii | undefined,
	bo: BodyObjects,
	scene: Scene,
	maxTextureSize: number,
	ctx?: ContextManager
): Promise<void>[] {
	// Idempotent: a second call with `bo.rings` already populated is a no-op,
	// which is what makes re-entering a system (or re-focusing a body) free.
	if (!rings.length || bo.rings.length) return [];

	// The shader marches one annulus, so only the densest bundle casts a
	// shadow: Saturn's main rings reach τ~5 vs D/E rings' τ~1e-3/1e-6.
	// intensity_scale is each bundle's peak opacity, ranking them directly.
	const shadowCaster = rings.reduce((best, meta) =>
		meta.intensity_scale > best.intensity_scale ? meta : best
	);

	const promises: Promise<void>[] = [];
	for (const ringMeta of rings) {
		if (ctx) {
			// A bundle mixes works (Saturn: Björn Jónsson's photometry, NSSDCA's
			// vertical extents) — credit each for its own part.
			for (const src of ringMeta.sources)
				ctx.credits.registerImagery('rings', bodyId, systemId, {
					...src,
					description: ringMeta.description
				});
		}
		promises.push(
			loadRingNode(bodyId, ringMeta, maxTextureSize).then((node) => {
				if (!node) return;
				if (bo.rings.some((r) => r.mesh.userData.ringBundle === ringMeta.bundle)) {
					// A concurrent reload finished first — drop ours.
					node.mesh.geometry.dispose();
					(node.mesh.material as Material).dispose();
					return;
				}
				node.mesh.userData.ringBundle = ringMeta.bundle;
				node.light.planet = ringPlanet(radii, bo.radiusScene);
				// The per-frame pole sync only runs when the clock moves, so a paused
				// view would keep the unrotated ring until play resumes.
				const host = bo.mesh ?? bo.model;
				if (host) node.mesh.quaternion.copy(host.quaternion);
				bo.rings.push(node);
				bo.root.add(node.mesh);
				// Analytical ring shadow on the body itself. The material is built
				// as a MeshStandardMaterial in `buildMajorBodies`; this swaps in an
				// onBeforeCompile that adds a ray-march to the ring plane after the
				// standard lighting calc.
				if (bo.mesh && ringMeta === shadowCaster) {
					const material = bo.mesh.material as MeshStandardMaterial;
					node.planetShadow = attachRingShadowToPlanet(
						material,
						node.innerScene,
						node.outerScene,
						node.transparency,
						node.intensityScale
					);
					// Faint rings get no patch loop on the planet.
					if (peakRingshine(node.light.profile, node.light.planet) >= SHINE_FLOOR) {
						node.ringshine = attachRingshine(material);
					}
					// The rings shade the scattering shell's air column too, sharing
					// the same per-frame uniform refs.
					if (bo.atmosphere) {
						attachRingShadowToAtmosphere(
							bo.atmosphere,
							node.planetShadow,
							node.transparency,
							node.innerScene,
							node.outerScene
						);
					}
				}
				// Reverse direction: configure the ring's own analytical body-shadow
				// with the body's oblate-spheroid extent. Saturn is essentially
				// biaxial (a ≈ b), so collapsing the two equatorial axes to their
				// mean is exact enough for the limb of the cast shadow. Haumea is
				// not, and its shadow limb is correspondingly approximate.
				if (radii) {
					node.planetShadowOnRing.uPlanetEquatorialScene.value = kmToScene((radii.a + radii.b) / 2);
					node.planetShadowOnRing.uPlanetPolarScene.value = kmToScene(radii.c);
				}
			})
		);
	}
	return promises;
}

/** The body as a spheroid about its pole: the mean equatorial radius and the
 *  polar radius, or a sphere where the body has no radii. */
function ringPlanet(radii: BodyRadii | undefined, radiusScene: number): Spheroid {
	return radii
		? { equatorial: kmToScene((radii.a + radii.b) / 2), polar: kmToScene(radii.c) }
		: { equatorial: radiusScene, polar: radiusScene };
}
