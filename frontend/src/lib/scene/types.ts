import type {
	Group,
	Line,
	Mesh,
	MeshStandardMaterial,
	Object3D,
	Points,
	Sprite,
	Texture
} from 'three';
import type { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import type { CreditFields } from '#lib/credits/imagery-layers.ts';
import type { LabelAnnotation } from './label/annotations';
import type { RingNode } from './objects/surface/rings';
import type { CloudShadow } from './objects/surface/cloud-shadow';
import type { CloudNode } from './objects/surface/clouds';
import type { EmissiveLayer } from './objects/surface/night-lights';
import type { AppliedAppearance } from './objects/body/appearance';
import type { AtmosphereNode } from './objects/surface/atmosphere';
import type { EclipseSelfUniforms } from './objects/surface/eclipse-shadow';
import type { PlanetshineUniforms } from './objects/surface/planetshine';
import type { PhotometryUniforms } from './objects/surface/photometry';
import type { SunTransmittanceUniforms } from './objects/surface/sun-transmittance';
import type { SelfShadowUniforms } from './objects/surface/self-shadow';
import type { TileLayer, TileOverlay } from './objects/surface/tile-overlay';
import type { ReliefTiles } from './objects/surface/relief-tiles';
import type { DisplacementMeta } from './objects/surface/displacement';
import type { PickedSurface, SurfaceMaps } from './objects/body/system';
import type { TerrainWindowState } from './lod/terrain-window';
import type { NoticeSink } from './notice';
import type { LookAngles } from './camera/look-controls';
import type { LabelSeats } from './objects/surface/nomenclature';

/** Mesh/halo screen-size ratio above which the body label is dropped: the mesh
 *  fills enough of the view to identify itself, and the silhouette-centre offset
 *  would otherwise strand the name out near the limb. */
export const HIDE_LABEL_BODY_HALO_FACTOR = 20;
/** Halo indicator radius — diameter is 32px. */
export const HALO_RADIUS_PX = 16;

/**
 * A texture bundle shipped beside a body's surface map, served from
 * `/v1/textures/{id}/{tier}.webp`. Layers with a payload (height scale, cloud
 * frames) extend it; specular and night-lights carry nothing else.
 */
export interface TextureBundleMeta extends CreditFields {
	id: string;
	tiers: string[];
	type: string;
	tiles?: TilesBlock;
}

/** The tiles of the levels past a pyramid's `max_level`, over the ground of
 *  one regional mosaic, with that mosaic's credit. */
export interface TilePatch extends CreditFields {
	id: string;
	/** The cap the patch is on, past latitude 60°. None for the map. */
	cap?: 'north' | 'south';
	max_level: number;
	/** See `PatchRange`. */
	min_level?: number;
	/** First and last column, then first and last row, at `max_level`. */
	x: [number, number];
	y: [number, number];
	/** See `PatchRange`. */
	rows?: { level: number; x: [number, number][] };
	/** Cache token of this build of the patch: its tiles take it, not the pyramid's. */
	version: string;
	/** How many of the pyramid's own levels, from its finest up, show the
	 *  patch in the tiles under it. Those tiles take the patch's token too. */
	map_levels?: number;
	/** The buildings and trees on its ground, as mesh tiles with their own cache
	 *  token and credits (docs/export-format/tiles.md). */
	structures?: { version: string; credits: CreditFields[] };
}

/**
 * A layer's tile pyramid: the same map cut into tiles at doubling sizes, as
 * fine as its source (docs/export-format/tiles.md). It names its own credit,
 * since it can come from another source than the tiers.
 */
export interface TilesBlock extends CreditFields {
	id: string;
	tile_size: number;
	max_level: number;
	/** Cache token of this build of the pyramid. */
	version: string;
	patches?: TilePatch[];
	/** Maps with frames only: one pyramid per frame, the frames dividing the
	 *  year into equal parts from January. */
	frames?: number;
	/** The layer that the alpha of the tiles holds. Without it, alpha is opaque. */
	alpha?: 'specular';
	/** Sparse pyramids only: the sRGB colour of the open water whose tiles it
	 *  leaves out (see `tile-presence.ts`). */
	ocean?: [number, number, number];
	/** Height pyramids only: `km = bias_km + scale_km · value / 65535`. */
	scale_km?: number;
	bias_km?: number;
	/** Height pyramids with unmapped ground only: the km at which the globe
	 *  stands there. Blue is 255 on that ground, and no other pixel has it. */
	null_km?: number;
}

/** The centre of a star system comes before its stars, as the Sun comes before
 *  its planets. */
export const SYSTEM_CENTRE_PRIORITY = -1;

export function typePriority(type: ObjectType): number {
	switch (type) {
		case ObjectType.STAR:
		case ObjectType.EXTRASOLAR:
			return 0;
		case ObjectType.PLANET:
		case ObjectType.EXOPLANET:
			return 1;
		case ObjectType.DWARF_PLANET:
			return 2;
		case ObjectType.MOON:
			return 3;
		default:
			return 4; // asteroid subtypes, comet, etc.
	}
}

/** True when the scene draws the body: it has a place, it is not the hidden
 *  half of a carried pair, its spin does not wait on its nutation terms, and
 *  the map it stands on does not hide it. */
export function isDrawn(bo: BodyObjects): boolean {
	return bo.body.position !== null && !bo.carried && !bo.body.nutPrecAwaited && !bo.hiddenByMap;
}

export interface BodyObjects {
	body: PositionedBody;
	/** It stands on ground whose map has names of its own (`hasOwnNames`), and
	 *  the reader did not select it. */
	hiddenByMap?: boolean;
	/** Parent of everything the body draws in the main scene, at the place of
	 *  the body. Visible only while the body has a place. */
	root: Group;
	/** Holds the label. */
	group: Group;
	/** Buildings that stand on the ground, near the camera only. */
	structures?: { group: Group; materials: MeshStandardMaterial[]; patch: TilePatch };
	mesh: Mesh | null;
	label: CSS2DObject | null;
	labelHalo: HTMLElement | null;
	/** Stack of caption lines under the name, shown and hidden with it. Built on
	 *  demand by `setLabelAnnotation`; most bodies never get one. */
	labelStack: HTMLElement | null;
	/** The lines in that stack, by kind. */
	labelAnnotations?: Partial<Record<LabelAnnotation, HTMLElement>>;
	/** Viewport-pinned model-load spinner, shown when the halo would be hidden. */
	loadingEl: HTMLElement | null;
	/** The hidden half of a carried pair: the marker of its carrier stands for both. */
	carried?: boolean;
	corona: Sprite | null;
	starPoint: Points | null;
	/** The dot of a planet of another star, in its label group. */
	planetDot?: Points;
	/** Thin trails use `Line`; wider trails use a `Mesh` of expanded quads. */
	trail: Line | Mesh | null;
	radiusScene: number;
	/** Scene units per model unit for a loaded spacecraft mesh, when its bundle
	 *  distinguishes the craft body from what it deploys: the mesh is drawn on
	 *  its full span while `radiusScene` shrinks to the body. Undefined ⇒ the
	 *  two are the same and `radiusScene` serves both. */
	modelUnitOverride?: number;
	/**
	 * True once SPICE triaxial radii have been applied as a non-uniform scale.
	 * Gates re-application against the now-bumped `radiusScene`. Reset on mesh teardown.
	 */
	radiiApplied?: boolean;
	/** Semi-axes (scene units) in mesh-local x/y/z order — set with the triaxial
	 *  scale. Present only on oblate bodies; drives ellipsoid label occlusion +
	 *  anchor placement. Undefined ⇒ treated as a sphere of `radiusScene`. */
	semiAxesScene?: [number, number, number];
	/** Cached distance from camera, computed once per frame. */
	cachedDist: number;
	/** Set per-frame by the visibility pre-pass: the label's right-limb anchor
	 *  projects outside the viewport, so the name would be off screen too. Drives
	 *  dropping it. */
	labelAnchorOffscreen?: boolean;
	/** The name sits across the middle of a volume that outgrew its halo
	 *  (`applyLabelDisplay`), not right of the halo or limb. */
	labelCentred?: boolean;
	/** The name sits left of the halo or of the left limb, because a trip
	 *  label holds its right (`cullOverlappingLabels`). */
	labelLeft?: boolean;
	/** Screen px from the disc's centre to the limb its name hangs on; 0 or
	 *  unset while the name sits beside a halo. */
	labelLimbPx?: number;
	/** Width/height segment count of the mesh's current SphereGeometry; undefined for virtual bodies. */
	currentSegments?: number;
	availableTiers?: string[];
	/** The map the body draws: the reader's, else the best this embed may
	 *  serve. Undefined where it has none. */
	surfaceMap?: PickedSurface;
	/** The map whose picture came in last. Read it through `shownMap`: until a
	 *  new picture is in, the one before stays on the ground. */
	pictureMap?: PickedSurface;
	/** The maps the body can draw, the system its credits count for, and the
	 *  radii of its ellipsoid. */
	surfaceMaps?: {
		systemId: string;
		maps: SurfaceMaps;
		radii?: { a: number; b: number; c: number };
	};
	/** The maps were asked for, and nothing has released them since. */
	mapsWanted?: boolean;
	/** Bundle the surface map is read from when it is not the body's own —
	 *  a fallback map this viewer may serve, where the best one it cannot. */
	textureBundleId?: string;
	textureTier?: string;
	/** Frame count for `cylindrical_monthly` textures; undefined for single-frame bodies. */
	availableFrames?: number;
	/** Currently loaded 1-based frame index (1..availableFrames). */
	textureFrame?: number;
	/** A tier or frame swap is currently in flight. */
	textureLoading?: boolean;
	/** Bumped on unload; an in-flight swap whose captured value is now stale
	 *  discards its result instead of re-attaching a texture that's no longer wanted. */
	textureLoadGen?: number;
	/** The surface map this body draws is an artist's impression. */
	artistImpression?: boolean;
	/** Tile pyramid of the surface map this body draws, where it has one. */
	surfaceTiles?: TilesBlock;
	/** The tile windows drawn over the surface map while the camera is close. */
	tileOverlay?: TileOverlay;
	/** Cached screen-pixel width of the label name text. */
	labelTextWidth?: number;
	/** Minor-promoted halo: rendered as a small ring; expands on hover. From {@link MINOR_PROMOTED_IDS}. */
	isMinor: boolean;
	/** Ring bundles, inner → outer. Saturn owns three (D ring, measured main
	 *  rings, tenuous outer rings); the others one. Index 0 is not special —
	 *  the shadow caster is chosen by opacity when the bundles load. */
	rings: RingNode[];
	clouds: CloudNode | null;
	/** The shadow of the clouds in the ground's shader, from the first cloud on. */
	cloudShadow?: CloudShadow;
	/** The body ships a cloud layer. Its measured albedo counts the clouds. */
	cloudsShipped?: boolean;
	atmosphere: AtmosphereNode | null;
	/** Specular/roughness map. Stays at the low tier — binary mask doesn't benefit from LOD. */
	specularMap: Texture | null;
	/** The map's own emissive layer, its map and that map's tile pyramid:
	 *  night lights or a glow, one owner for the slot. The map stays at the
	 *  low tier; the tiles carry the detail. A host's night picture can stand
	 *  on the material in its place. */
	emissive: { layer: EmissiveLayer; map: Texture; tiles?: TilesBlock } | null;
	/** The tile windows drawn over the emissive map while the camera is close. */
	emissiveTiles?: TileLayer;
	/** The host's own pictures on this body, and the map's own that they
	 *  displaced. Undefined on a body no host has re-dressed. */
	appearance?: AppliedAppearance;
	/** Displacement/height map. Starts at the low tier; the texture-LOD pass
	 *  upgrades it by altitude so the terrain window has data to refine into. */
	displacementMap: Texture | null;
	/** Displacement metadata, kept for altitude-driven tier swaps. */
	displacementMeta?: DisplacementMeta;
	/** Loaded displacement tier; undefined while none is attached. */
	displacementTier?: string;
	/** A displacement tier swap is in flight. */
	displacementLoading?: boolean;
	/** Active close-zoom terrain window (non-uniform grid); null/undefined when
	 *  the mesh carries a uniform SphereGeometry. */
	terrainWindow?: TerrainWindowState | null;
	/** Terrain self-shadow + relief uniforms; set alongside the displacement map. */
	selfShadow: SelfShadowUniforms | null;
	/** The height tile windows that give the slope of the ground up close. */
	reliefTiles?: ReliefTiles;
	/** Per-body eclipse-shadow uniforms; null on stars and barycenters. */
	eclipseShadow: EclipseSelfUniforms | null;
	/** The light of nearby bodies on this one. Null on stars, on craft and on bodies with no surface drawn. */
	planetshine: PlanetshineUniforms | null;
	/** The law of the ground, shared by the sphere and the shape model. Null on stars and on bodies with no surface drawn. */
	photometry: PhotometryUniforms | null;
	/** Sun-transmittance patches on the body (and cloud) materials, kept so
	 *  {@link applyRadiiToMesh} can re-sync them to the SPICE equatorial radius
	 *  — their β/height normalisation is baked at attach time. */
	sunTint?: SunTransmittanceUniforms[];
	/** Surface-feature labels attached to the body mesh (sphere path) or to
	 *  {@link nomenclatureAnchor} (shape-model path); null when not loaded. */
	nomenclatureLabels: CSS2DObject[] | null;
	/** Identity-scale parent for shape-model feature labels — the hidden sphere
	 *  mesh can't host them (invisible + non-uniform triaxial scale). Receives
	 *  the same IAU orientation as the overlay model each frame. */
	nomenclatureAnchor?: Group | null;
	/** Parallel to {@link nomenclatureLabels}: drawn feature diameter in metres,
	 *  with a fallback for records that omit it; 0 for a feature that is labelled
	 *  only while selected. */
	nomenclatureDiamsM?: Float32Array;
	/** Distance of the outermost label from its parent's origin, in parent-local
	 *  units: bounds how near the camera any label can be. */
	nomenclatureMaxRadial?: number;
	/** Sphere path only: what keeps the labels on the drawn ground. */
	nomenclatureSeats?: LabelSeats;
	/** Parallel to {@link nomenclatureLabels}, shape-model path only: body-fixed
	 *  surface normals (xyz triplets) for the per-frame local-horizon test. */
	nomenclatureNormals?: Float32Array;
	/** Parallel to {@link nomenclatureLabels}: cached label text width in px; `-1`
	 *  until first successful `offsetWidth` measurement. */
	nomenclatureWidths?: Float32Array;
	/** Parallel to {@link nomenclatureLabels}: last computed screen-space center
	 *  written by the visibility pass; `NaN` when the label is hidden. Read by
	 *  the collision cull. */
	nomenclatureSX?: Float32Array;
	nomenclatureSY?: Float32Array;
	/** Index into {@link nomenclatureLabels} of the URL-selected feature, or
	 *  `-1` when none. The visibility + collision passes exempt this label
	 *  from per-feature size / hemisphere / overlap rejection so the focused
	 *  feature is always shown while the body-level zoom gate passes. */
	nomenclatureActiveIndex?: number;
	/** True iff the probe's landed record covers the current jd. Drives the
	 *  spacecraft halo glyph swap (flying → landed octagon). */
	isLanded?: boolean;
	/** True iff the active landed record is a crash site: the craft is placed
	 *  there, but its model stays hidden. */
	isCrashed?: boolean;
	/** Written by the throttled body cull. Lets the nomenclature cull skip
	 *  dimmed labels' rects, so it doesn't over-cull features against a
	 *  near-invisible body. Undefined before the first cull → treated as maximized. */
	labelMaximized?: boolean;
	/** Sphere pulled off the camera layer: under half a pixel on screen, or a
	 *  star's disc while its point is drawn. */
	meshSubPixel?: boolean;
	/** Frame slot this body moves on while hidden (see `updatePositions`). */
	staggerSlot?: number;
	/** Cached to avoid redundant halo style writes. */
	haloShare?: number;
	/** `loadingEl` display as last written by `applyLabelDisplay`. */
	loadingShown?: boolean;
	/** Loaded GLTF root for spacecraft 3D models; null when not focused or no model bundle. */
	model: Object3D | null;
	/** Main-scene mount for a natural body's `model`: a wrapper under `group`
	 *  scaled to `modelUnitScene`, so unit-scale model conventions hold inside
	 *  it. Spacecraft models render in the overlay scene and have none. */
	modelRoot?: Group | null;
	/** Slug of the currently loaded model bundle. */
	modelName?: string;
	/** In-flight model load, shared by concurrent loadBodyModel calls so every
	 *  caller's settle-time work waits on the same load. */
	modelLoadPromise?: Promise<void>;
	/** Bumped by unload; in-flight loads re-check after each await and abort if it changed. */
	modelLoadEpoch?: number;
	/** Nothing physical to draw — drives the close-range note under the label.
	 *  `'radius'`: natural body, no measured size. `'model'`: spacecraft, no GLB. */
	noPhysical?: 'model' | 'radius';
	/** Focus has run `upgradeBodyMesh` on this body. Trails for halo-only types
	 *  are deferred until then, and `mesh` alone can't stand in for it: a body
	 *  with no measured size never gets a sphere, so it would wait forever. */
	focusUpgraded?: boolean;
}

export interface Callbacks {
	/** Where data-coverage conditions are reported. */
	notices: NoticeSink;
	/** `body` is in view. `orbited` is the body the camera orbits: for a landed
	 *  probe, the body it stands on. `picked`: the reader clicked `body`. */
	onFocusChange(
		body: PositionedBody | undefined,
		orbited: PositionedBody | undefined,
		picked: boolean
	): void;
	/** The reader clicked a star or a nebula. It takes the focus once it loads. */
	onStarPick?(): void;
	/** The clock is about to advance. `inView` is the body in view, if any. */
	beforeClock?(inView: PositionedBody | undefined): void;
	/** Start of a drawn frame: the bodies hold this frame's positions and the
	 *  camera has not been moved yet. `dtMs` is 0 on a frame that follows a
	 *  skipped one. */
	onFrame?(jd: number, dtMs: number): void;
	/** End of a drawn frame that left the map at rest, once per rest. */
	onIdle?(): void;
	/** Where the camera now orbits, and how the view is turned off that pose:
	 *  left out for a level view. */
	onCameraPosition?(latitude: number, longitude: number, zoom: number, look?: LookAngles): void;
	/** The view's heading off north turned, in radians as {@link LookAngles}
	 *  has it: live, through gestures and flights, for a compass. */
	onHeading?(heading: number): void;
	/** Number of user-promoted bodies that can be cleared (excludes the focused
	 *  body — clearing it would leave the camera pointed at a torn-down mesh). */
	onUserPromotedChange?(count: number): void;
	/** Click on a nomenclature surface-feature label; carries lat/lon/diameterM
	 *  so the caller can fly the camera without another lookup. */
	onFeatureSelect?(
		bodyId: string,
		featureId: FeatureId,
		lat: number,
		lon: number,
		diameterM: number
	): void;
	/** Click on a constellation's name: `slug` is its collection page. */
	onConstellationSelect?(slug: string, figure: string, name: string): void;
}

/** A camera pose around the focused body: body-fixed latitude/longitude and
 *  distance in scene units. */
export interface CameraView {
	latitude: number;
	longitude: number;
	zoom: number;
	/** The view's turn off the orbit pose; level when left out. */
	look?: LookAngles;
}

/** Where a map opens: the body to settle on and the camera around it. */
export interface InitialView extends CameraView {
	id: string;
}
