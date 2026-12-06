import { type Color, type MeshStandardMaterial, Quaternion, type Vector2, Vector3 } from 'three';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { SUN_ID } from '#lib/constants.ts';
import { sunIrradianceFactor } from '#lib/scene/lighting.ts';
import { kmToScene } from '#lib/math/units.ts';
import {
	RING_MIN_VISIBLE_ALPHA,
	RING_THICKNESS_LAYERS_MAX
} from '#lib/scene/objects/surface/rings.ts';
import {
	fillPlanetLight,
	ringshinePatches,
	writeRingshine
} from '#lib/scene/objects/surface/ring-light.ts';
import { shineAlbedo } from './planetshine-uniforms';

// IAU nominal solar radius; over the ring-planet distance this gives the
// sun's angular radius, which sets the penumbra widths of both ring-shadow
// ray-marches.
const SUN_RADIUS_SCENE = kmToScene(695_700);

const SHEETS_PER_PX = 2;

/** The light between a planet and its rings is made again when sin B moves by this. */
const SIN_B_STEP = 1e-4;
/** Rings smaller than this on screen keep the light they have. */
const RING_LIGHT_MIN_PX = 2;

const tmp = new Vector3();
const _axis = new Vector3();
const _sunLocal = new Vector3();
const _inverse = new Quaternion();

/** How the nearest part of a ring annulus sits relative to the camera: `dist`
 *  in scene units, `sinToPole` = how edge-on the sheet stack reads onscreen.
 *  Measured from the annulus's closest point, not its centre — from just
 *  above Saturn's B ring the centre is face-on but the material underfoot is edge-on. */
function annulusView(
	camPos: Vector3,
	center: Vector3,
	poleDir: Vector3,
	innerScene: number,
	outerScene: number
): { dist: number; sinToPole: number } {
	tmp.subVectors(camPos, center);
	const axial = tmp.dot(poleDir);
	// Radial distance in the ring plane, after removing the out-of-plane part.
	const radial = Math.sqrt(Math.max(tmp.lengthSq() - axial * axial, 0));
	const clamped = Math.min(Math.max(radial, innerScene), outerScene);
	// Camera → closest point, split into its in-plane and along-pole legs.
	const gap = radial - clamped;
	const dist = Math.sqrt(gap * gap + axial * axial);
	return { dist, sinToPole: dist > 0 ? Math.abs(gap) / dist : 1 };
}

/**
 * Refresh per-frame ring + planet-ring-shadow uniforms for every bundle of
 * every ringed body. `realistic` scales pre-lit albedo by inverse-square solar
 * distance (scene lights never touch the ring ShaderMaterial). `gain` is the
 * exposure over the one of the fixed lights. `overexpose`
 * renders peak-normalised channel values unscaled, lifting faint systems to
 * full visibility. `pxPerRad` drives the sheet-stack LOD.
 */
export function updateRingShaders(
	bodyObjects: Map<string, BodyObjects>,
	focusTruePos: Vec3,
	realistic: boolean,
	gain: number,
	overexpose: boolean,
	camPos: Vector3,
	pxPerRad: number
): void {
	const sunPos = bodyObjects.get(SUN_ID)?.body.position;
	if (!sunPos) return;
	const [fx, fy, fz] = focusTruePos;
	for (const bo of bodyObjects.values()) {
		const at = bo.body.position;
		if (!bo.rings.length || !at) continue;
		const [bx, by, bz] = at;

		for (const ring of bo.rings) {
			// Bundles whose peak opacity can't reach a displayable value are
			// skipped rather than drawn into nothing — they still cost a
			// full-screen fill and a shadow march. Zeroing the intensity (not
			// just hiding the mesh) also short-circuits the ring-shadow
			// marches in the planet and atmosphere shaders.
			const visible = overexpose || ring.intensityScale >= RING_MIN_VISIBLE_ALPHA;
			ring.mesh.visible = visible;
			const intensity = overexpose ? 1 : visible ? ring.intensityScale : 0;
			ring.material.uniforms.uIntensityScale.value = intensity;

			// Body → sun direction (the focus offset cancels, so world == scene-rel).
			const ringSunDir = ring.material.uniforms.uSunDir.value as Vector3;
			ringSunDir.set(sunPos[0] - bx, sunPos[1] - by, sunPos[2] - bz);
			const sunDist = ringSunDir.length();
			const sunAngularRadius = SUN_RADIUS_SCENE / sunDist;
			ring.material.uniforms.uSunAngularRadius.value = sunAngularRadius;
			ring.material.uniforms.uLightScale.value =
				(realistic ? sunIrradianceFactor(sunDist) : 1) * gain;
			ringSunDir.normalize();

			// Shared by both ray-marches: planet-shadow-on-ring (always present)
			// and ring-shadow-on-planet (present once attachRingShadowToPlanet runs).
			const psOnRing = ring.planetShadowOnRing;
			psOnRing.uPlanetCenter.value.set(bx - fx, by - fy, bz - fz);
			if (bo.mesh) {
				psOnRing.uPlanetPoleDir.value.set(0, 1, 0).applyQuaternion(bo.mesh.quaternion);
			}

			// One sheet per pixel the stack spreads across the screen. Seen
			// face-on the sheets project onto each other and one draws the
			// same picture; seen edge-on they need to be a pixel apart or
			// they read as separate lines instead of a filled band. Opacity
			// is re-split to match, so the composite is unchanged either way.
			if (ring.layers) {
				const { dist, sinToPole } = annulusView(
					camPos,
					psOnRing.uPlanetCenter.value,
					psOnRing.uPlanetPoleDir.value,
					ring.innerScene,
					ring.outerScene
				);
				const spreadPx = ((ring.thicknessScene * sinToPole) / Math.max(dist, 1e-9)) * pxPerRad;
				// Two sheets per pixel of spread: at one they alias against the
				// pixel grid and the band reads as stripes again.
				const count = Math.min(
					Math.max(Math.ceil(spreadPx * SHEETS_PER_PX), 1),
					RING_THICKNESS_LAYERS_MAX
				);
				if (ring.layers.count !== count) {
					ring.layers.count = count;
					ring.material.uniforms.uLayerCount.value = count;
					ring.material.uniforms.uLayerAlphaExp.value = 1 / count;
				}
			}

			const ps = ring.planetShadow;
			if (!ps) continue;
			// Shared refs with the atmosphere shell's ring-shadow uniforms.
			ps.uRingShadowIntensity.value = intensity;
			ps.uRingShadowSunAngularRadius.value = sunAngularRadius;
			ps.uRingShadowSunDir.value.copy(ringSunDir);
			ps.uRingShadowPoleDir.value.copy(psOnRing.uPlanetPoleDir.value);
			ps.uRingShadowCenter.value.copy(psOnRing.uPlanetCenter.value);
		}
		updateRingLight(bo, camPos, pxPerRad);
	}
}

/**
 * Refresh the light between a planet and its rings: the ringshine patches of
 * the bundle that casts the shadow, the planet's light on each visible
 * bundle, and their uniforms. The sums run again only when the Sun's
 * elevation over the rings moves, and only for rings big enough to see.
 */
function updateRingLight(bo: BodyObjects, camPos: Vector3, pxPerRad: number): void {
	const caster = bo.rings.reduce((best, ring) =>
		ring.intensityScale > best.intensityScale ? ring : best
	);
	const uniforms = caster.material.uniforms;
	const sunDir = uniforms.uSunDir.value as Vector3;
	const pole = caster.planetShadowOnRing.uPlanetPoleDir.value;
	const center = caster.planetShadowOnRing.uPlanetCenter.value;
	const sinB = Math.min(Math.max(sunDir.dot(pole), -1), 1);
	const light = caster.light;
	const seen =
		(caster.outerScene / Math.max(camPos.distanceTo(center), 1e-12)) * pxPerRad >=
		RING_LIGHT_MIN_PX;
	if (seen && !(Math.abs(sinB - light.patchesSinB) < SIN_B_STEP)) {
		ringshinePatches(light.patches, light.profile, sinB, light.planet);
		light.patchesSinB = sinB;
	}

	// The Sun's azimuth in the ring plane. Any direction serves with the Sun over the pole.
	_axis.copy(sunDir).addScaledVector(pole, -sinB);
	if (_axis.lengthSq() < 1e-12) {
		_axis.set(Math.abs(pole.x) < 0.9 ? 1 : 0, Math.abs(pole.x) < 0.9 ? 0 : 1, 0).cross(pole);
	}
	_axis.normalize();
	if (caster.ringshine) {
		writeRingshine(caster.ringshine, light, _axis, sinB, uniforms.uLightScale.value as number);
	}

	_sunLocal.copy(_axis).applyQuaternion(_inverse.copy(caster.mesh.quaternion).invert());
	for (const ring of bo.rings) {
		if (!ring.mesh.visible) continue;
		if (seen && ring.light.planetLightSinB !== light.patchesSinB) {
			fillPlanetLight(ring.light, light.patchesSinB, light);
		}
		const ringUniforms = ring.material.uniforms;
		(ringUniforms.uSunAzimuth.value as Vector2).set(_sunLocal.x, _sunLocal.z).normalize();
		const albedo = ringUniforms.uPlanetAlbedo.value as Color;
		if (bo.mesh) shineAlbedo(bo, bo.mesh.material as MeshStandardMaterial, albedo);
		else albedo.setRGB(0, 0, 0);
	}
}
