import {
	Color,
	Group,
	type Material,
	Mesh,
	MeshStandardMaterial,
	Scene,
	SphereGeometry
} from 'three';
import { resolveBodyColor } from '#lib/body-color.ts';
import { MINOR_PROMOTED_IDS, SUN_ABS_G, SUN_TEFF } from '#lib/constants.ts';
import { starDiscLuminance } from '#lib/scene/exposure/units.ts';
import { kmToScene } from '#lib/math/units.ts';
import {
	ObjectType,
	effectiveRadiusKm,
	isAsteroid,
	isDiscless,
	isNaturalBody,
	type PositionedBody
} from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { createLabel, getLabelVariant, hasLargeLabel } from '../../label/factory';
import { host } from '#lib/host.ts';
import { attachCanvasForwarders } from '../../label/forward';
import { buildStarExtras, makeStarSurfaceMaterial, type StarExtras } from '../sun';
import { photosphereColour, starCssColour } from '../../starfield/colour';
import { getAtmosphereParams } from '#lib/fetch/atmospheres.ts';
import { buildAtmosphereNode, type AtmosphereNode } from '../surface/atmosphere';
import { attachEclipseShadowToBody, type EclipseSelfUniforms } from '../surface/eclipse-shadow';
import { attachCameraRelative } from '../surface/camera-relative';
import {
	attachSurfacePhotometry,
	makePhotometryUniforms,
	type PhotometryUniforms
} from '../surface/photometry';
import { attachPlanetshine, type PlanetshineUniforms } from '../surface/planetshine';
import { untexturedSurfaceColour } from './surface-albedo';
import {
	attachSunTransmittanceToBody,
	type SunTransmittanceUniforms
} from '../surface/sun-transmittance';
import { detachSelfShadow } from '../surface/self-shadow';
import { isModelBearing, unloadBodyModel } from './model';
import { disposeReliefTiles } from '../surface/relief-tiles';
import { disposeTileOverlay } from '../surface/tile-overlay';
import type { BodyObjects } from '../../types';
import { makePlanetDot } from '../../exoplanets/dot';

export function disposeMaterial(mat: Material | Material[]): void {
	if (Array.isArray(mat)) for (const m of mat) m.dispose();
	else mat.dispose();
}

const STAR_SPHERE_SEGMENTS = 96;
/** Initial mesh detail — deliberately the sphere-LOD floor. `updateSphereLOD`
 *  up-steps geometry once a body covers real screen space; building all ~200
 *  bodies at 64 segments cost 150ms+ of startup. */
const BODY_SPHERE_SEGMENTS = 24;

export function buildMajorBodies(
	bodies: PositionedBody[],
	scene: Scene,
	clickables: Mesh[],
	meshToBody: Map<Mesh, PositionedBody>,
	bodyObjects: Map<string, BodyObjects>,
	rendererElement: HTMLCanvasElement,
	handleFocus: (body: PositionedBody) => void,
	onHoverChange?: (id: string, hovered: boolean) => void,
	/** Force halo-only + minor treatment for these ids, so group half-promotion
	 *  can collapse otherwise-meshy SPACECRAFT entries to halo + on-hover label, no trail. */
	halfPromoteIds?: ReadonlySet<string>
): void {
	for (const body of bodies) {
		const id = body.data.id;
		const isHalfPromoted = halfPromoteIds?.has(id) ?? false;
		// Halo-only types render as label + halo, no sphere; per-frame loops
		// skip entries with mesh === null. Trails are built separately. The
		// starfield draws an extrasolar object.
		const t = body.data.objectType;
		const isVirtual =
			isHalfPromoted ||
			t === ObjectType.EXTRASOLAR ||
			(t === ObjectType.EXOPLANET && !body.data.mapped) ||
			t === ObjectType.BARYCENTER ||
			t === ObjectType.LAGRANGE_POINT ||
			t === ObjectType.COMET ||
			isAsteroid(t) ||
			body.data.orbitalSource === OrbitalSource.SPICE_PROBE;
		const color = resolveBodyColor(body.data);
		const radiusKnown = Number.isFinite(body.data.radiusKm) && body.data.radiusKm > 0;
		const radius = isDiscless(body.data) ? 0 : kmToScene(effectiveRadiusKm(body.data));
		const isStar = t === ObjectType.STAR;
		// No measured size → halo only, no fallback sphere (model-bearing types
		// use the overlay instead, so an unknown radius there is expected).
		const modelBearing = isModelBearing(body);
		const noPhysical: 'model' | 'radius' | undefined =
			!modelBearing && isNaturalBody(t) && !radiusKnown ? 'radius' : undefined;

		// repositionAll() puts the root at the focus-relative place each frame.
		// Hidden until the visibility pass finds the body has a place.
		const root = new Group();
		root.visible = false;
		const group = new Group();
		root.add(group);
		const planetDot = t === ObjectType.EXOPLANET ? makePlanetDot(color) : undefined;
		if (planetDot) group.add(planetDot);

		let mesh: Mesh | null = null;
		let starExtras: StarExtras | null = null;
		let eclipseShadow: EclipseSelfUniforms | null = null;
		let planetshine: PlanetshineUniforms | null = null;
		let photometry: PhotometryUniforms | null = null;
		let atmosphere: AtmosphereNode | null = null;
		let sunTint: SunTransmittanceUniforms[] | undefined;
		if (!isVirtual && !noPhysical) {
			// The label keeps the Sun's UI colour; the corona and disc take its true one.
			if (isStar) starExtras = buildStarExtras(root, radius, starCssColour(SUN_TEFF, null));

			const segments = isStar ? STAR_SPHERE_SEGMENTS : BODY_SPHERE_SEGMENTS;
			const geometry = new SphereGeometry(radius, segments, segments);
			const material = isStar
				? makeStarSurfaceMaterial(
						new Color(...photosphereColour(SUN_TEFF, null)),
						starDiscLuminance(SUN_ABS_G, effectiveRadiusKm(body.data))
					)
				: new MeshStandardMaterial({ color: untexturedSurfaceColour(body.data) });
			mesh = new Mesh(geometry, material);
			// Model-bearing types use the model overlay — hide the sphere so it can't flash.
			if (modelBearing) mesh.visible = false;
			if (!isStar) {
				// Body-on-body shadows are analytical (fragment shader); shadow map unused.
				eclipseShadow = attachEclipseShadowToBody(material as MeshStandardMaterial);
				attachCameraRelative(mesh, material as MeshStandardMaterial);
				photometry = makePhotometryUniforms(body.data.lunarWeightScale);
				attachSurfacePhotometry(material as MeshStandardMaterial, id, photometry);
				// Planetshine follows the Sun, which lights no planet of another star.
				if (!modelBearing && t !== ObjectType.EXOPLANET) {
					planetshine = attachPlanetshine(material as MeshStandardMaterial);
				}
			}
			root.add(mesh);

			clickables.push(mesh);
			meshToBody.set(mesh, body);

			// Scattering shell, centred on the body.
			const atmoParams = isStar ? undefined : getAtmosphereParams(id);
			if (atmoParams) {
				atmosphere = buildAtmosphereNode(atmoParams, radius, effectiveRadiusKm(body.data));
				root.add(atmosphere.mesh);
				if (eclipseShadow) {
					sunTint = [
						attachSunTransmittanceToBody(
							material as MeshStandardMaterial,
							atmoParams,
							radius,
							effectiveRadiusKm(body.data),
							eclipseShadow,
							atmosphere
						)
					];
				}
			}
		}

		const variant = getLabelVariant(body);
		const isLarge = hasLargeLabel(body);
		// Curated frontend list ∪ data-driven `m` flag (moons with no IAU name).
		const isMinor = isHalfPromoted || MINOR_PROMOTED_IDS.has(id) || body.data.isMinor === true;
		const label = createLabel(
			color,
			body.data.name ?? '',
			variant,
			host().bodyHref(id, body.data.name ?? ''),
			() => handleFocus(body),
			isLarge,
			onHoverChange ? (hovered) => onHoverChange(id, hovered) : undefined,
			isMinor
		);
		if (label) {
			attachCanvasForwarders(label.element, rendererElement);
			group.add(label);
		}

		scene.add(root);
		const labelHalo = label ? (label.element.firstElementChild as HTMLElement) : null;
		if (labelHalo) {
			labelHalo.dataset.origBorder = labelHalo.style.border;
		}
		bodyObjects.set(id, {
			body,
			root,
			group,
			mesh,
			label,
			labelHalo,
			labelStack: null,
			loadingEl: null,
			corona: starExtras?.corona ?? null,
			starPoint: starExtras?.starPoint ?? null,
			planetDot,
			// Trail is built later via buildTrails() to defer 100K+ Kepler solves.
			trail: null,
			radiusScene: radius,
			cachedDist: 0,
			currentSegments:
				isVirtual || noPhysical ? undefined : isStar ? STAR_SPHERE_SEGMENTS : BODY_SPHERE_SEGMENTS,
			isMinor,
			noPhysical,
			rings: [],
			clouds: null,
			atmosphere,
			sunTint,
			specularMap: null,
			emissive: null,
			displacementMap: null,
			selfShadow: null,
			eclipseShadow,
			planetshine,
			photometry,
			nomenclatureLabels: null,
			model: null
		});
	}
}

/**
 * True for types that auto-promote to halo+label but swap to a full sphere on
 * focus (and back on un-focus). Barycenters/Lagrange points are halo-only too
 * but have no physical body, so they never upgrade.
 */
export function isMeshUpgradable(body: PositionedBody): boolean {
	const t = body.data.objectType;
	return (
		t === ObjectType.COMET || isAsteroid(t) || body.data.orbitalSource === OrbitalSource.SPICE_PROBE
	);
}

/**
 * Add the sphere mesh (+ atmosphere, eclipse shadow, clickable registration) to
 * an existing halo-only {@link BodyObjects} entry. No-op if a mesh already
 * exists. Caller re-runs `buildTrails` for non-probe types that had no trail.
 */
export function upgradeBodyMesh(
	bo: BodyObjects,
	scene: Scene,
	clickables: Mesh[],
	meshToBody: Map<Mesh, PositionedBody>
): void {
	if (bo.mesh !== null) return;
	const { body, radiusScene } = bo;
	bo.focusUpgraded = true;
	const modelBearing = isModelBearing(body);
	// No measured size → stay halo-only; nothing to build.
	if (!modelBearing && !(Number.isFinite(body.data.radiusKm) && body.data.radiusKm > 0)) {
		bo.noPhysical = 'radius';
		return;
	}
	const segments = BODY_SPHERE_SEGMENTS;
	const geometry = new SphereGeometry(radiusScene, segments, segments);
	const material = new MeshStandardMaterial({ color: untexturedSurfaceColour(body.data) });
	const mesh = new Mesh(geometry, material);
	// Probes are model-bearing — hide the sphere.
	if (modelBearing) mesh.visible = false;
	bo.root.add(mesh);
	bo.mesh = mesh;
	clickables.push(mesh);
	meshToBody.set(mesh, body);
	bo.eclipseShadow = attachEclipseShadowToBody(material);
	attachCameraRelative(mesh, material);
	bo.photometry = makePhotometryUniforms(body.data.lunarWeightScale);
	attachSurfacePhotometry(material, body.data.id, bo.photometry);
	if (!modelBearing) bo.planetshine = attachPlanetshine(material);
	bo.currentSegments = segments;

	const atmoParams = getAtmosphereParams(body.data.id);
	if (atmoParams) {
		bo.atmosphere = buildAtmosphereNode(atmoParams, radiusScene, effectiveRadiusKm(body.data));
		bo.root.add(bo.atmosphere.mesh);
		bo.sunTint = [
			attachSunTransmittanceToBody(
				material,
				atmoParams,
				radiusScene,
				effectiveRadiusKm(body.data),
				bo.eclipseShadow,
				bo.atmosphere
			)
		];
	}
}

/**
 * Reverse of {@link upgradeBodyMesh}: dispose the sphere mesh, atmosphere, and
 * eclipse shadow, reverting to a labelled halo. Non-probe types also lose their
 * trail; probes keep theirs (halo-only mode is "halo + trail, no mesh").
 */
export function downgradeBodyMesh(
	bo: BodyObjects,
	scene: Scene,
	clickables: Mesh[],
	meshToBody: Map<Mesh, PositionedBody>
): void {
	bo.focusUpgraded = false;
	// Dispose the 3D model first to release its textures + geometry before the
	// sphere teardown below.
	unloadBodyModel(bo);
	const mesh = bo.mesh;
	if (mesh) {
		// Material dispose below doesn't release textures, and a high-tier
		// DataTexture pins its full CPU-side buffer.
		if (bo.displacementMap) {
			bo.displacementMap.dispose();
			bo.displacementMap = null;
			bo.displacementTier = undefined;
			detachSelfShadow(bo.selfShadow);
			bo.selfShadow = null;
		}
		// The windows hang off the material that is about to go.
		disposeTileOverlay(bo);
		bo.tileOverlay = undefined;
		bo.emissiveTiles = undefined;
		disposeReliefTiles(bo);
		bo.reliefTiles = undefined;
		bo.terrainWindow = null;
		mesh.removeFromParent();
		mesh.geometry.dispose();
		disposeMaterial(mesh.material);
		const idx = clickables.indexOf(mesh);
		if (idx >= 0) clickables.splice(idx, 1);
		meshToBody.delete(mesh);
		bo.mesh = null;
		bo.currentSegments = undefined;
		bo.eclipseShadow = null;
		bo.planetshine = null;
		bo.photometry = null;
		bo.sunTint = undefined;
		// Re-upgrade builds a fresh identity-scale mesh, so triaxial scale must
		// be reapplied; `bo.radiusScene` keeps its bumped value for that.
		bo.radiiApplied = false;
		bo.semiAxesScene = undefined;
	}

	if (bo.atmosphere) {
		const atmoMesh = bo.atmosphere.mesh;
		atmoMesh.removeFromParent();
		atmoMesh.geometry.dispose();
		disposeMaterial(atmoMesh.material);
		bo.atmosphere = null;
	}

	const isProbe = bo.body.data.orbitalSource === OrbitalSource.SPICE_PROBE;
	if (bo.trail && !isProbe) {
		scene.remove(bo.trail);
		bo.trail.geometry.dispose();
		disposeMaterial(bo.trail.material);
		bo.trail = null;
	}
}
