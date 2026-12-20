/**
 * The stars, galaxies and star clusters of the render trees. Each tree has a
 * walk of its own; its nodes load and unload as the camera moves.
 *
 * A node holds the objects of its box that stay visible from farthest away.
 * The magnitude of a box is the apparent magnitude, seen from the camera, of
 * the brightest object that the box can hold (`boxMagnitude`). No object of
 * the box is brighter. The magnitude of a parent is never above the
 * magnitudes of its children, so the walk reaches each child through its
 * parent.
 *
 * The walk takes the boxes under the limit magnitude, brightest first, until
 * the point budget is full. The first box that the budget leaves out sets the
 * drawn limit to its magnitude. Thus that box holds no object bright enough
 * to show, and nothing pops in when it loads later. A box that can hold a
 * very bright object loads whatever the budget. While boxes are still on
 * their way the limit rises no higher than the brightest of them, so a sky
 * that loads does not flash brighter than it will be. A limit already higher
 * stays: to lower it would dim the whole sky on each zoom in.
 *
 * The Milky Way tree (`mw`, parsecs) holds the stars and the Milky Way's star
 * clusters. Its limit increases with the camera's distance from the
 * barycentre, as an exposure does. Near the Sun the sky stays as light as the
 * skybox it takes over from, and a zoom on another star keeps that star's sky.
 * Away from the Sun the dots move onto the glow's exposure (`band.ts`): the
 * glow holds the catalogue's light, so only the stars bright enough at that
 * exposure draw, and the walk fetches only the boxes that hold them.
 *
 * The galaxy tree (`gx`, megaparsecs) holds the galaxies and the star
 * clusters of other galaxies, in V as the stars are, at rest frame: the
 * shader redshifts them from the camera (`galaxy-light.ts`). Its limit rises
 * with the camera's distance from the Sun up to a cap (`galaxyLimitMag`), so
 * the galaxies behind a galaxy in view show and a survey's cone does not burn
 * out. It takes the point budget
 * that the stars leave, and at least a share of it. Far from the Galactic
 * centre the Milky Way's own point takes its light: from the glow once it is
 * a few pixels (`MilkyWayPoint`), or at `milkyWayPointShare` where no glow
 * draws it from outside. The stars give theirs away at `milkyWayPointShare`.
 *
 * Inside the solar system the skybox is the sky. The starfield loads the
 * naked-eye sky there once the boot is over, so the stars are in when the
 * camera leaves, and past the Kuiper belt the dust and the glow load too.
 * Past a distance from the barycentre the whole walk loads, and past a
 * farther one the skybox fades out (`band.ts`): it is the sky seen from the
 * Sun. The stars take the sky there, and each node fades in as it comes.
 *
 * Loaded nodes of every tree share a cache with a byte budget. The node wanted
 * least recently goes first. Each drawn node is one `Points` in its tree's
 * coordinates, under a group per tree that takes them to the floating-origin
 * scene.
 *
 * A click picks an object as it is drawn: the pick pass draws each node with
 * the same shader and uniforms. A node's ID file loads on the first pick in it.
 *
 * A drawn `gx` node loads its shape file once the camera is within its shape
 * range, and draws the sprites of its galaxies (`galaxy-sprite.ts`), which
 * take their points' light as they grow on screen. An exact galaxy draws its
 * own sprite beside its point, so that the two always draw together. A
 * galaxy with an image draws its card (`galaxy-card.ts`) as a child of its
 * sprite, and the card takes the sprite's light as it grows further.
 */

import {
	BufferAttribute,
	BufferGeometry,
	Color,
	Group,
	Mesh,
	Points,
	SphereGeometry,
	Vector3,
	type PerspectiveCamera,
	type Scene,
	type ShaderMaterial
} from 'three';
import { Container, nodeInfo, type NodeInfo } from '#lib/fetch/extrasolar/container.ts';
import {
	ExtrasolarStaleError,
	GALAXY_TREE,
	MILKY_WAY_TREE,
	extrasolarAllowed,
	extrasolarPath,
	fetchExtrasolarFile,
	fetchExtrasolarMetadata,
	inSceneCredits,
	isGalaxyCredit,
	isStarCredit,
	type ExtrasolarCredit,
	type ExtrasolarMetadata,
	type ExtrasolarTree
} from '#lib/fetch/extrasolar/files.ts';
import { extrasolarLookup, homeRow } from '#lib/fetch/extrasolar/lookup.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { eagerMinorsDone } from '#lib/scene/setup/load-gates.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { centrePixelRad } from '#lib/scene/visibility/camera-limits.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { AU_SCALE, kmToScene } from '#lib/math/units.ts';
import { dustBounds } from '#lib/scene/dust/extinction.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import type { NodeSample } from '#lib/scene/dust/node-shift.ts';
import { makeStarSurfaceMaterial, updateStarTransition } from '../objects/sun';
import type { MilkyWayGlow, MilkyWayPoint } from '#lib/scene/glow/milky-way.ts';
import { applyCloudDust } from '#lib/scene/glow/cloud-maps.ts';
import {
	BASE_LIMIT_MAG,
	MILKY_WAY_PREFETCH_AU,
	PREFETCH_AU,
	RELEASE_AU,
	boxDrawMag,
	dotLimit,
	galaxyLimitMag,
	glowExposureShare,
	glowLimitMag,
	milkyWayPointShare,
	milkyWayPx,
	targetLimitMag,
	starsTakeSky
} from './band';
import { blueshift } from '#lib/scene/black-hole/blueshift.ts';
import { hasStarPoint } from '#lib/scene/black-hole/compact.ts';
import { photosphereColour, planckianRgb, starColours } from './colour';
import { NO_REST_COLOUR, TYPICAL_REST_GR, galaxyColours, galaxyLight } from './galaxy-light';
import { CARD_REACH, GalaxyCards, cardSlot, type CardRow, type CardSlot } from './galaxy-card';
import { TYPE_ELLIPTICAL, shapeRows, spriteShare, type ShapeRows } from './galaxy-shape';
import {
	CARD_ROWS,
	extendedLight,
	makeGalaxySprites,
	noRows,
	showSprites,
	type GalaxySprites
} from './galaxy-sprite';
import {
	disposeStarGrid,
	lensSurfaceMaterial,
	MIN_IMAGE_PX,
	setSurfaceLens,
	starGridGeometry,
	surfaceLensUniforms,
	type SurfaceLensUniforms
} from './lens-surface';
import {
	FOCUS_FLOOR_MAG,
	NO_FLOOR,
	NO_TREE_LIMIT,
	exposedMags,
	galaxyAbove,
	starDot,
	makeStarMaterial,
	makeStarPickMaterial,
	starUniforms,
	type StarUniforms
} from './material';
import {
	imageShare,
	lensStarShader,
	pixelAngle,
	StarLensing,
	type NodeLensing,
	type StarImage,
	type StarLens
} from './lens';
import { SUN_TEFF } from '#lib/constants.ts';
import type { ExposureTuning } from '#lib/scene/exposure/auto-exposure.ts';
import { SUN_LUMINANCE, starDiscLuminance } from '#lib/scene/exposure/units.ts';
import { adoptedPlace } from './record';
import type { PickDraw } from '#lib/scene/interaction/gpu-pick.ts';
import type { PickRegistry } from '#lib/scene/interaction/pick-registry.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import {
	PC_SCENE,
	boxDistance,
	boxMagnitude,
	childCentre,
	icrsToTree,
	knownOffsets,
	nodeOrigin,
	sceneToTree,
	treeMatrixElements,
	treeScale,
	treeToScene,
	type Vec3
} from './tree';

/** The trees the starfield draws, in walk order: the stars take the point
 *  budget first. */
const TREES = [MILKY_WAY_TREE, GALAXY_TREE] as const;
const ROOT = 'r';
/** Retry key of `metadata.json`. No node has this name. */
const METADATA = 'metadata.json';
/** Retry key of the Milky Way's record. */
const HOME = 'home_galaxy';
const NO_CREDITS: readonly ExtrasolarCredit[] = [];
/** Render classes of `metadata.json` that this client reads. */
const GALAXY_CLASS = 'galaxy';
const CLUSTER_CLASS = 'star_cluster';

/** A box that can hold a star this bright loads whatever the budget. The
 *  boxes near the camera have magnitudes far below any limit, and a small
 *  budget would leave the brightest stars out. */
const MUST_LOAD_MAG = 1;
/** A node's magnitude past the limit at which its load is dropped. */
const ABORT_MARGIN_MAG = 1;
/** Time constant of the drawn limit's rise to its target. */
const LIMIT_RISE_MS = 300;
/** Time constant of its fall: shorter, as a limit too high draws every star too bright. */
const LIMIT_FALL_MS = 100;
/** Time for a node to fade in or out. */
const NODE_FADE_MS = 400;
/** Least time between two selections when nothing changed. */
const SELECT_EVERY_MS = 100;
/** Most nodes uploaded in one frame, over every tree. */
const ADDS_PER_FRAME = 4;
/** Longest wait for the boot's minor bodies, out of the solar system. */
const BOOT_GATE_MS = 10_000;
/** Inside the solar system the walk stops at this magnitude: the boxes under
 *  it hold 99% of the stars the Sun's sky draws, in half the bytes. */
const PRELOAD_LIMIT_MAG = 6.5;
/** Node fetches at once inside the solar system, where they are not the view. */
const PRELOAD_FETCHES = 2;
/** Shape file fetches of a walk at once. */
const SHAPE_FETCHES = 2;
/** The galaxy walk's least share of the point budget: the stars take the rest. */
const GALAXY_LEAST_POINTS = 0.25;
/** Sgr A* (ICRS, GRAVITY 2022 distance) in the Milky Way tree, pc. */
const GALACTIC_CENTRE = icrsToTree(266.41683, -29.00781, 8277);
/** A magnitude no star reaches, for an exact star with none. */
const NO_MAGNITUDE = 99;
/** Time (ms) one frame may spend on CPU rays through the dust. */
const DUST_RAYS_MS = 2;
/** First of the transparent objects, because the stars are behind everything. */
export const STAR_RENDER_ORDER = -1;
/** Under the star points: a fading photosphere is transparent, and its point
 *  draws over it. */
const PHOTOSPHERE_RENDER_ORDER = STAR_RENDER_ORDER - 1;
/** A black hole's shadow, under the photospheres: a star in front of the hole
 *  draws over it. */
export const HOLE_RENDER_ORDER = PHOTOSPHERE_RENDER_ORDER - 1;
/** Pick ranges: a node's rows, by tree, and the point of each exact star. */
const NODE_PICK_PREFIX = 'star:';
const EXACT_PICK_PREFIX = 'star-exact:';

export interface StarfieldBudget {
	/** Stars drawn at once. */
	points: number;
	/** Bytes of loaded nodes kept, drawn or not. */
	bytes: number;
	/** Node fetches at once. */
	fetches: number;
	/** Load the naked-eye sky inside the solar system, ahead of the switch. */
	preload?: boolean;
}

/** A drawn node, for picking and focusing. Its `Points` draws the rows of its
 *  file in file order, so a vertex index is a row of the node's ID file. */
export interface StarNodeView {
	tree: string;
	name: string;
	rows: number;
	points: Points;
	container: Container;
	info: NodeInfo;
	/** Where the rows' offsets start, in the tree's unit (the tree's `offsets`). */
	origin: Vec3;
}

interface Loaded {
	container: Container;
	info: NodeInfo;
	origin: Vec3;
	geometry: BufferGeometry;
	bytes: number;
}

/** A pick range and the material that draws it, made on the first pick. */
interface PickRange {
	base: number;
	material: ShaderMaterial | null;
	/** The draw material that `material` was made from. */
	draw: ShaderMaterial | null;
}

/** A drawn node's materials under a lens. Its points draw `plain` or `primary`. */
interface NodeLens {
	plain: ShaderMaterial;
	primary: ShaderMaterial;
	/** The secondary images, made when the node first comes near the hole. */
	second: Points | null;
}

/** An object a click picked: an exact star, or a row of a drawn node. */
export type PickedStar = { id: number } | { tree: string; node: string; row: number };

/** A star drawn on its own at its record's place, with its photosphere. A
 *  galaxy or a star cluster draws once a walk has found its row: `walk`. */
interface ExactStar {
	star: StarAnchor;
	points: Points;
	surface: Mesh<BufferGeometry, ShaderMaterial> | null;
	pick: PickRange | null;
	dust: DustShift;
	walk: TreeWalk | null;
	/** Its materials under a lens, kept while it is exact. */
	lens: ExactLens | null;
	/** The sprite of an exact galaxy with a shape, a child of `points`. */
	sprite: GalaxySprites | null;
	/** The node and row of an exact galaxy, once a walk found them. */
	row: { node: StarNode; row: number } | null;
	/** The card of an exact galaxy with an image, a child of `sprite`. */
	card: CardSlot | null;
}

/** What an exact star's point and photosphere draw with, plain and under a lens. */
interface ExactLens {
	point: PointLens;
	surface: {
		plain: ShaderMaterial;
		sphere: BufferGeometry;
		uniforms: SurfaceLensUniforms;
		lensed: ShaderMaterial;
		/** The secondary image, made when the tier first asks for it. */
		second: Mesh<BufferGeometry, ShaderMaterial> | null;
		/** How much wider than the star its image is this frame: 1 with no lens. */
		stretch: number;
	} | null;
}

/** A star point's material, and the one that draws its primary image. */
interface PointLens {
	plain: ShaderMaterial;
	primary: ShaderMaterial;
}

/** A change of dust column from CPU rays, and the origin it is for. */
interface DustShift {
	shift: number;
	epoch: number;
}

/** A node also keeps the stars its shift is the mean of. */
interface NodeDust extends DustShift {
	sample: NodeSample | null;
}

interface StarNode {
	name: string;
	depth: number;
	centre: Vec3;
	half: number;
	/** Largest visibility range in the node, at the tree's limit magnitude. */
	range: number;
	parent: StarNode | null;
	children: StarNode[];
	state: 'idle' | 'loading' | 'loaded';
	abort: AbortController | null;
	data: Loaded | null;
	points: Points | null;
	/** The drawn limit over which an object of the box can draw, from the
	 *  camera at the last selection (`boxDrawMag`). */
	magnitude: number;
	wanted: boolean;
	lastWantedMs: number;
	/** 0 to 1; drawn while above 0. */
	fade: number;
	/** The row of each exact star in this node, -1 where it has none, by star ID. */
	hidden: Map<number, number>;
	/** The row of the Milky Way's point, -1 for none; undefined until looked for. */
	home: number | undefined;
	/** Kept while the node is cached. */
	pick: PickRange | null;
	ids: { column: Float64Array; bytes: number } | null;
	dust: NodeDust;
	/** Set while a lens reaches the drawn node. */
	lens: NodeLens | null;
	/** Distance (tree units) within which the shape file loads, at the tree's
	 *  `shape_pixel`; 0 for none. */
	shapeRange: number;
	shapeState: 'idle' | 'loading' | 'loaded';
	shapeAbort: AbortController | null;
	shapes: ShapeRows | null;
	sprites: GalaxySprites | null;
	/** Share of the light that the shapes take, eased in as they come. The
	 *  node's points and sprites and its exact galaxies read it. */
	shapeShare: { value: number };
	/** The cards of its rows with an image, and the rows and shares the
	 *  sprites leave to them. */
	cards: Map<number, CardSlot>;
	cardRows: { value: Int32Array };
	cardShares: { value: Float32Array };
}

/** Whether the stars can draw. `unknown` until the tree's metadata is in. */
export type StarfieldAvailability = 'unknown' | 'yes' | 'no';

/** What the galaxy walk drew in the last frame. */
export interface GalaxyStats {
	drawnNodes: number;
	drawnPoints: number;
	loading: number;
	limit: number;
	targetLimit: number;
	/** Share of the Milky Way's point that draws. */
	homeShare: number;
}

export interface StarfieldStats {
	drawnNodes: number;
	drawnPoints: number;
	/** Over every tree. */
	cachedNodes: number;
	cachedBytes: number;
	loading: number;
	limit: number;
	targetLimit: number;
	/** The limit the dots draw to (`dotLimit`). */
	dotLimit: number;
	/** The dots' share of the glow's exposure (`glowExposureShare`). */
	glowExposure: number;
	/** The dots' limit at the glow's exposure (`glowLimitMag`). */
	glowLimit: number;
	/** Loading: the camera is past the prefetch distance. */
	active: boolean;
	/** The starfield's share of the sky. */
	share: number;
	/** Null where the export has no galaxy tree. */
	galaxies: GalaxyStats | null;
}

const _view = new Vector3();
const _eye = new Vector3();
const _star = new Vector3();
const _axis = new Vector3();
const _lensing: NodeLensing = { lensed: false, second: false, reach: 0 };

/** The Sun in tree coordinates. */
const SUN_TREE: Vec3 = [0, 0, 0];

/** Bring a point's shift up to the origin in use. */
function shiftPoint(dust: StarDust, state: DustShift, at: Vec3): void {
	if (state.epoch === dust.epoch) return;
	state.shift = dust.pointShift(at);
	state.epoch = dust.epoch;
}

/** The pick material of `range` for the points that draw with `draw`, made
 *  again when `draw` changed. Points that draw `primary`, their lensed
 *  material, are picked where their primary images are. */
function pickMaterial(
	range: PickRange,
	draw: ShaderMaterial,
	primary: ShaderMaterial | undefined
): ShaderMaterial {
	if (range.draw !== draw) {
		range.material?.dispose();
		range.material = null;
		range.draw = draw;
	}
	if (!range.material) {
		range.material = makeStarPickMaterial(draw, range.base);
		if (draw === primary) lensStarShader(range.material, 'primary');
	}
	return range.material;
}

/** A tree's exposure in a frame: the walk's target limit, the glow's share
 *  and limit that the dots move onto (0 and any for no glow), and the limit
 *  of the physical exposure (Infinity for none). */
interface Exposure {
	target: number;
	glowShare: number;
	glowLimit: number;
	cut: number;
}

/** The physical exposure that the stars draw at. */
export interface StarExposure {
	/** Exposure of the frame (m²/cd). */
	value: number;
	tuning: Pick<ExposureTuning, 'starPsf' | 'starGrow'>;
}

/** What a walk asks of the starfield that holds it. */
interface WalkHost {
	readonly pickRegistry: PickRegistry;
	/** Files are from a newer export than the tab's metadata: load no more. */
	stale: boolean;
	markDirty(): void;
	/** Count bytes into, or out of (negative), the shared cache. */
	addBytes(bytes: number): void;
	/** The exact objects, whose rows a node hides. */
	exactStars(): Iterable<ExactStar>;
	/** A walk found the row of an exact galaxy or star cluster. */
	foundRow(exact: ExactStar, walk: TreeWalk, node: StarNode, row: number): void;
	/** The frame's lens; null while it moves no star by a share of a pixel. */
	lensing(): StarLensing | null;
	/** A lensed material for star points: the uniforms of its `plain` one, and the lens's. */
	lensMaterial(plain: ShaderMaterial, image: StarImage): ShaderMaterial;
	/** Dispose a lensed material, unless it holds its program for the next one. */
	dropLensMaterial(material: ShaderMaterial): void;
}

/**
 * The walk of one render tree: its nodes, the ones it draws, and the drawn
 * limit. Rows are in the tree's unit (`scale` parsecs).
 */
class TreeWalk {
	/** Tree coordinates to the floating-origin scene. */
	readonly group: Group;
	readonly scale: number;
	readonly nodes = new Map<string, StarNode>();
	readonly drawn = new Set<StarNode>();
	readonly root: StarNode;
	loading = 0;
	targetLimit = BASE_LIMIT_MAG;
	/** The limit that the wanted set allows. It is below the target when the budget is full. */
	allowedLimit = BASE_LIMIT_MAG;
	/** The drawn limit, eased toward the allowed one from the uniform's first value. */
	drawnLimit: number;
	/** Share of the Milky Way's point, shared by every node of the walk. */
	readonly rowShare = { value: 1 };
	/** Place of the Milky Way's point in the tree; null while unknown, or in a tree without it. */
	homePlace: Vec3 | null = null;
	private readonly retries = new RetryBackoff<string>(() => this.host.markDirty());
	/** ID files on their way, by node: a second click in the node waits for the same one. */
	private readonly idLoads = new Map<string, Promise<Float64Array>>();
	private readonly matrix: number[] = [];
	private readonly galaxyClass: number | null;
	private readonly clusterClass: number | null;
	private shapeLoads = 0;
	/** The galaxies' images and cards; null for a tree without. */
	readonly cards: GalaxyCards | null;
	/** The walk made its group, and removes it on dispose. */
	private readonly ownsGroup: boolean;

	constructor(
		readonly name: string,
		readonly tree: ExtrasolarTree,
		scale: number,
		private readonly host: WalkHost,
		/** The group the walk draws in, or the scene to give it one of its own. */
		parent: Group | Scene,
		readonly uniforms: StarUniforms,
		/** The tree holds the stars: their colours are BP − RP, the dust is in
		 *  front of them, and their clusters fade where their members draw. */
		readonly stars: boolean
	) {
		this.scale = scale;
		this.drawnLimit = uniforms.uLimit.value;
		this.galaxyClass = tree.classes[GALAXY_CLASS] ?? null;
		this.clusterClass = tree.classes[CLUSTER_CLASS] ?? null;
		this.ownsGroup = !(parent instanceof Group);
		if (parent instanceof Group) {
			this.group = parent;
		} else {
			this.group = new Group();
			this.group.name = `starfield-${name}`;
			this.group.matrixAutoUpdate = false;
			this.group.visible = false;
			parent.add(this.group);
		}
		this.root = this.record(ROOT, 0, tree.centre, tree.half_size, Infinity, 0, null);
		// Each galaxy's images are gated on their own tier.
		this.cards = tree.image ? new GalaxyCards(tree.image, host, uniforms) : null;
	}

	/** Render class number of a class name in this tree; null where it has none. */
	classOf(name: string): number | null {
		return this.tree.classes[name] ?? null;
	}

	setMatrix(focus: Vec3): void {
		this.group.matrix.fromArray(treeMatrixElements(focus, this.matrix, this.scale));
		this.group.matrixWorldNeedsUpdate = true;
	}

	/** Every drawn node. */
	views(out: StarNodeView[]): void {
		for (const node of this.drawn) {
			const view = this.view(node);
			if (view) out.push(view);
		}
	}

	view(node: StarNode): StarNodeView | undefined {
		const data = node.data;
		if (!data || !node.points) return undefined;
		return {
			tree: this.name,
			name: node.name,
			rows: data.container.rows,
			points: node.points,
			container: data.container,
			info: data.info,
			origin: data.origin
		};
	}

	pickDraws(out: PickDraw[]): void {
		for (const node of this.drawn) {
			const points = node.points;
			if (!this.group.visible || !points?.visible || !node.data) continue;
			node.pick ??= {
				base: this.host.pickRegistry.allocateRows(this.pickGroup(node), node.data.container.rows),
				material: null,
				draw: null
			};
			const draw = points.material as ShaderMaterial;
			out.push({ points, material: pickMaterial(node.pick, draw, node.lens?.primary) });
		}
	}

	/** The pick group of a node's rows. A Milky Way tree's group has no tree name. */
	private pickGroup(node: StarNode): string {
		const tree = this.name === MILKY_WAY_TREE ? '' : `${this.name}/`;
		return NODE_PICK_PREFIX + tree + node.name;
	}

	/** The node of a pick group of this walk; null for another walk's. */
	pickedNode(groupId: string): string | null {
		const tree = this.name === MILKY_WAY_TREE ? '' : `${this.name}/`;
		const prefix = NODE_PICK_PREFIX + tree;
		if (!groupId.startsWith(prefix)) return null;
		const name = groupId.slice(prefix.length);
		return name.includes('/') ? null : name;
	}

	/** The ID of a row. A node's ID file loads on the first pick in it and
	 *  stays while the node is cached. */
	async rowId(name: string, row: number): Promise<number> {
		const ids = this.nodes.get(name)?.ids?.column ?? (await this.idsOf(name));
		const id = ids[row];
		if (!id) throw new Error(`[starfield] row ${row} of node ${this.name}/${name} has no ID`);
		return id;
	}

	private idsOf(name: string): Promise<Float64Array> {
		let load = this.idLoads.get(name);
		if (!load) {
			load = this.loadIds(name).finally(() => this.idLoads.delete(name));
			this.idLoads.set(name, load);
		}
		return load;
	}

	private async loadIds(name: string): Promise<Float64Array> {
		const tree = this.tree;
		const container = await fetchExtrasolarFile(extrasolarPath(tree.ids, { name }), tree.token, {
			priority: 'high'
		});
		const node = this.nodes.get(name);
		const rows = node?.data?.container.rows;
		if (rows !== undefined && container.rows !== rows) {
			throw new Error(
				`[starfield] ID file of node ${this.name}/${name} has ${container.rows} rows, not ${rows}`
			);
		}
		const column = container.ids('id');
		if (node?.data && !node.ids) {
			node.ids = { column, bytes: container.buffer.byteLength };
			this.host.addBytes(container.buffer.byteLength);
		}
		return column;
	}

	/** Scene position (barycentre origin, scene units) of a row of a loaded
	 *  node. Its float32 offset limits it to about 2^-24 of the offset; a close
	 *  approach takes the record's position. */
	rowPosition(name: string, row: number): Vec3 | null {
		const data = this.nodes.get(name)?.data;
		if (!data || row < 0 || row >= data.container.rows) return null;
		const at = data.geometry.getAttribute('position').array as Float32Array;
		const [ox, oy, oz] = data.origin;
		const p = treeToScene(
			ox + at[3 * row],
			oy + at[3 * row + 1],
			oz + at[3 * row + 2],
			{ x: 0, y: 0, z: 0 },
			this.scale
		);
		return [p.x, p.y, p.z];
	}

	drawnPoints(): number {
		let points = 0;
		for (const node of this.drawn) points += node.data?.container.rows ?? 0;
		return points;
	}

	/** True while nodes the view wants are still on their way. */
	loadingData(): boolean {
		if (this.loading > 0) return true;
		for (const node of this.nodes.values()) {
			if (!node.wanted || this.retries.waiting(node.name)) continue;
			if (!node.data || !node.points) return true;
		}
		return false;
	}

	/** True while a frame would change what draws. */
	busy(): boolean {
		if (this.drawn.size === 0) return false;
		if (Math.abs(this.drawnLimit - this.allowedLimit) > 0.01) return true;
		for (const node of this.drawn) {
			if (node.fade !== (node.wanted ? 1 : 0)) return true;
			if (node.wanted && node.data && !node.points) return true;
			if (node.shapes && node.shapeShare.value < 1) return true;
		}
		return false;
	}

	/** Nothing loads any more: every node fades out. The loaded ones stay in the cache. */
	dropWalk(): void {
		for (const node of this.nodes.values()) {
			node.wanted = false;
			node.abort?.abort();
		}
	}

	/**
	 * Walk the loaded tree from the root, brightest box first, with the camera
	 * at `cam` (tree units). Takes at most `budget` points, and loads while the
	 * walk's and the other walks' fetches (`loadingElsewhere`) stay under
	 * `fetches`. Returns the points the wanted nodes hold.
	 */
	select(
		cam: Vec3,
		exposure: Exposure,
		budget: number,
		reach: number,
		fetches: number,
		loadingElsewhere: number,
		priority: RequestPriority,
		nowMs: number
	): number {
		const root = this.root;
		for (const node of this.nodes.values()) node.wanted = false;
		const pending = this.pendingPlaces();

		const magnitude = (node: StarNode) => {
			if (node === root) return -Infinity;
			// An exact object takes its light from its row, so a box that may
			// hold the row loads whatever the limit and the budget.
			if (pending.some((p) => boxDistance(p, node.centre, node.half) <= node.half * 1e-6)) {
				return -Infinity;
			}
			const near = boxDistance(cam, node.centre, node.half);
			const brightest = boxMagnitude(near, node.range, this.tree.range_limit_mag);
			return boxDrawMag(brightest, exposure.glowShare, exposure.glowLimit);
		};
		const heap = new NodeHeap();
		root.magnitude = magnitude(root);
		heap.push(root);
		let points = 0;
		let allowed = exposure.target;
		const wanted: StarNode[] = [];
		// The brightest box still on its way. None is, once the export is stale.
		let coming = Infinity;
		const loadable = (node: StarNode) => !this.host.stale && !this.retries.waiting(node.name);
		for (let node = heap.pop(); node; node = heap.pop()) {
			if (node.magnitude > reach) break;
			// Rows are known once a node is in; until then a full node is assumed.
			const rows = node.data?.container.rows ?? this.tree.node_rows;
			if (points + rows > budget && node.magnitude > MUST_LOAD_MAG) {
				allowed = node.magnitude;
				break;
			}
			points += rows;
			node.wanted = true;
			node.lastWantedMs = nowMs;
			wanted.push(node);
			if (!node.data && coming === Infinity && loadable(node)) coming = node.magnitude;
			for (const child of node.children) {
				child.magnitude = magnitude(child);
				heap.push(child);
			}
		}
		// The rows under a box are known once it is in, so the budget's cut comes
		// late. Until then the limit rises no higher than the boxes that are in.
		// No budget draws no row: its cut would only dim the exact objects that
		// take this limit, so the limit stays as a dropped walk leaves it.
		if (budget > 0) this.allowedLimit = Math.min(allowed, Math.max(coming, this.allowedLimit));

		for (const node of wanted) {
			// Files of a newer export than the tab's metadata: the walk still shrinks, and loads no more.
			if (this.host.stale || this.loading + loadingElsewhere >= fetches) break;
			if (node.state === 'idle' && !this.retries.waiting(node.name)) this.load(node, priority);
		}
		for (const node of this.nodes.values()) {
			if (node.state !== 'loading' || node.wanted) continue;
			if (node.magnitude > Math.min(allowed, reach) + ABORT_MARGIN_MAG || !node.parent?.wanted) {
				node.abort?.abort();
			}
		}
		for (const node of wanted) if (node.data) this.drawn.add(node);
		return points;
	}

	/** Places (tree units) of the exact galaxies and star clusters whose row
	 *  this tree holds and has not found yet. */
	pendingPlaces(): Vec3[] {
		const out: Vec3[] = [];
		const s = this.scale;
		for (const { star, walk } of this.host.exactStars()) {
			if (walk || star.rowClass === undefined || star.rowTree !== this.name || !star.tree) continue;
			if (this.classOf(star.rowClass) === null) continue;
			out.push([star.tree[0] / s, star.tree[1] / s, star.tree[2] / s]);
		}
		return out;
	}

	/** Ease the drawn limit toward the allowed one, and give the dots theirs. */
	ease(dtMs: number, exposure: Exposure, gain: number): void {
		const easeMs = this.allowedLimit < this.drawnLimit ? LIMIT_FALL_MS : LIMIT_RISE_MS;
		const ease = dtMs > 0 ? 1 - Math.exp(-dtMs / easeMs) : 1;
		this.drawnLimit += (this.allowedLimit - this.drawnLimit) * ease;
		const limit = dotLimit(this.drawnLimit, exposure.glowShare, exposure.glowLimit);
		this.uniforms.uLimit.value = Math.min(limit, exposure.cut);
		this.uniforms.uGain.value = gain;
	}

	private load(node: StarNode, priority: RequestPriority): void {
		const tree = this.tree;
		node.state = 'loading';
		this.loading++;
		const abort = new AbortController();
		node.abort = abort;
		fetchExtrasolarFile(extrasolarPath(tree.node, { name: node.name }), tree.token, {
			signal: abort.signal,
			priority
		})
			.then((container) => {
				// Disposed, or its parent left the cache meanwhile.
				if (this.nodes.get(node.name) !== node) return;
				this.retries.clear(node.name);
				this.adopt(node, container);
			})
			.catch((err: unknown) => {
				node.state = 'idle';
				if (abort.signal.aborted) return;
				if (err instanceof ExtrasolarStaleError) {
					// The files are from a newer export than the tab's metadata. Load no more.
					this.host.stale = true;
					return;
				}
				this.retries.fail(node.name);
				console.warn(`[starfield] node ${this.name}/${node.name} did not load:`, err);
			})
			.finally(() => {
				this.loading--;
				node.abort = null;
				this.host.markDirty();
			});
	}

	private adopt(node: StarNode, container: Container): void {
		const info = nodeInfo(container);
		const origin = nodeOrigin(info.centre, info.half, this.tree.offsets);
		const rows = container.rows;
		const x = container.float32('x');
		const y = container.float32('y');
		const z = container.float32('z');
		const position = new Float32Array(3 * rows);
		for (let i = 0; i < rows; i++) {
			position[3 * i] = x[i];
			position[3 * i + 1] = y[i];
			position[3 * i + 2] = z[i];
		}
		const colours = container.float32('colour');
		const mag = container.float32('mag');
		const kind = container.has('class') ? container.uint8('class') : null;
		const size = container.has('size') ? container.float32('size') : null;
		const colour = this.stars
			? starColours(colours, new Uint8Array(3 * rows))
			: galaxyColours(colours, new Uint8Array(3 * rows));
		const restColour = this.stars
			? null
			: colours.map((c) => (Number.isNaN(c) ? NO_REST_COLOUR : c));
		const bound = this.stars
			? dustBounds(colours, mag, new Uint8Array(rows))
			: new Uint8Array(rows);
		const fadeSize = new Float32Array(rows);
		if (kind && size) {
			for (let i = 0; i < rows; i++) {
				if (kind[i] === this.clusterClass && size[i] > 0) fadeSize[i] = size[i] * this.scale;
			}
		}
		const geometry = new BufferGeometry();
		geometry.setAttribute('position', new BufferAttribute(position, 3));
		geometry.setAttribute('mag', new BufferAttribute(mag, 1));
		geometry.setAttribute('starColour', new BufferAttribute(colour, 3, true));
		geometry.setAttribute('dustBound', new BufferAttribute(bound, 1, true));
		geometry.setAttribute('fadeSize', new BufferAttribute(fadeSize, 1));
		if (restColour) geometry.setAttribute('restColour', new BufferAttribute(restColour, 1));
		let shapeBytes = 0;
		if (this.tree.shape) {
			// Zero until the shape file is in: no row has a shape.
			const radius = new Float32Array(rows);
			const tilt = new Int16Array(4 * rows);
			geometry.setAttribute('shapeRadius', new BufferAttribute(radius, 1));
			geometry.setAttribute('shapeTilt', new BufferAttribute(tilt, 4, true));
			shapeBytes = radius.byteLength + tilt.byteLength;
		}
		const bytes =
			container.buffer.byteLength +
			position.byteLength +
			colour.byteLength +
			bound.byteLength +
			fadeSize.byteLength +
			(restColour?.byteLength ?? 0) +
			shapeBytes;
		node.data = { container, info, origin, geometry, bytes };
		node.state = 'loaded';
		node.centre = info.centre;
		node.half = info.half;
		node.range = info.maxRange;
		node.shapeRange = info.shapeRange;
		this.host.addBytes(bytes);
		node.children = [];
		for (let k = 0; k < 8; k++) {
			if (!((info.childMask >> k) & 1)) continue;
			node.children.push(
				this.record(
					node.name + k,
					node.depth + 1,
					childCentre(info.centre, info.half, k),
					info.half / 2,
					info.childRange[k],
					info.childShapeRange[k],
					node
				)
			);
		}
	}

	/** Nodes that may go from the cache: loaded, not wanted, not drawn, and
	 *  with no child loaded or on its way. */
	evictable(out: { walk: TreeWalk; node: StarNode }[]): void {
		for (const node of this.nodes.values()) {
			if (!node.data || node.wanted || node.points) continue;
			if (node.children.some((child) => child.state !== 'idle' || child.data)) continue;
			out.push({ walk: this, node });
		}
	}

	release(node: StarNode): void {
		const data = node.data;
		if (!data) return;
		data.geometry.dispose();
		this.host.addBytes(-data.bytes);
		node.data = null;
		node.state = 'idle';
		this.dropShapes(node);
		node.hidden.clear();
		node.home = undefined;
		this.dropPick(node);
		node.pick = null;
		if (node.ids) this.host.addBytes(-node.ids.bytes);
		node.ids = null;
		for (const child of node.children) this.forget(child);
		node.children = [];
	}

	/** Drop the records of a subtree that holds no data. */
	private forget(node: StarNode): void {
		for (const child of node.children) this.forget(child);
		this.nodes.delete(node.name);
	}

	private dropPick(node: StarNode): void {
		if (!node.pick) return;
		node.pick.material?.dispose();
		this.host.pickRegistry.release(this.pickGroup(node));
	}

	/** Step the fades, add the nodes that came in (at most `adds`), cull the
	 *  drawn ones to the view and take out the ones that faded away. Returns
	 *  the nodes added. */
	applyFades(dtMs: number, view: ViewCone, focus: Vec3, adds: number): number {
		// A hidden node has no fade to show, and one would hold the loop awake.
		const step = this.group.visible ? dtMs / NODE_FADE_MS : 1;
		let added = 0;
		for (const node of [...this.drawn]) {
			const target = node.wanted ? 1 : 0;
			if (!node.points) {
				if (!node.wanted || !node.data || added >= adds) {
					if (!node.wanted) this.drawn.delete(node);
					continue;
				}
				added++;
				this.draw(node);
			}
			if (target > node.fade) node.fade = Math.min(node.fade + step, 1);
			else if (target < node.fade) node.fade = Math.max(node.fade - step, 0);
			if (node.fade === 0 && !node.wanted) {
				this.undraw(node);
				this.drawn.delete(node);
				continue;
			}
			const points = node.points!;
			(points.material as ShaderMaterial).uniforms.uFade.value = node.fade;
			points.visible = this.placeUnderLens(node, view, focus);
			if (node.shapes) {
				node.shapeShare.value = Math.min(node.shapeShare.value + step, 1);
				node.sprites ??= this.drawSprites(node, points);
				const sprites = node.sprites;
				if (sprites) {
					const at = view.centre(node.centre, focus, this.scale);
					const reach =
						(node.half * Math.sqrt(3) + sprites.reachPc / this.scale) * PC_SCENE * this.scale;
					sprites.mesh.visible = view.sees(at, reach);
				}
			}
		}
		return added;
	}

	/** Give a drawn node the programs that its place about the lens asks for.
	 *  Returns whether the node can show in the view. */
	private placeUnderLens(node: StarNode, view: ViewCone, focus: Vec3): boolean {
		const at = view.centre(node.centre, focus, this.scale);
		const radius = node.half * Math.sqrt(3) * PC_SCENE * this.scale;
		const lensing = this.host.lensing();
		if (!lensing) {
			if (node.lens) this.dropLens(node);
			return view.sees(at, radius);
		}
		const how = lensing.node(at, radius, _lensing);
		// A node that leaves the lens keeps its materials while the lens is on.
		if (!node.lens && !how.lensed && !how.second) return view.sees(at, radius);
		const points = node.points!;
		const lens = (node.lens ??= {
			plain: points.material as ShaderMaterial,
			primary: this.host.lensMaterial(points.material as ShaderMaterial, 'primary'),
			second: null
		});
		points.material = how.lensed ? lens.primary : lens.plain;
		if (how.second && !lens.second) {
			lens.second = new Points(points.geometry, this.host.lensMaterial(lens.plain, 'secondary'));
			lens.second.matrix.copy(points.matrix);
			lens.second.matrixAutoUpdate = false;
			lens.second.frustumCulled = false;
			lens.second.renderOrder = STAR_RENDER_ORDER;
			this.group.add(lens.second);
		}
		if (lens.second) lens.second.visible = how.second;
		return how.reach === Infinity || view.sees(at, radius + how.reach);
	}

	private dropLens(node: StarNode): void {
		const lens = node.lens!;
		node.points!.material = lens.plain;
		this.host.dropLensMaterial(lens.primary);
		if (lens.second) {
			lens.second.removeFromParent();
			this.host.dropLensMaterial(lens.second.material as ShaderMaterial);
		}
		node.lens = null;
	}

	/** The sprites of a drawn node's galaxies, null for a node with none.
	 *  They share the points' uniforms. */
	private drawSprites(node: StarNode, points: Points): GalaxySprites | null {
		const data = node.data!;
		const u = (points.material as ShaderMaterial).uniforms;
		const sprites = makeGalaxySprites(data.geometry, node.shapes!, data.origin, this.uniforms, {
			uFade: u.uFade,
			uShapeShare: u.uShapeShare,
			uFloor: u.uFloor,
			uHidden: u.uHidden,
			uShareRow: u.uShareRow,
			uCardRows: node.cardRows,
			uCardShares: node.cardShares
		});
		if (!sprites) return null;
		sprites.mesh.renderOrder = STAR_RENDER_ORDER;
		this.group.add(sprites.mesh);
		return sprites;
	}

	/** Each frame, with the camera at `cam` (tree units) and pixels of
	 *  `pixelRad` (CSS px, radians): draw only the sprites that can span
	 *  SPRITE_FROM_PX, and the cards of the rows big enough in `view`. */
	countSprites(cam: Vec3, view: ViewCone, focus: Vec3, pixelRad: number, nowMs: number): void {
		for (const node of this.drawn) {
			if (!node.sprites) continue;
			const distance = boxDistance(cam, node.centre, node.half) * this.scale;
			showSprites(node.sprites, distance, pixelRad);
			if (this.cards && node.shapes!.imaged.length) {
				this.drawCards(node, cam, view, focus, pixelRad, nowMs);
			}
		}
		this.cards?.sweep(nowMs);
	}

	private drawCards(
		node: StarNode,
		cam: Vec3,
		view: ViewCone,
		focus: Vec3,
		pixelRad: number,
		nowMs: number
	): void {
		const cards = this.cards!;
		const rows = node.cardRows.value;
		const shares = node.cardShares.value;
		rows.fill(-1);
		shares.fill(0);
		const u = (node.points!.material as ShaderMaterial).uniforms;
		const own = { uFade: u.uFade, uShapeShare: u.uShapeShare, uFloor: u.uFloor };
		const hidden = new Set(node.hidden.values());
		const drawn: { row: number; slot: CardSlot; share: number; size: number }[] = [];
		for (const row of node.shapes!.imaged) {
			let slot = node.cards.get(row);
			if (hidden.has(row)) {
				// Its exact galaxy draws the card.
				if (slot) cards.drop(slot);
				continue;
			}
			const card = this.cardRow(node, row);
			const at: Vec3 = [0, 1, 2].map((k) => card.origin[k] + card.centre[k]) as Vec3;
			const reach = CARD_REACH * card.radiusPc * PC_SCENE;
			if (!view.sees(view.centre(at, focus, this.scale), reach)) {
				// Off the view: no fetch, and its image goes after a while.
				if (slot) cards.drop(slot);
				continue;
			}
			if (!slot) node.cards.set(row, (slot = cardSlot()));
			const share = cards.update(
				slot,
				card,
				() => this.rowId(node.name, row),
				node.sprites!.mesh,
				own,
				cam,
				this.scale,
				pixelRad,
				nowMs
			);
			if (share <= 0) continue;
			const apart = Math.hypot(at[0] - cam[0], at[1] - cam[1], at[2] - cam[2]);
			drawn.push({ row, slot, share, size: card.radiusPc / apart });
		}
		// The CARD_ROWS largest on screen take their light from the sprite.
		drawn.sort((a, b) => b.size - a.size);
		drawn.forEach(({ row, slot, share }, k) => {
			if (k < CARD_ROWS) {
				rows[k] = row;
				shares[k] = share;
			} else cards.hide(slot);
		});
	}

	/** Each frame: the card of an exact galaxy with an image, from its row. */
	drawExactCard(
		exact: ExactStar,
		cam: Vec3,
		pixelRad: number,
		nowMs: number,
		gain: { value: number }
	): void {
		const at = exact.row;
		const sprite = exact.sprite;
		if (
			!this.cards ||
			!at ||
			!sprite ||
			!at.node.data ||
			!at.node.shapes?.imaged.includes(at.row)
		) {
			// No card now: none may stay drawn, nor its share stay off the sprite.
			if (exact.card) this.cards?.drop(exact.card);
			exact.card = null;
			if (sprite) (sprite.mesh.material.uniforms.uCardShares.value as Float32Array)[0] = 0;
			return;
		}
		exact.card ??= cardSlot();
		const u = (exact.points.material as ShaderMaterial).uniforms;
		const share = this.cards.update(
			exact.card,
			this.cardRow(at.node, at.row),
			() => this.rowId(at.node.name, at.row),
			sprite.mesh,
			{ uFade: u.uFade, uShapeShare: u.uShapeShare, uFloor: u.uFloor, uGain: gain },
			cam,
			this.scale,
			pixelRad,
			nowMs
		);
		const s = sprite.mesh.material.uniforms;
		(s.uCardRows.value as Int32Array)[0] = at.row;
		(s.uCardShares.value as Float32Array)[0] = share;
	}

	/** A row of a loaded node with a shape, as its card takes it. */
	private cardRow(node: StarNode, row: number): CardRow {
		const data = node.data!;
		const shapes = node.shapes!;
		const g = data.geometry;
		const at = (g.getAttribute('position') as BufferAttribute).array as Float32Array;
		const tilt = shapes.tilt.subarray(4 * row, 4 * row + 4);
		return {
			origin: data.origin,
			centre: [at[3 * row], at[3 * row + 1], at[3 * row + 2]],
			mag: (g.getAttribute('mag') as BufferAttribute).array[row],
			restColour: (g.getAttribute('restColour') as BufferAttribute).array[row],
			tilt: [tilt[0] / 32767, tilt[1] / 32767, tilt[2] / 32767, tilt[3] / 32767],
			elliptical: shapes.type[row] === TYPE_ELLIPTICAL,
			radiusPc: shapes.radiusPc[row]
		};
	}

	/** Load the shape files of the drawn nodes that hold a galaxy whose
	 *  half-light diameter can span SPRITE_FROM_PX from `cam` (tree units),
	 *  with pixels of `pixelRad`. */
	loadShapes(cam: Vec3, pixelRad: number): void {
		const { shape, shape_pixel: pixel } = this.tree;
		if (!shape || !pixel) return;
		const scale = pixel / pixelRad;
		for (const node of this.drawn) {
			if (this.shapeLoads >= SHAPE_FETCHES || this.host.stale) return;
			if (!node.wanted || !node.data || node.shapeState !== 'idle' || node.shapeRange <= 0)
				continue;
			if (this.retries.waiting(shapeKey(node))) continue;
			if (boxDistance(cam, node.centre, node.half) > node.shapeRange * scale) continue;
			this.loadShape(node, shape);
		}
	}

	private loadShape(node: StarNode, pattern: string): void {
		node.shapeState = 'loading';
		this.shapeLoads++;
		const abort = new AbortController();
		node.shapeAbort = abort;
		fetchExtrasolarFile(extrasolarPath(pattern, { name: node.name }), this.tree.token, {
			signal: abort.signal,
			priority: 'low'
		})
			.then((container) => {
				const data = node.data;
				if (this.nodes.get(node.name) !== node || !data) {
					node.shapeState = 'idle';
					return;
				}
				if (container.rows !== data.container.rows) {
					throw new Error(`${container.rows} shape rows, not ${data.container.rows}`);
				}
				this.retries.clear(shapeKey(node));
				const shapes = shapeRows(container);
				const geometry = data.geometry;
				for (const [name, values] of [
					['shapeRadius', shapes.radiusPc],
					['shapeTilt', shapes.tilt]
				] as const) {
					const attribute = geometry.getAttribute(name) as BufferAttribute;
					attribute.array.set(values);
					attribute.needsUpdate = true;
				}
				node.shapes = shapes;
				node.shapeState = 'loaded';
				this.host.addBytes(shapes.bytes);
				// The exact galaxies of the node take their rows' shapes again.
				node.hidden.clear();
				if (node.points) this.applyHidden(node);
			})
			.catch((err: unknown) => {
				node.shapeState = 'idle';
				if (abort.signal.aborted) return;
				if (err instanceof ExtrasolarStaleError) {
					this.host.stale = true;
					return;
				}
				this.retries.fail(shapeKey(node));
				console.warn(`[starfield] shapes of node ${this.name}/${node.name} did not load:`, err);
			})
			.finally(() => {
				this.shapeLoads--;
				node.shapeAbort = null;
				this.host.markDirty();
			});
	}

	/** Forget a node's shapes: its rows draw as points again. */
	private dropShapes(node: StarNode): void {
		node.shapeAbort?.abort();
		this.undrawSprites(node);
		if (node.shapes) this.host.addBytes(-node.shapes.bytes);
		node.shapes = null;
		node.shapeState = 'idle';
		node.shapeShare.value = 0;
	}

	private undrawSprites(node: StarNode): void {
		for (const slot of node.cards.values()) this.cards?.drop(slot);
		node.cards.clear();
		const mesh = node.sprites?.mesh;
		if (!mesh) return;
		mesh.removeFromParent();
		mesh.material.dispose();
		mesh.geometry.dispose();
		node.sprites = null;
	}

	private draw(node: StarNode): void {
		const data = node.data!;
		const material = makeStarMaterial(this.uniforms, NO_FLOOR, this.tree.shape !== undefined);
		material.uniforms.uRowShare = this.rowShare;
		material.uniforms.uShapeShare = node.shapeShare;
		(material.uniforms.uStarBase.value as Vector3).set(...data.origin);
		const points = new Points(data.geometry, material);
		points.position.set(...data.origin);
		points.updateMatrix();
		points.matrixAutoUpdate = false;
		// Culled here against the view cone: three's frustum has a far plane,
		// and a star past it draws on it.
		points.frustumCulled = false;
		points.renderOrder = STAR_RENDER_ORDER;
		points.userData.starNode = node.name;
		points.userData.starTree = this.name;
		node.points = points;
		node.fade = 0;
		this.applyHidden(node);
		this.group.add(points);
	}

	/**
	 * Hide the rows of the exact objects in a drawn node, where the node holds
	 * them: a star by its place and magnitude, a galaxy or a star cluster by
	 * its place and class. Mark the Milky Way's row, whose light takes a share.
	 */
	applyHidden(node: StarNode): void {
		const uniforms = (node.points!.material as ShaderMaterial).uniforms;
		const rows = uniforms.uHidden.value as Int32Array;
		rows.fill(-1);
		const data = node.data;
		if (!data) return;
		let k = 0;
		for (const exact of this.host.exactStars()) {
			const { star } = exact;
			let row = node.hidden.get(star.id);
			if (row === undefined) {
				row = this.findRow(data, star);
				node.hidden.set(star.id, row);
				if (row >= 0 && star.rowClass !== undefined) this.host.foundRow(exact, this, node, row);
			}
			if (row >= 0 && k < rows.length) rows[k++] = row;
		}
		if (node.home === undefined && this.homePlace && this.galaxyClass !== null) {
			node.home = findClassRow(data, this.homePlace, this.galaxyClass);
		}
		uniforms.uShareRow.value = node.home ?? -1;
	}

	/** The row of an exact object in a node; -1 where the node does not hold it. */
	private findRow(data: Loaded, star: StarAnchor): number {
		if (star.rowClass === undefined) return this.stars ? findStarRow(data, star) : -1;
		if (star.rowTree !== this.name) return -1;
		const cls = this.classOf(star.rowClass);
		if (cls === null || !star.tree) return -1;
		const s = this.scale;
		return findClassRow(data, [star.tree[0] / s, star.tree[1] / s, star.tree[2] / s], cls);
	}

	/** The rows of the exact objects changed: look for them again in every drawn node. */
	rehide(): void {
		for (const node of this.drawn) if (node.points) this.applyHidden(node);
	}

	forgetExact(id: number): void {
		for (const node of this.nodes.values()) node.hidden.delete(id);
	}

	/**
	 * How far (0 to 1) the node that holds the Milky Way's row has faded in;
	 * 0 while the walk does not run. It is 1 where no wanted node can hold the
	 * row: then the row is too faint to draw, or its place is unknown.
	 */
	homeArrival(): number {
		if (!this.homePlace || this.galaxyClass === null) return 1;
		// The walk always wants the root while it runs.
		if (!this.root.wanted) return 0;
		const node = this.homeStop();
		if (!node || !node.wanted) return 1;
		if (!node.data) return 0;
		return node.points ? node.fade : 0;
	}

	/** The node on the Milky Way's path down the tree where the search stops:
	 *  the one that holds its row, or the first not wanted or not in. Null
	 *  past the last node, or with no place. */
	private homeStop(): StarNode | null {
		const place = this.homePlace;
		const cls = this.galaxyClass;
		if (!place || cls === null) return null;
		let node: StarNode | undefined = this.root;
		while (node) {
			if (!node.wanted || !node.data) return node;
			node.home ??= findClassRow(node.data, place, cls);
			if (node.home >= 0) return node;
			const [cx, cy, cz] = node.centre;
			// A place on a split plane is in the upper child, as the export files it.
			const k = (place[0] >= cx ? 1 : 0) | (place[1] >= cy ? 2 : 0) | (place[2] >= cz ? 4 : 0);
			node = this.nodes.get(node.name + k);
		}
		return null;
	}

	/** The Milky Way's row as its point draws it: magnitude, rest g − r
	 *  (NO_REST_COLOUR for none) and colour. Null until a node holds it. */
	homeRow(): { mag: number; rest: number; colour: [number, number, number] } | null {
		const node = this.homeStop();
		const row = node?.home;
		if (!node?.data || row === undefined || row < 0) return null;
		const { attributes } = node.data.geometry;
		const colour = attributes.starColour.array as Uint8Array;
		return {
			mag: attributes.mag.array[row],
			rest: attributes.restColour?.array[row] ?? NO_REST_COLOUR,
			colour: [colour[3 * row] / 255, colour[3 * row + 1] / 255, colour[3 * row + 2] / 255]
		};
	}

	/** The Milky Way's place arrived: look for its row in every node. */
	setHome(place: Vec3): void {
		this.homePlace = place;
		for (const node of this.nodes.values()) node.home = undefined;
		this.rehide();
	}

	private undraw(node: StarNode): void {
		const points = node.points;
		if (!points) return;
		if (node.lens) this.dropLens(node);
		points.removeFromParent();
		(points.material as ShaderMaterial).dispose();
		// It holds the uniforms of the material that went; a redraw makes both again.
		if (node.pick) {
			node.pick.material?.dispose();
			node.pick.material = null;
		}
		// Frees the GPU buffers; the arrays stay in the cache for a redraw.
		node.data?.geometry.dispose();
		node.points = null;
		node.fade = 0;
		this.undrawSprites(node);
	}

	dispose(): void {
		for (const node of this.nodes.values()) {
			node.abort?.abort();
			node.shapeAbort?.abort();
			this.undraw(node);
			this.dropPick(node);
			node.data?.geometry.dispose();
		}
		this.nodes.clear();
		this.cards?.dispose();
		if (this.ownsGroup) this.group.removeFromParent();
	}

	private record(
		name: string,
		depth: number,
		centre: Vec3,
		half: number,
		range: number,
		shapeRange: number,
		parent: StarNode | null
	): StarNode {
		const node: StarNode = {
			name,
			depth,
			centre,
			half,
			range,
			parent,
			children: [],
			state: 'idle',
			abort: null,
			data: null,
			points: null,
			magnitude: Infinity,
			wanted: false,
			lastWantedMs: -Infinity,
			fade: 0,
			hidden: new Map(),
			home: undefined,
			pick: null,
			lens: null,
			ids: null,
			dust: { sample: null, shift: 0, epoch: -1 },
			shapeRange,
			shapeState: 'idle',
			shapeAbort: null,
			shapes: null,
			sprites: null,
			shapeShare: { value: 0 },
			cards: new Map(),
			cardRows: { value: new Int32Array(CARD_ROWS).fill(-1) },
			cardShares: { value: new Float32Array(CARD_ROWS) }
		};
		this.nodes.set(name, node);
		return node;
	}
}

export class StarfieldSystem {
	/** The Milky Way tree's coordinates (pc) to the floating-origin scene. */
	readonly group = new Group();
	/** The same, for the exact stars: they draw before the nodes are in. */
	readonly exactGroup = new Group();
	/** The Milky Way tree's uniforms, which the exact stars and the Sun's point read. */
	private readonly uniforms = starUniforms();
	private readonly matrix: number[] = [];
	private readonly scene: Scene;
	/** One walk per tree, in walk order, once the metadata is in. */
	private readonly walks: TreeWalk[] = [];
	private mw: TreeWalk | null = null;
	private gx: TreeWalk | null = null;
	private readonly exactGain = { value: 0 };
	/** The uniforms of a point that draws as an exact star does. */
	readonly pointUniforms: StarUniforms = { ...this.uniforms, uGain: this.exactGain };
	private credits: ExtrasolarCredit[] = [];
	private galaxyCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private imageCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private imageBase: readonly ExtrasolarCredit[] = NO_CREDITS;
	private mergedGalaxyCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private dustCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private mergedCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private readonly retries = new RetryBackoff<string>(() => this.markDirty());
	private cachedBytes = 0;
	/** `no` when the map has no extrasolar base, opened without the layer,
	 *  or the metadata has no tree that this host may draw. */
	private drawable: StarfieldAvailability;
	private metadataLoading = false;
	private bootGate: Promise<void> | null = null;
	private endBootWait: (() => void) | null = null;
	private bootTimer: ReturnType<typeof setTimeout> | null = null;
	private disposed = false;
	private dirty = true;
	private lastSelectMs = -Infinity;
	private lastFrameMs = 0;
	/** A CSS pixel at the middle of the view, radians (`centrePixelRad`). */
	private pixelRad = 0;
	/** The ID of the Milky Way, whose point draws only far from its centre. */
	private homeId: number | null = null;
	/** The Milky Way's ID while its record is still to look up. */
	private homeLookup: number | null = null;
	/** The galaxy walk waits for the first lookup of the Milky Way's record, so
	 *  that its point does not show from inside the Milky Way meanwhile. */
	private homeTried = true;
	/** Share (0 to 1) of the Milky Way's light that its point draws. The glow
	 *  draws the rest. */
	private homeLight = 0;
	/** Share (0 to 1) of the Milky Way's light out of its tree's dots. */
	private starsLight = 0;
	/** Distance (pc) of the camera from the Galactic centre, this frame. */
	private fromCentrePc = 0;
	/** The Milky Way's point while the glow takes its light from outside. */
	private homePoint: MilkyWayPoint | null = null;
	/** Share (0 to 1) of the Magellanic Clouds' light that the glow draws. */
	private cloudsShare = 1;
	/** The dots' share of the glow's exposure, and their limit at it, this frame. */
	private glowExposure = 0;
	private glowLimit = BASE_LIMIT_MAG;
	/** The camera is far enough from the barycentre for the whole walk to load. */
	private active = false;
	/** The walk ran in the last frame. */
	private walking = false;
	/** The camera is far enough out for the dust and the glow to load. */
	private milkyWay = false;
	/** The camera is out of the solar system. */
	private outside = false;
	/** The skybox leaves with this fade, whether the stars are in or not. */
	private readonly outsideFade = new SwitchFade();
	/** The starfield's share of the sky. */
	private readonly sky = new SwitchFade();
	/** The exact stars' share. They need the tree's place, not its nodes. */
	private readonly exactFade = new SwitchFade();
	/** Stars drawn on their own at their record's place, by ID. */
	private readonly exact = new Map<number, ExactStar>();
	/** CPU rays left to run, after a frame's time ran out. */
	private dustRaysLeft = false;
	/** CPU rays ran in the last frame, so that leaving node mode can clear them. */
	private dustRaysRan = false;
	/** Where the next frame's rays start, so a frame that runs out of time
	 *  does not send the next one back to the same nodes. */
	private dustCursor = 0;
	private readonly dustQueue: StarNode[] = [];
	/** The Sun's point, seen from the origin in use. */
	private readonly sunDust: DustShift = { shift: 0, epoch: -1 };
	private lens: StarLens | null = null;
	private readonly lensing = new StarLensing();
	/** The lens moves a star of this frame by a share of a pixel or more. */
	private lensed = false;
	/** The first material drawn with each lensed program, by image and by
	 *  GALAXY_SHAPES. It keeps the program while no node uses it, so the
	 *  program does not compile again. */
	private readonly lensKept = new Map<string, ShaderMaterial>();
	/** The local star's point under the lens. */
	private localLens: (PointLens & { points: Points }) | null = null;
	private readonly host: WalkHost;

	constructor(
		private readonly ctx: ContextManager,
		scene: Scene,
		private budget: StarfieldBudget,
		/** Called when something arrives that the next frame should draw. */
		private readonly onChange: () => void,
		private readonly pickRegistry: PickRegistry,
		/** Dust in front of the stars. Null draws them as the catalogue has them. */
		readonly dust: StarDust | null = null,
		/** The light of the stars not drawn. Null draws none. The renderer
		 *  swaps it when the debug switch picks the other renderer. */
		public glow: MilkyWayGlow | null = null
	) {
		this.scene = scene;
		this.group.name = 'starfield';
		this.exactGroup.name = 'starfield-exact';
		for (const group of [this.group, this.exactGroup]) {
			group.matrixAutoUpdate = false;
			group.visible = false;
			scene.add(group);
		}
		const open = tilesBase() !== '' && !ctx.layers.skipped.has('starfield');
		this.drawable = open ? 'unknown' : 'no';
		this.host = {
			pickRegistry,
			stale: false,
			markDirty: () => this.markDirty(),
			addBytes: (bytes) => {
				this.cachedBytes += bytes;
			},
			exactStars: () => this.exact.values(),
			foundRow: (exact, walk, node, row) => this.adoptRow(exact, walk, node, row),
			lensing: () => (this.lensed ? this.lensing : null),
			lensMaterial: (plain, image) => this.lensMaterial(plain, image),
			dropLensMaterial: (material) => this.dropLensMaterial(material)
		};
	}

	/**
	 * The black hole that lenses the stars, or null for none. Each frame, the
	 * nodes of every tree that it moves by a share of a pixel draw with the
	 * lensed programs: every row at its primary image, with the image's flux
	 * and the static observer's blueshift, and near the hole the secondary
	 * images too. An exact star's point and the local star's draw their
	 * primary image. A photosphere draws both (`lens-surface.ts`).
	 */
	setLens(lens: StarLens | null): void {
		this.lens = lens;
		this.onChange();
	}

	/** Whether the star `id` draws as an exact star. */
	drawsExact(id: number): boolean {
		return this.exact.has(id);
	}

	setBudget(budget: StarfieldBudget): void {
		this.budget = budget;
		this.markDirty();
	}

	/**
	 * The stars to draw on their own: `stars`, the focused one, the trip ends
	 * and the hosts of the planets drawn, and `companions`, the other stars of
	 * the focused system, less the black holes among them. Each draws at its
	 * record's place or on its drawn orbit, which is exact where a node's
	 * float32 row is not, whatever the drawn limit or the budget. Its row in
	 * the tree draws nothing meanwhile, so it is never drawn twice. A held star
	 * on a drawn orbit has no row, and a held host takes its point's. A
	 * companion takes no floor: it shows the light its row would. A galaxy or a
	 * star cluster draws once a node that holds its row is in, with that row's
	 * magnitude and colour. The walk loads each box that may hold that row
	 * until it finds it.
	 */
	setExactStars(stars: readonly StarAnchor[], companions: readonly StarAnchor[] = []): void {
		const next = new Map<number, StarAnchor>();
		for (const star of [...stars, ...companions]) {
			if (!hasStarPoint(star)) continue;
			if ((star.tree || star.drawnAt) && !next.has(star.id)) next.set(star.id, star);
		}
		let changed = false;
		for (const [id, exact] of this.exact) {
			if (next.has(id)) continue;
			this.dropExact(exact);
			this.exact.delete(id);
			changed = true;
		}
		for (const [id, star] of next) {
			if (this.exact.has(id)) continue;
			this.exact.set(id, this.makeExact(star));
			changed = true;
		}
		const floored = new Set(stars.map((star) => star.id));
		for (const [id, { points }] of this.exact) {
			// The plain and the lensed material share it.
			const { uFloor } = (points.material as ShaderMaterial).uniforms;
			uFloor.value = floored.has(id) ? FOCUS_FLOOR_MAG : NO_FLOOR;
		}
		if (!changed) return;
		for (const walk of this.walks) walk.rehide();
		this.onChange();
	}

	private makeExact(star: StarAnchor): ExactStar {
		const points = this.exactPoint(star, this.uniforms);
		// A galaxy or a cluster waits for its row, which gives its light.
		points.visible = star.rowClass === undefined;
		let surface: ExactStar['surface'] = null;
		if (star.radiusKm !== null && Number.isFinite(star.radiusKm) && star.radiusKm > 0) {
			const colour = new Color(...photosphereColour(star.teff, star.colour));
			// A star with no magnitude gets the disc of its Teff.
			const luminance =
				star.absMag !== null
					? starDiscLuminance(star.absMag, star.radiusKm)
					: SUN_LUMINANCE * ((star.teff ?? SUN_TEFF) / SUN_TEFF) ** 4;
			surface = new Mesh(
				new SphereGeometry(kmToScene(star.radiusKm) / PC_SCENE, 96, 64),
				makeStarSurfaceMaterial(colour, luminance)
			);
			surface.name = 'star-photosphere';
			surface.position.copy(points.position);
			surface.updateMatrix();
			surface.matrixAutoUpdate = false;
			surface.visible = false;
			surface.renderOrder = PHOTOSPHERE_RENDER_ORDER;
			this.exactGroup.add(surface);
		}
		return {
			star,
			points,
			surface,
			pick: null,
			dust: { shift: 0, epoch: -1 },
			walk: null,
			lens: null,
			sprite: null,
			row: null,
			card: null
		};
	}

	/** A walk found the row of an exact galaxy or star cluster: its point
	 *  takes the row's magnitude, colour and fade, and the walk's limit. */
	private adoptRow(exact: ExactStar, walk: TreeWalk, node: StarNode, row: number): void {
		const geometry = node.data!.geometry;
		const point = exact.points;
		for (const name of [
			'mag',
			'starColour',
			'dustBound',
			'fadeSize',
			'restColour',
			'shapeRadius',
			'shapeTilt'
		]) {
			const from = geometry.getAttribute(name) as BufferAttribute | undefined;
			if (!from) continue;
			const to = point.geometry.getAttribute(name) as BufferAttribute;
			const size = from.itemSize;
			to.array.set(from.array.subarray(row * size, (row + 1) * size));
			to.needsUpdate = true;
		}
		if (exact.walk !== walk) {
			const old = exact.lens?.point.plain ?? (point.material as ShaderMaterial);
			const material = this.exactMaterial(walk.uniforms, walk.tree.shape !== undefined);
			material.uniforms.uFloor.value = old.uniforms.uFloor.value;
			(material.uniforms.uStarBase.value as Vector3).copy(old.uniforms.uStarBase.value);
			point.material = material;
			old.dispose();
			if (exact.lens) {
				this.dropLensMaterial(exact.lens.point.primary);
				exact.lens.point = this.pointLens(material);
			}
			exact.pick?.material?.dispose();
			if (exact.pick) exact.pick.material = null;
			exact.dust.shift = 0;
			exact.dust.epoch = -1;
			exact.walk = walk;
		}
		// The lensed material holds a copy of the plain one's uniforms.
		const plain = exact.lens?.point.plain ?? (point.material as ShaderMaterial);
		plain.uniforms.uShapeShare = node.shapeShare;
		if (exact.lens) exact.lens.point.primary.uniforms.uShapeShare = node.shapeShare;
		exact.row = { node, row };
		this.drawExactSprite(exact, walk, node, row);
		point.visible = true;
	}

	/** The sprite of an exact galaxy, drawn from its point with the point's
	 *  uniforms. The Milky Way's point draws alone. */
	private drawExactSprite(exact: ExactStar, walk: TreeWalk, node: StarNode, row: number): void {
		this.dropExactSprite(exact);
		const data = node.data!;
		const point = exact.points;
		const home = exact.star.id === this.homeId;
		if (home) (point.geometry.getAttribute('shapeRadius').array as Float32Array).fill(0);
		if (!node.shapes || home) return;
		const u = (point.material as ShaderMaterial).uniforms;
		const sprite = makeGalaxySprites(
			data.geometry,
			node.shapes,
			data.origin,
			{ ...walk.uniforms, uGain: this.exactGain },
			{ uFade: u.uFade, uShapeShare: u.uShapeShare, uFloor: u.uFloor, ...noRows() },
			[row]
		);
		if (!sprite) return;
		// In the point's frame, at the row's place in the walk's units.
		const s = walk.scale;
		const [x, y, z] = data.origin;
		sprite.mesh.position.set(x * s, y * s, z * s).sub(point.position);
		sprite.mesh.scale.setScalar(s);
		sprite.mesh.updateMatrix();
		sprite.mesh.renderOrder = STAR_RENDER_ORDER;
		point.add(sprite.mesh);
		exact.sprite = sprite;
	}

	private dropExactSprite(exact: ExactStar): void {
		if (exact.card) exact.walk?.cards?.drop(exact.card);
		exact.card = null;
		const mesh = exact.sprite?.mesh;
		if (!mesh) return;
		mesh.removeFromParent();
		mesh.material.dispose();
		mesh.geometry.dispose();
		exact.sprite = null;
	}

	private dropExact(exact: ExactStar): void {
		this.dropExactSprite(exact);
		const lens = exact.lens;
		if (exact.surface) {
			exact.surface.removeFromParent();
			(lens?.surface?.sphere ?? exact.surface.geometry).dispose();
			(lens?.surface?.plain ?? exact.surface.material).dispose();
			lens?.surface?.lensed.dispose();
			lens?.surface?.second?.removeFromParent();
			lens?.surface?.second?.material.dispose();
		}
		exact.points.removeFromParent();
		exact.points.geometry.dispose();
		(lens?.point.plain ?? (exact.points.material as ShaderMaterial)).dispose();
		if (lens) this.dropLensMaterial(lens.point.primary);
		if (exact.pick) {
			exact.pick.material?.dispose();
			this.pickRegistry.release(EXACT_PICK_PREFIX + exact.star.id);
		}
		for (const walk of this.walks) walk.forgetExact(exact.star.id);
	}

	/** The Milky Way tree, once its metadata is in. */
	treeEntry(): ExtrasolarTree | null {
		return this.mw?.tree ?? null;
	}

	/** How far the camera may go from its target, scene units: the galaxy
	 *  tree's root half size. Null without a galaxy tree. */
	galaxyReach(): number | null {
		const gx = this.gx;
		return gx && gx.tree.half_size * gx.scale * PC_SCENE;
	}

	/** Every drawn node, of every tree. */
	drawnNodes(): StarNodeView[] {
		const out: StarNodeView[] = [];
		for (const walk of this.walks) walk.views(out);
		return out;
	}

	/** The faintest apparent magnitude that the tree `tree` draws now, for
	 *  its rows' visibility ranges; null without that tree. */
	drawnLimit(tree: string): number | null {
		return this.walk(tree)?.uniforms.uLimit.value ?? null;
	}

	/** A drawn node by tree and name. */
	node(name: string, tree: string = MILKY_WAY_TREE): StarNodeView | undefined {
		const walk = this.walk(tree);
		const node = walk?.nodes.get(name);
		return node && walk!.view(node);
	}

	private walk(tree: string): TreeWalk | undefined {
		return this.walks.find((walk) => walk.name === tree);
	}

	/** What a pick pass draws for the stars: each drawn node in view and the
	 *  exact stars. Empty while the starfield draws nothing. */
	pickDraws(): PickDraw[] {
		const out: PickDraw[] = [];
		for (const walk of this.walks) walk.pickDraws(out);
		for (const exact of this.exact.values()) {
			if (!this.exactGroup.visible || !exact.points.visible) continue;
			exact.pick ??= {
				base: this.pickRegistry.allocateRows(EXACT_PICK_PREFIX + exact.star.id, 1),
				material: null,
				draw: null
			};
			const draw = exact.points.material as ShaderMaterial;
			const material = pickMaterial(exact.pick, draw, exact.lens?.point.primary);
			out.push({ points: exact.points, material });
		}
		return out;
	}

	/** The object of a pick-id from {@link pickDraws}, or null. */
	pickedStar(pickId: number): PickedStar | null {
		const at = this.pickRegistry.locate(pickId);
		if (!at) return null;
		if (at.groupId.startsWith(EXACT_PICK_PREFIX)) {
			const id = Number(at.groupId.slice(EXACT_PICK_PREFIX.length));
			return this.exact.has(id) ? { id } : null;
		}
		for (const walk of this.walks) {
			const node = walk.pickedNode(at.groupId);
			if (node !== null) return { tree: walk.name, node, row: at.row };
		}
		return null;
	}

	/** The ID of a picked object. A node's ID file loads on the first pick in
	 *  it and stays while the node is cached. */
	async starId(star: PickedStar): Promise<number> {
		if ('id' in star) return star.id;
		const walk = this.walk(star.tree);
		if (!walk) throw new Error(`[starfield] no tree ${star.tree} to read IDs from`);
		return walk.rowId(star.node, star.row);
	}

	/** Scene position (barycentre origin, scene units) of a row of a loaded
	 *  node; a close approach takes the record's position. */
	rowPosition(name: string, row: number, tree: string = MILKY_WAY_TREE): Vec3 | null {
		return this.walk(tree)?.rowPosition(name, row) ?? null;
	}

	stats(): StarfieldStats {
		const mw = this.mw;
		let cachedNodes = 0;
		for (const walk of this.walks) {
			for (const node of walk.nodes.values()) if (node.data) cachedNodes++;
		}
		const gx = this.gx;
		return {
			drawnNodes: mw?.drawn.size ?? 0,
			drawnPoints: mw?.drawnPoints() ?? 0,
			cachedNodes,
			cachedBytes: this.cachedBytes,
			loading: mw?.loading ?? 0,
			limit: mw?.drawnLimit ?? this.uniforms.uLimit.value,
			targetLimit: mw?.targetLimit ?? BASE_LIMIT_MAG,
			dotLimit: this.uniforms.uLimit.value,
			glowExposure: this.glowExposure,
			glowLimit: this.glowLimit,
			active: this.active,
			share: this.sky.share,
			galaxies: gx && {
				drawnNodes: gx.drawn.size,
				drawnPoints: gx.drawnPoints(),
				loading: gx.loading,
				limit: gx.drawnLimit,
				targetLimit: gx.targetLimit,
				homeShare: gx.rowShare.value
			}
		};
	}

	/** The starfield's share of the sky, 0 to 1. */
	share(): number {
		return this.sky.share;
	}

	/** The exact stars' share, 0 to 1. */
	exactShare(): number {
		return this.exactFade.share;
	}

	/** Undefined until the row loads. An elliptical has no disc. */
	discNormal(id: number): Vec3 | null | undefined {
		const at = this.exact.get(id)?.row;
		const shapes = at?.node.shapes;
		if (!at || !shapes) return undefined;
		const { row } = at;
		if (!shapes.radiusPc[row] || shapes.type[row] === TYPE_ELLIPTICAL) return null;
		const i = 4 * row;
		const n = treeToScene(
			shapes.tilt[i],
			shapes.tilt[i + 1],
			shapes.tilt[i + 2],
			_axis
		).normalize();
		return [n.x, n.y, n.z];
	}

	/** The galaxy tree's cards; null without a galaxy tree or its images. */
	galaxyCards(): GalaxyCards | null {
		return this.gx?.cards ?? null;
	}

	/** The skybox's share of the sky, 0 to 1. Out of the solar system it is 0. */
	skyboxShare(): number {
		return 1 - this.outsideFade.share;
	}

	/** Local stars share exposure, but stay visible independently of the sky layer. */
	updateLocalStar(points: Points, focused: boolean): void {
		const uniforms = (points.material as ShaderMaterial).uniforms;
		// The point reads the stars' own uniforms, as an exact star does. Its gain
		// stays its own: it draws inside the solar system, where the stars' gain is 0.
		if (uniforms.uLimit !== this.uniforms.uLimit) {
			Object.assign(uniforms, this.uniforms, { uGain: uniforms.uGain });
		}
		uniforms.uFloor.value = focused ? FOCUS_FLOOR_MAG : NO_FLOOR;
		uniforms.uDustNode.value = this.sunDust.shift * (this.dust?.share ?? 0);
		if (this.localLens?.points !== points) {
			this.dropLocalLens();
			if (!this.lensed) return;
			this.localLens = { points, ...this.pointLens(points.material as ShaderMaterial) };
		}
		points.material = this.lensed ? this.localLens.primary : this.localLens.plain;
	}

	/** Whether the stars can draw, so that the camera may leave the solar system. */
	availability(): StarfieldAvailability {
		return this.drawable;
	}

	/** True while stars or dust the view wants are still on their way. Unlike
	 *  {@link busy}, a fade is not a wait: it ends only as time passes. */
	loadingData(): boolean {
		if (this.dustRaysLeft) return true;
		return this.walks.some((walk) => walk.loadingData());
	}

	/** True while a frame would change what draws. */
	busy(): boolean {
		// A preload draws nothing: each node that comes in asks for its own frame.
		if ((this.loadingNodes() > 0 && this.whole) || this.dustRaysLeft) return true;
		if (this.dust?.busy() || this.glow?.busy()) return true;
		if (this.sky.fading || this.exactFade.fading || this.outsideFade.fading) return true;
		return this.walks.some((walk) => walk.busy());
	}

	private loadingNodes(): number {
		let loading = 0;
		for (const walk of this.walks) loading += walk.loading;
		return loading;
	}

	/**
	 * Per drawn frame. `focus` is the floating origin (scene units from the
	 * barycentre); `gain` dims the stars with the sky. `exposure` is the
	 * physical exposure, null with the setting off.
	 *
	 * The layer switch only decides what draws, as for every other layer. The
	 * nodes follow the camera while the layer is hidden, so a switch never
	 * sends a request. A layer switched off before the map opened never
	 * fetches.
	 */
	update(
		camera: PerspectiveCamera,
		focus: Vec3,
		pixelRatio: number,
		gain: number,
		nowMs: number,
		viewportHeight = 1,
		exposure: StarExposure | null = null
	): void {
		const dtMs = this.lastFrameMs ? Math.min(nowMs - this.lastFrameMs, 250) : 0;
		this.lastFrameMs = nowMs;
		const wx = camera.position.x + focus[0];
		const wy = camera.position.y + focus[1];
		const wz = camera.position.z + focus[2];
		const au = Math.hypot(wx, wy, wz) / AU_SCALE;
		const switchAu = Math.max(au, camera.position.length() / AU_SCALE);
		this.outside = starsTakeSky(switchAu, this.outside);
		if (!this.active && au > PREFETCH_AU) this.active = true;
		else if (this.active && au < RELEASE_AU) this.stopLoading();
		this.milkyWay = this.whole || (this.budget.preload === true && au > MILKY_WAY_PREFETCH_AU);
		if (this.loads) this.start();

		const shown = this.ctx.layers.isVisible('starfield');
		const drawsTrees = this.walks.length > 0;
		if (this.walking && !this.loads) this.dropWalk();
		this.walking = this.loads;
		this.outsideFade.step(this.outside, dtMs);
		this.sky.step(shown && drawsTrees && this.outside, dtMs);
		this.exactFade.step(shown && drawsTrees && this.outside, dtMs);
		const skyShare = this.sky.share;
		this.group.visible = shown && drawsTrees && skyShare > 0;
		const heightPx = viewportHeight * pixelRatio;
		for (const walk of this.walks) {
			walk.group.visible = shown && skyShare > 0;
			walk.uniforms.uPixelRatio.value = pixelRatio;
			walk.uniforms.uViewportPx.value.set(heightPx * camera.aspect, heightPx);
		}
		this.uniforms.uPixelRatio.value = pixelRatio;
		this.uniforms.uViewportPx.value.set(heightPx * camera.aspect, heightPx);
		this.pixelRad = centrePixelRad(camera, viewportHeight);
		this.exactGroup.visible = shown && this.exactFade.share > 0;
		const cut = this.expose(camera, viewportHeight, exposure);
		const mw = this.mw;
		if (!drawsTrees) {
			this.uniforms.uLimit.value = Math.min(NO_TREE_LIMIT, cut);
			return;
		}

		for (const walk of this.walks) walk.setMatrix(focus);
		this.exactGroup.matrix.fromArray(treeMatrixElements(focus, this.matrix));
		this.exactGroup.matrixWorldNeedsUpdate = true;

		const cam = sceneToTree(wx, wy, wz);
		const fromSunPc = Math.hypot(wx, wy, wz) / PC_SCENE;
		const stars = this.starExposure(cam, fromSunPc, cut);
		const galaxies: Exposure = {
			target: galaxyLimitMag(fromSunPc),
			glowShare: 0,
			glowLimit: BASE_LIMIT_MAG,
			cut: Infinity
		};
		for (const walk of this.walks) {
			const target = walk === mw ? stars.target : galaxies.target;
			if (target !== walk.targetLimit) this.dirty = true;
			walk.targetLimit = target;
		}

		this.updateHome(cam, pixelRatio);
		const due = this.dirty || nowMs - this.lastSelectMs >= SELECT_EVERY_MS;
		if (this.loads && due) this.select(cam, stars, galaxies, nowMs);

		for (const walk of this.walks) {
			const share = walk === mw ? 1 - this.starsLight : 1;
			walk.ease(dtMs, walk === mw ? stars : galaxies, gain * skyShare * share);
		}
		this.exactGain.value = gain * this.exactFade.share;
		if (this.homeLookup !== null && !this.retries.waiting(HOME)) {
			void this.findHome(this.homeLookup);
		}
		this.lensed =
			this.lens !== null && this.lensing.frame(this.lens, camera, viewportHeight, pixelRatio);
		const view = new ViewCone(camera);
		let adds = ADDS_PER_FRAME;
		// Before the exact stars: a node that comes in can give an exact galaxy
		// or cluster its row and a new material, which takes this frame's lens
		// and fade below.
		for (const walk of this.walks) adds -= walk.applyFades(dtMs, view, focus, adds);
		const pixel = pixelAngle(camera, viewportHeight) / pixelRatio;
		for (const exact of this.exact.values()) {
			this.moveExact(exact);
			this.lensExact(exact, camera, focus, pixel);
			this.updateSurface(exact, camera, focus, viewportHeight, pixel);
		}

		for (const walk of this.walks) {
			const s = walk.scale;
			const at: Vec3 = [cam[0] / s, cam[1] / s, cam[2] / s];
			walk.countSprites(at, view, focus, this.pixelRad, nowMs);
			for (const exact of this.exact.values()) {
				if (exact.walk === walk)
					walk.drawExactCard(exact, at, this.pixelRad, nowMs, this.exactGain);
			}
		}
		// An exact object counts for the tree whose walk found its row; a star has
		// no walk. A galaxy or a cluster that waits for its row draws nothing, and
		// nor do the stars' nodes once the Milky Way's point holds all its light.
		let drawing = this.starsLight < 1 && this.walkDraws(this.mw);
		let drawingGalaxies = this.walkDraws(this.gx);
		if (this.exactGroup.visible) {
			for (const exact of this.exact.values()) {
				if (!exact.points.visible) continue;
				if (exact.walk !== null && exact.walk === this.gx) drawingGalaxies = true;
				else drawing = true;
			}
		}
		this.updateDust(cam, drawing || drawingGalaxies, nowMs, dtMs);
		this.glow?.update({
			camera,
			at: cam,
			treeToScene: this.matrix,
			treeScale: PC_SCENE,
			active: this.milkyWay,
			drawing: shown && mw !== null,
			share: gain * skyShare * (1 - this.homeLight),
			fromCentrePc: this.fromCentrePc,
			point: this.homePoint,
			clouds: this.cloudsShare,
			skybox: this.ctx.layers.isVisible('stars') ? gain * this.skyboxShare() : 0,
			heightPx: viewportHeight,
			skyboxLayer: this.ctx.layers.isVisible('stars'),
			nowMs,
			dtMs
		});
		applyCloudDust(this.uniforms, this.glow?.cloudDust ?? null, this.dust, cam);
		this.ctx.credits.setStars(drawing ? this.sceneCredits() : NO_CREDITS);
		this.ctx.credits.setGalaxies(drawingGalaxies ? this.galaxySceneCredits(nowMs) : NO_CREDITS);
		this.ctx.credits.setGalaxyModel(this.glow?.modelInView ?? false);
	}

	/** The galaxy catalogues and the surveys of the cards that draw. The
	 *  array changes only when they do. */
	private galaxySceneCredits(nowMs: number): readonly ExtrasolarCredit[] {
		const images = this.gx?.cards?.credits(nowMs) ?? NO_CREDITS;
		if (images.length === 0) return this.galaxyCredits;
		if (images !== this.imageCredits || this.galaxyCredits !== this.imageBase) {
			this.imageCredits = images;
			this.imageBase = this.galaxyCredits;
			this.mergedGalaxyCredits = [...this.galaxyCredits, ...images];
		}
		return this.mergedGalaxyCredits;
	}

	/**
	 * Give the stars' uniforms the physical exposure. Returns the limit it
	 * draws to, Infinity with none. The pixel is the CSS pixel at the centre
	 * of the view.
	 */
	private expose(
		camera: PerspectiveCamera,
		viewportHeight: number,
		exposure: StarExposure | null
	): number {
		if (!exposure) return Infinity;
		const pixelSr = (2 / (camera.projectionMatrix.elements[5] * viewportHeight)) ** 2;
		const { unit, cut } = exposedMags(exposure.value, pixelSr);
		const uniforms = this.uniforms;
		uniforms.uLightMag.value = unit;
		uniforms.uPsf.value = exposure.tuning.starPsf;
		uniforms.uGrow.value = exposure.tuning.starGrow;
		return cut;
	}

	/** The Milky Way tree's exposure from the camera at `cam` (pc), `fromSunPc`
	 *  from the Sun, with the physical limit `cut`. */
	private starExposure(cam: Vec3, fromSunPc: number, cut: number): Exposure {
		// With no glow the dots hold all the catalogue's light, so they keep the drawn limit's exposure.
		const glowGain = this.glow?.dotsGain(cam) ?? null;
		this.glowExposure = glowGain === null ? 0 : glowExposureShare(fromSunPc);
		this.glowLimit = glowLimitMag(glowGain ?? 1);
		return {
			target: targetLimitMag(fromSunPc),
			glowShare: this.glowExposure,
			glowLimit: this.glowLimit,
			cut
		};
	}

	/** Walk each tree. The stars go first; the galaxies take the points they
	 *  leave, at least their least share, and load only once the whole walk
	 *  does. Where the Milky Way's point holds all its light, the stars draw
	 *  none, and load only the boxes that may hold an exact cluster's row. A
	 *  box that loads whatever the budget can take from the galaxies' share. */
	private select(cam: Vec3, stars: Exposure, galaxies: Exposure, nowMs: number): void {
		this.dirty = false;
		this.lastSelectMs = nowMs;
		const fetches = this.whole ? this.budget.fetches : PRELOAD_FETCHES;
		// Out of the solar system the nodes are the view, and go before the dust and the glow.
		const priority: RequestPriority = this.whole ? 'auto' : 'low';
		let left = this.budget.points;
		// Held from the stars from the start, so they do not load what they then drop.
		const galaxyShare = this.whole && this.gx ? this.budget.points * GALAXY_LEAST_POINTS : 0;
		for (const walk of this.walks) {
			const others = this.loadingNodes() - walk.loading;
			const starsDark = this.starsLight >= 1;
			if (walk === this.mw && starsDark && walk.pendingPlaces().length === 0) {
				walk.dropWalk();
			} else if (walk === this.mw) {
				const reach = this.whole ? stars.target : Math.min(stars.target, PRELOAD_LIMIT_MAG);
				const budget = starsDark ? 0 : left - galaxyShare;
				left -= walk.select(cam, stars, budget, reach, fetches, others, priority, nowMs);
			} else if (this.whole && this.homeTried) {
				const s = walk.scale;
				const at: Vec3 = [cam[0] / s, cam[1] / s, cam[2] / s];
				walk.select(at, galaxies, left, galaxies.target, fetches, others, priority, nowMs);
				walk.loadShapes(at, this.pixelRad);
			} else {
				walk.dropWalk();
			}
		}
		this.evict();
	}

	/** Drop the least recently wanted nodes of every tree past the byte
	 *  budget; a node goes after its children. */
	private evict(): void {
		if (this.cachedBytes <= this.budget.bytes) return;
		const candidates: { walk: TreeWalk; node: StarNode }[] = [];
		for (const walk of this.walks) walk.evictable(candidates);
		candidates.sort(
			(a, b) => a.node.lastWantedMs - b.node.lastWantedMs || b.node.depth - a.node.depth
		);
		for (const { walk, node } of candidates) {
			if (this.cachedBytes <= this.budget.bytes) break;
			// A child dropped earlier in this pass leaves its parent free to go next time.
			if (node.children.some((child) => child.data)) continue;
			walk.release(node);
		}
	}

	private walkDraws(walk: TreeWalk | null): boolean {
		return walk !== null && walk.group.visible && walk.drawn.size > 0;
	}

	/**
	 * The Milky Way's point takes its share as the node with its row fades in,
	 * and its exact point draws that light too. The share of the glow that
	 * draws the Milky Way from outside (`MilkyWayGlow.outside`) gives the
	 * point the light as a galaxy's sprite hands it over, by its half-light
	 * diameter (`spriteShare`). The rest goes by the camera's distance from
	 * the Galactic centre (`milkyWayPointShare`). The glow draws what the
	 * point does not; the stars and the glow's Clouds leave by the distance.
	 */
	private updateHome(cam: Vec3, pixelRatio: number): void {
		const [x, y, z] = GALACTIC_CENTRE;
		const fromCentre = Math.hypot(cam[0] - x, cam[1] - y, cam[2] - z);
		this.fromCentrePc = fromCentre;
		const gx = this.gx;
		// With no galaxy tree, nothing else draws the Clouds.
		this.cloudsShare = 1;
		if (!gx) return;
		const outside = this.glow?.outside ?? 0;
		const px = milkyWayPx(fromCentre, this.pixelRad);
		const farShare = milkyWayPointShare(fromCentre);
		this.cloudsShare = 1 - farShare;
		gx.rowShare.value = farShare + outside * (1 - spriteShare(px) - farShare);
		// While the first lookup of its place runs, the point cannot draw.
		const arrival = this.homeTried ? gx.homeArrival() : 0;
		this.homeLight = gx.rowShare.value * arrival;
		this.starsLight = this.homeLight + outside * Math.max(farShare - this.homeLight, 0);
		this.homePoint =
			outside > 0 ? this.milkyWayPoint(gx, fromCentre, px, pixelRatio, arrival) : null;
	}

	/** The light the Milky Way's point would draw, `fromCentrePc` away with a
	 *  half-light diameter of `px`, as the shader draws its row. */
	private milkyWayPoint(
		gx: TreeWalk,
		fromCentrePc: number,
		px: number,
		pixelRatio: number,
		arrival: number
	): MilkyWayPoint {
		const row = gx.homeRow();
		if (!row) return { px, arrival, light: [0, 0, 0], blurPx2: 0 };
		const own = row.rest > NO_REST_COLOUR + 1;
		const light = galaxyLight(own ? row.rest : TYPICAL_REST_GR, fromCentrePc * 1e-6);
		const m = row.mag + 5 * Math.log10(fromCentrePc) - 5 + light.dimming;
		const above = gx.uniforms.uLimit.value - m;
		const colour = own ? planckianRgb(light.cct, [0, 0, 0]) : row.colour;
		// Under the limit the fade in of the light is 0.
		const total = extendedLight(above, px, pixelRatio);
		const dotPx = starDot(galaxyAbove(above)).sizePx * pixelRatio;
		return {
			px,
			arrival,
			light: [total * colour[0], total * colour[1], total * colour[2]],
			blurPx2: 0.025 * dotPx * dotPx
		};
	}

	/** Stars and the dust in front of them draw together. A store takes this on
	 *  each frame, so the array changes only when the dust's credits do. The glow
	 *  has no sources of its own: they are the tree's and the nest's. */
	private sceneCredits(): readonly ExtrasolarCredit[] {
		const dust = this.dust?.credits() ?? NO_CREDITS;
		if (dust !== this.dustCredits) {
			this.dustCredits = dust;
			this.mergedCredits = [...this.credits, ...dust];
		}
		return dust.length === 0 ? this.credits : this.mergedCredits;
	}

	private updateDust(cam: Vec3, drawing: boolean, nowMs: number, dtMs: number): void {
		const dust = this.dust;
		if (!dust) return;
		dust.update(cam, this.milkyWay, drawing, nowMs, dtMs);
		dust.apply(this.uniforms);
		if (dust.nodeMode) {
			this.runDustRays(dust);
			this.dustRaysRan = true;
		} else if (this.dustRaysRan) {
			this.dropDustRays();
		}
		for (const node of this.mw?.drawn ?? []) {
			if (!node.points) continue;
			(node.points.material as ShaderMaterial).uniforms.uDustNode.value =
				node.dust.shift * dust.share;
		}
		for (const { points, dust: state } of this.exact.values()) {
			(points.material as ShaderMaterial).uniforms.uDustNode.value = state.shift * dust.share;
		}
	}

	/** Bring each drawn star node's shift up to the origin in use, in the time
	 *  one frame may spend. */
	private runDustRays(dust: StarDust): void {
		const deadline = performance.now() + DUST_RAYS_MS;
		this.dustRaysLeft = false;
		for (const { points, dust: state, walk } of this.exact.values()) {
			// The rows of a tree without stars take no dust, so their exact points take none.
			if (walk && !walk.stars) continue;
			const at = points.position;
			shiftPoint(dust, state, [at.x, at.y, at.z]);
		}
		shiftPoint(dust, this.sunDust, SUN_TREE);
		const queue = this.dustQueue;
		queue.length = 0;
		for (const node of this.mw?.drawn ?? []) queue.push(node);
		for (let k = 0; k < queue.length; k++) {
			const at = (this.dustCursor + k) % queue.length;
			const node = queue[at];
			const state = node.dust;
			if (state.epoch === dust.epoch || !node.data) continue;
			if (performance.now() > deadline) {
				this.dustRaysLeft = true;
				this.dustCursor = at;
				return;
			}
			const { geometry, origin } = node.data;
			const offsets = geometry.getAttribute('position').array as Float32Array;
			const bounds = geometry.getAttribute('dustBound').array as Uint8Array;
			state.sample ??= dust.sample(offsets, bounds, origin);
			if (state.sample) state.shift = dust.shiftOf(state.sample);
			state.epoch = dust.epoch;
		}
		this.dustCursor = 0;
	}

	/** Node mode ended. A shift is for the origin it was made at, and the maps
	 *  count the same change, so none may stay. */
	private dropDustRays(): void {
		this.dustRaysRan = false;
		this.dustRaysLeft = false;
		this.dustCursor = 0;
		this.sunDust.shift = 0;
		this.sunDust.epoch = -1;
		for (const node of this.mw?.nodes.values() ?? []) {
			node.dust.shift = 0;
			node.dust.epoch = -1;
		}
		for (const exact of this.exact.values()) {
			exact.dust.shift = 0;
			exact.dust.epoch = -1;
		}
	}

	/** Put an exact star where its orbit has it now. */
	private moveExact({ star, points, surface }: ExactStar): void {
		const at = star.drawnAt ? sceneToTree(...star.drawnAt) : star.tree;
		if (!at) return;
		points.position.set(...at);
		points.updateMatrix();
		((points.material as ShaderMaterial).uniforms.uStarBase.value as Vector3).set(...at);
		if (!surface) return;
		surface.position.copy(points.position);
		surface.updateMatrix();
	}

	/** Give an exact star what it draws with under this frame's lens. `pixel`:
	 *  the angle of a device pixel. */
	private lensExact(exact: ExactStar, camera: PerspectiveCamera, focus: Vec3, pixel: number): void {
		const { star, points, surface } = exact;
		if (!this.lensed || star.id === this.lens?.id) {
			if (!exact.lens) return;
			points.material = exact.lens.point.plain;
			if (!surface || !exact.lens.surface) return;
			surface.material = exact.lens.surface.plain;
			surface.geometry = exact.lens.surface.sphere;
			surface.frustumCulled = true;
			exact.lens.surface.stretch = 1;
			return;
		}
		const lens = (exact.lens ??= {
			point: this.pointLens(points.material as ShaderMaterial),
			surface: surface && this.surfaceLens(surface)
		});
		points.material = lens.point.primary;
		const at = star.drawnAt ?? star.scene;
		if (!surface || !lens.surface || !at || star.radiusKm === null) return;
		const { plain, lensed, uniforms } = lens.surface;
		surface.material = lensed;
		surface.geometry = starGridGeometry();
		// The image is not where the sphere is.
		surface.frustumCulled = false;
		if (this.lens!.secondImages && !lens.surface.second) {
			const second = new Mesh(
				surface.geometry,
				lensSurfaceMaterial(plain, this.lensing.uniforms, uniforms, 'secondary')
			);
			second.name = 'star-photosphere-second';
			second.matrixAutoUpdate = false;
			second.frustumCulled = false;
			second.renderOrder = PHOTOSPHERE_RENDER_ORDER;
			this.exactGroup.add(second);
			lens.surface.second = second;
		}
		if (lens.surface.second) lens.surface.second.geometry = surface.geometry;
		camera.getWorldPosition(_eye);
		_star.set(at[0] - focus[0], at[1] - focus[1], at[2] - focus[2]).sub(_eye);
		_axis.copy(this.lens!.position).sub(_eye).normalize();
		const radius = kmToScene(star.radiusKm);
		setSurfaceLens(uniforms, _star, _axis, radius);
		const range = _star.length();
		const { uLensU, uLensRange, uLensShift } = this.lensing.uniforms;
		const reach = Math.min(Math.max(1 - uLensRange.value / range, 0), 1);
		const ring = Math.sqrt(2 * uLensU.value * reach);
		uniforms.uLensThin.value = MIN_IMAGE_PX * pixel;
		const seen = blueshift((plain.uniforms.uColor.value as Vector3).toArray(), uLensShift.value);
		uniforms.uColor.value.fromArray(seen.rgb).multiplyScalar(seen.gain);
		uniforms.uLuminance.value = (plain.uniforms.uLuminance.value as number) * seen.gain;
		// The point lens stretches the image about the hole by image angle over source angle.
		const beta = _star.angleTo(_axis);
		const image = 0.5 * (beta + Math.hypot(beta, 2 * ring));
		lens.surface.stretch = Math.max(image / Math.max(beta, radius / range), 1);
	}

	/** `pixel`: the angle of a device pixel. A neutron star's point hands over
	 *  to its surface while the lens quad draws that star. */
	private updateSurface(
		exact: ExactStar,
		camera: PerspectiveCamera,
		focus: Vec3,
		viewportHeight: number,
		pixel: number
	): void {
		const { star, surface, points: point } = exact;
		const home = star.id === this.homeId && this.gx ? this.homeLight : 1;
		const light = (star.light ?? 1) * home;
		const fade = (point.material as ShaderMaterial).uniforms.uFade;
		const at = star.drawnAt ?? star.scene;
		const neutron = star.id === this.lens?.id ? star.neutronStar : undefined;
		if (!at || (!neutron && (!surface || star.radiusKm === null))) {
			fade.value = light;
			return;
		}
		const distance = Math.hypot(
			at[0] - focus[0] - camera.position.x,
			at[1] - focus[1] - camera.position.y,
			at[2] - focus[2] - camera.position.z
		);
		if (neutron) {
			fade.value = light * (1 - imageShare(kmToScene(neutron.imageKm) / distance / pixel));
			return;
		}
		if (!surface || star.radiusKm === null) return;
		// A star too small for a disc can have an image wide enough for one.
		const radiusPx =
			((exact.lens?.surface?.stretch ?? 1) *
				((kmToScene(star.radiusKm) / distance) *
					camera.projectionMatrix.elements[5] *
					viewportHeight)) /
			2;
		const share = updateStarTransition(surface.material, null, point, radiusPx);
		surface.visible = share > 0;
		const second = exact.lens?.surface?.second;
		if (second) {
			second.visible = surface.visible && this.lensed && this.lens!.secondImages;
			second.material.transparent = surface.material.transparent;
			second.material.depthWrite = surface.material.depthWrite;
		}
		surface.material.uniforms.uGain.value = this.exactGain.value;
		surface.material.uniforms.uFade.value *= light;
		fade.value *= light;
	}

	dispose(): void {
		this.disposed = true;
		if (this.bootTimer !== null) clearTimeout(this.bootTimer);
		this.setExactStars([]);
		for (const walk of this.walks) walk.dispose();
		this.walks.length = 0;
		this.dropLocalLens();
		for (const material of this.lensKept.values()) material.dispose();
		disposeStarGrid();
		this.glow?.dispose();
		this.dust?.dispose();
		this.group.removeFromParent();
		this.exactGroup.removeFromParent();
	}

	/** Inside the solar system too, where a preload is asked for. */
	private get loads(): boolean {
		return this.whole || this.budget.preload === true;
	}

	/** The whole walk loads: the stars are, or are about to be, the sky. */
	private get whole(): boolean {
		return this.active || this.outside;
	}

	/** Back in the solar system: the walk goes back to the preload, where one
	 *  is asked for. */
	private stopLoading(): void {
		this.active = false;
		this.markDirty();
	}

	/** Nothing loads any more: every node fades out. The loaded ones stay in
	 *  the cache. */
	private dropWalk(): void {
		for (const walk of this.walks) walk.dropWalk();
		this.markDirty();
	}

	/** Fetch the trees' metadata while the answer is unknown. A failed fetch
	 *  gives no answer, and is tried again after a wait. */
	private start(): void {
		if (this.drawable !== 'unknown') return;
		// The boot's minor bodies go first while they draw. Out of the solar
		// system the stars are what the view waits for, so the wait has an end.
		this.bootGate ??= Promise.race([
			eagerMinorsDone,
			new Promise<void>((resolve) => (this.endBootWait = resolve))
		]);
		if (this.whole) {
			if (this.ctx.visibility.systemShare === 0) this.endBootWait?.();
			else this.bootTimer ??= setTimeout(() => this.endBootWait?.(), BOOT_GATE_MS);
		} else if (this.bootTimer !== null) {
			clearTimeout(this.bootTimer);
			this.bootTimer = null;
		}
		if (this.metadataLoading || this.retries.waiting(METADATA)) return;
		this.metadataLoading = true;
		void (async () => {
			await this.bootGate;
			const meta = await fetchExtrasolarMetadata();
			if (this.disposed) return;
			this.retries.clear(METADATA);
			if (!meta || !this.openTrees(meta)) {
				this.noStars();
				return;
			}
			const shown = meta.credits.filter(inSceneCredits);
			this.credits = shown.filter(isStarCredit);
			this.galaxyCredits = shown.filter(isGalaxyCredit);
			this.drawable = 'yes';
			this.markDirty();
			if (this.gx && meta.home_galaxy !== undefined) {
				this.homeId = meta.home_galaxy;
				this.homeLookup = meta.home_galaxy;
				this.homeTried = false;
			}
		})()
			.catch((err) => {
				if (this.disposed) return;
				console.warn('[starfield] metadata.json did not load:', err);
				this.retries.fail(METADATA);
			})
			.finally(() => {
				this.metadataLoading = false;
			});
	}

	/** A walk for each tree of the metadata that this host may draw, with a
	 *  unit and an offsets rule that this client knows. False when there is none. */
	private openTrees(meta: ExtrasolarMetadata): boolean {
		for (const name of TREES) {
			const tree = meta.trees[name];
			const scale = tree && treeScale(tree.units);
			if (!tree || !scale || !knownOffsets(tree.offsets) || !extrasolarAllowed(tree)) continue;
			const stars = name === MILKY_WAY_TREE;
			// The galaxies stay at the display level under the physical exposure.
			const walk = stars
				? new TreeWalk(name, tree, scale, this.host, this.group, this.uniforms, true)
				: new TreeWalk(
						name,
						tree,
						scale,
						this.host,
						this.scene,
						{ ...starUniforms(true), uPhysical: { value: false } },
						false
					);
			this.walks.push(walk);
			if (stars) this.mw = walk;
			else this.gx = walk;
		}
		return this.walks.length > 0;
	}

	/** The Milky Way's place in the galaxy tree, from its record, so that its
	 *  row draws only far from its centre. A failed lookup is tried again after a
	 *  wait; until one finds it, the row draws from everywhere. */
	private async findHome(id: number): Promise<void> {
		this.homeLookup = null;
		try {
			const found = await extrasolarLookup.live(id);
			this.retries.clear(HOME);
			const row = found.kind === 'live' ? homeRow(found.record) : null;
			const place = row && adoptedPlace(row);
			const gx = this.gx;
			if (!place || !gx || this.disposed) return;
			const s = gx.scale;
			gx.setHome([place.tree[0] / s, place.tree[1] / s, place.tree[2] / s]);
			this.onChange();
		} catch (err) {
			if (this.disposed) return;
			console.warn('[starfield] the Milky Way record did not load:', err);
			this.retries.fail(HOME);
			this.homeLookup = id;
		} finally {
			if (!this.homeTried && !this.disposed) {
				this.homeTried = true;
				this.markDirty();
			}
		}
	}

	/** No star draws this session: the camera goes back inside the solar system. */
	private noStars(): void {
		this.drawable = 'no';
		this.onChange();
	}

	private markDirty(): void {
		this.dirty = true;
		this.onChange();
	}

	/** The local star's point gets its own material back, which the
	 *  renderer's disposal frees with the point. */
	private dropLocalLens(): void {
		if (!this.localLens) return;
		this.localLens.points.material = this.localLens.plain;
		this.dropLensMaterial(this.localLens.primary);
		this.localLens = null;
	}

	/** The materials of a photosphere, plain and under a lens. */
	private surfaceLens(surface: Mesh<BufferGeometry, ShaderMaterial>): ExactLens['surface'] {
		const uniforms = surfaceLensUniforms();
		return {
			plain: surface.material,
			sphere: surface.geometry,
			uniforms,
			lensed: lensSurfaceMaterial(surface.material, this.lensing.uniforms, uniforms, 'primary'),
			second: null,
			stretch: 1
		};
	}

	private pointLens(plain: ShaderMaterial): PointLens {
		return { plain, primary: this.lensMaterial(plain, 'primary') };
	}

	private lensMaterial(plain: ShaderMaterial, image: StarImage): ShaderMaterial {
		// A galaxy's point gives its light to the sprite when near, also under the lens.
		const shapes = 'GALAXY_SHAPES' in plain.defines;
		const material = makeStarMaterial(this.uniforms, NO_FLOOR, shapes);
		const program = `${image}:${shapes}`;
		material.uniforms = { ...plain.uniforms, ...this.lensing.uniforms };
		lensStarShader(material, image);
		// A material has its program from its first draw. The star material's own hook sets the blend.
		const blend = material.onBeforeRender;
		material.onBeforeRender = (...args) => {
			blend.apply(material, args);
			if (!this.lensKept.has(program)) this.lensKept.set(program, material);
		};
		return material;
	}

	private dropLensMaterial(material: ShaderMaterial): void {
		if (![...this.lensKept.values()].includes(material)) material.dispose();
	}

	private exactMaterial(uniforms: StarUniforms, shapes = false): ShaderMaterial {
		const material = makeStarMaterial(
			{ ...uniforms, uGain: this.exactGain },
			FOCUS_FLOOR_MAG,
			shapes
		);
		material.uniforms.uFade.value = 1;
		return material;
	}

	/** One point at an exact star's place, in the Milky Way tree's frame. */
	private exactPoint(star: StarAnchor, uniforms: StarUniforms): Points {
		const geometry = new BufferGeometry();
		geometry.setAttribute('position', new BufferAttribute(new Float32Array(3), 3));
		// No magnitude in the record: it draws at the limit.
		const mag = star.absMag ?? NO_MAGNITUDE;
		geometry.setAttribute('mag', new BufferAttribute(new Float32Array([mag]), 1));
		const bpRp = new Float32Array([star.colour ?? NaN]);
		const colour = starColours(bpRp, new Uint8Array(3));
		geometry.setAttribute('starColour', new BufferAttribute(colour, 3, true));
		const bound = dustBounds(bpRp, [mag], new Uint8Array(1));
		geometry.setAttribute('dustBound', new BufferAttribute(bound, 1, true));
		geometry.setAttribute('fadeSize', new BufferAttribute(new Float32Array(1), 1));
		geometry.setAttribute('restColour', new BufferAttribute(new Float32Array([NO_REST_COLOUR]), 1));
		// A galaxy takes its row's shape (`adoptRow`).
		geometry.setAttribute('shapeRadius', new BufferAttribute(new Float32Array(1), 1));
		geometry.setAttribute('shapeTilt', new BufferAttribute(new Int16Array(4), 4, true));
		const material = this.exactMaterial(uniforms);
		const points = new Points(geometry, material);
		const at = star.drawnAt ? sceneToTree(...star.drawnAt) : star.tree!;
		points.position.set(...at);
		(material.uniforms.uStarBase.value as Vector3).set(...at);
		points.updateMatrix();
		points.matrixAutoUpdate = false;
		points.frustumCulled = false;
		points.renderOrder = STAR_RENDER_ORDER;
		points.userData.exactStar = star.id;
		this.exactGroup.add(points);
		return points;
	}
}
/** Two float32 steps: the record's place, computed again here, can round
 *  one step off the stored offset. */
const ROW_STEPS = 2 ** -22;
/** Floor of the match distance (tree units) for a row at its node's origin. */
const ROW_FLOOR = 1e-9;
/** The tree rounds magnitudes to 1/1024. */
const ROW_MAG = 0.01;

/**
 * The row of `star` in a node, or -1 when the node does not hold it. A row
 * is the star when its float32 offset is the record's place to within the
 * rounding, and its magnitude is the record's. A star with no magnitude has
 * no row, so a row at its place is a different star.
 */
export function findStarRow(
	data: { container: Container; info: NodeInfo; origin?: Vec3 },
	star: Pick<StarAnchor, 'tree' | 'absMag'>
): number {
	const { tree, absMag } = star;
	if (!tree || absMag === null) return -1;
	const mag = data.container.float32('mag');
	return findRowAt(data, tree, (i) => Math.abs(mag[i] - absMag) <= ROW_MAG);
}

/** The row of class `cls` at `place` (tree units) in a node, or -1: a galaxy
 *  or a star cluster, whose place is its own. */
export function findClassRow(
	data: { container: Container; info: NodeInfo; origin?: Vec3 },
	place: Vec3,
	cls: number
): number {
	if (!data.container.has('class')) return -1;
	const kind = data.container.uint8('class');
	return findRowAt(data, place, (i) => kind[i] === cls);
}

/** The row nearest `place` (tree units) of those at it to within the
 *  rounding that `matches` takes, or -1. */
function findRowAt(
	data: { container: Container; info: NodeInfo; origin?: Vec3 },
	place: Vec3,
	matches: (row: number) => boolean
): number {
	const { centre, half } = data.info;
	if (
		Math.max(
			Math.abs(place[0] - centre[0]),
			Math.abs(place[1] - centre[1]),
			Math.abs(place[2] - centre[2])
		) >
		half * (1 + 1e-6)
	) {
		return -1;
	}
	const origin = data.origin ?? centre;
	const ox = place[0] - origin[0];
	const oy = place[1] - origin[1];
	const oz = place[2] - origin[2];
	const tx = Math.abs(ox) * ROW_STEPS + ROW_FLOOR;
	const ty = Math.abs(oy) * ROW_STEPS + ROW_FLOOR;
	const tz = Math.abs(oz) * ROW_STEPS + ROW_FLOOR;
	const c = data.container;
	const x = c.float32('x');
	const y = c.float32('y');
	const z = c.float32('z');
	let best = -1;
	let bestDistance = Infinity;
	for (let i = 0; i < c.rows; i++) {
		const dx = Math.abs(x[i] - ox);
		const dy = Math.abs(y[i] - oy);
		const dz = Math.abs(z[i] - oz);
		if (dx > tx || dy > ty || dz > tz || !matches(i)) continue;
		const distance = dx + dy + dz;
		if (distance < bestDistance) {
			best = i;
			bestDistance = distance;
		}
	}
	return best;
}

/** The retry key of a node's shape file. */
function shapeKey(node: StarNode): string {
	return `shape:${node.name}`;
}

/** The camera's view without its far plane, for culling node boxes. */
class ViewCone {
	private readonly tanY: number;
	private readonly tanX: number;
	private readonly inverse: PerspectiveCamera['matrixWorldInverse'];

	constructor(camera: PerspectiveCamera) {
		this.tanY = Math.tan(((camera.fov / 2) * Math.PI) / 180) / camera.zoom;
		this.tanX = this.tanY * camera.aspect;
		this.inverse = camera.matrixWorldInverse;
	}

	/** A point of the tree (tree units) on view axes, scene units, in a tree
	 *  of `scale` parsecs to the unit. The vector is reused. */
	centre([cx, cy, cz]: Vec3, focus: Vec3, scale: number): Vector3 {
		const at = treeToScene(cx, cy, cz, _view, scale);
		return _view.set(at.x - focus[0], at.y - focus[1], at.z - focus[2]).applyMatrix4(this.inverse);
	}

	/** Whether the sphere of radius `r` about `at` (view axes) meets the view. */
	sees(at: Vector3, r: number): boolean {
		const depth = -at.z;
		if (depth < -r) return false;
		// Distance from the centre to each side plane, along its normal.
		const sideX = (Math.abs(at.x) - depth * this.tanX) / Math.hypot(1, this.tanX);
		const sideY = (Math.abs(at.y) - depth * this.tanY) / Math.hypot(1, this.tanY);
		return sideX <= r && sideY <= r;
	}
}

/** A binary min-heap of nodes on their magnitude. */
class NodeHeap {
	private readonly items: StarNode[] = [];

	push(node: StarNode): void {
		const items = this.items;
		items.push(node);
		let i = items.length - 1;
		while (i > 0) {
			const up = (i - 1) >> 1;
			if (items[up].magnitude <= items[i].magnitude) break;
			[items[up], items[i]] = [items[i], items[up]];
			i = up;
		}
	}

	pop(): StarNode | undefined {
		const items = this.items;
		const top = items[0];
		const last = items.pop();
		if (items.length > 0 && last) {
			items[0] = last;
			let i = 0;
			for (;;) {
				const l = 2 * i + 1;
				const r = l + 1;
				let min = i;
				if (l < items.length && items[l].magnitude < items[min].magnitude) min = l;
				if (r < items.length && items[r].magnitude < items[min].magnitude) min = r;
				if (min === i) break;
				[items[min], items[i]] = [items[i], items[min]];
				i = min;
			}
		}
		return top;
	}
}
