/**
 * The stars of the Milky Way render tree. Nodes load and unload as the camera
 * moves.
 *
 * A node holds the stars of its box that stay visible from farthest away. The
 * magnitude of a box is the apparent magnitude, seen from the camera, of the
 * brightest star that the box can hold (`boxMagnitude`). No star of the box is
 * brighter. The magnitude of a parent is never above the magnitudes of its
 * children, so the walk reaches each child through its parent.
 *
 * The walk takes the boxes under the limit magnitude, brightest first, until
 * the point budget is full. The first box that the budget leaves out sets the
 * drawn limit to its magnitude. Thus that box holds no star bright enough to
 * show, and nothing pops in when it loads later. A box that can hold a very
 * bright star loads whatever the budget. While boxes are still on their way
 * the limit rises no higher than the brightest of them, so a sky that loads
 * does not flash brighter than it will be. A limit already higher stays: to
 * lower it would dim the whole sky on each zoom in.
 *
 * The limit increases with the camera's distance from the barycentre, as an
 * exposure does. Near the Sun the sky stays as light as the skybox it takes
 * over from, and a zoom on another star keeps that star's sky. Away from the
 * Sun the dots move onto the glow's exposure (`band.ts`): the glow holds the
 * catalogue's light, so only the stars bright enough at that exposure draw,
 * and the walk fetches only the boxes that hold them.
 *
 * Inside the solar system the skybox is the sky. The starfield loads the
 * naked-eye sky there once the boot is over, so the stars are in when the
 * camera leaves, and past the Kuiper belt the dust and the glow load too.
 * Past a distance from the barycentre the whole walk loads, and past a
 * farther one the skybox fades out (`band.ts`): it is the sky seen from the
 * Sun. The stars take the sky there, and each node fades in as it comes.
 *
 * Loaded nodes stay in a cache with a byte budget. The node wanted least
 * recently goes first. Each drawn node is one `Points` in tree coordinates
 * (pc, ICRS axes), under a group that takes them to the floating-origin scene.
 *
 * A click picks a star as it is drawn: the pick pass draws each node with the
 * same shader and uniforms. A node's ID file loads on the first pick in it.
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
	extrasolarAllowed,
	extrasolarPath,
	fetchExtrasolarFile,
	fetchExtrasolarMetadata,
	inSceneCredits,
	type ExtrasolarCredit,
	type ExtrasolarTree
} from '#lib/fetch/extrasolar/files.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { eagerMinorsDone } from '#lib/scene/setup/load-gates.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { AU_SCALE, kmToScene } from '#lib/math/units.ts';
import { dustBounds } from '#lib/scene/dust/extinction.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import type { NodeSample } from '#lib/scene/dust/node-shift.ts';
import { makeStarSurfaceMaterial, updateStarTransition } from '../objects/sun';
import type { MilkyWayGlow } from '#lib/scene/glow/milky-way.ts';
import {
	BASE_LIMIT_MAG,
	MILKY_WAY_PREFETCH_AU,
	PREFETCH_AU,
	RELEASE_AU,
	boxDrawMag,
	dotLimit,
	glowExposureShare,
	glowLimitMag,
	targetLimitMag,
	starsTakeSky
} from './band';
import { photosphereColour, starColours } from './colour';
import {
	FOCUS_FLOOR_MAG,
	NO_FLOOR,
	makeStarMaterial,
	makeStarPickMaterial,
	starUniforms
} from './material';
import type { PickDraw } from '#lib/scene/interaction/gpu-pick.ts';
import type { PickRegistry } from '#lib/scene/interaction/pick-registry.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import {
	PC_SCENE,
	boxDistance,
	boxMagnitude,
	childCentre,
	sceneToTree,
	treeMatrixElements,
	treeToScene,
	type Vec3
} from './tree';

/** The tree the starfield draws. */
const TREE = 'mw';
const ROOT = 'r';
/** Retry key of `metadata.json`. No node has this name. */
const METADATA = 'metadata.json';
const NO_CREDITS: readonly ExtrasolarCredit[] = [];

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
/** Most nodes uploaded in one frame. */
const ADDS_PER_FRAME = 4;
/** Longest wait for the boot's minor bodies, out of the solar system. */
const BOOT_GATE_MS = 10_000;
/** Inside the solar system the walk stops at this magnitude: the boxes under
 *  it hold 99% of the stars the Sun's sky draws, in half the bytes. */
const PRELOAD_LIMIT_MAG = 6.5;
/** Node fetches at once inside the solar system, where they are not the view. */
const PRELOAD_FETCHES = 2;
/** A magnitude no star reaches, for an exact star with none. */
const NO_MAGNITUDE = 99;
/** Time (ms) one frame may spend on CPU rays through the dust. */
const DUST_RAYS_MS = 2;
/** First of the transparent objects, because the stars are behind everything. */
export const STAR_RENDER_ORDER = -1;
/** Pick ranges: a node's rows, and the point of each exact star. */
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
	name: string;
	rows: number;
	points: Points;
	container: Container;
	info: NodeInfo;
}

interface Loaded {
	container: Container;
	info: NodeInfo;
	geometry: BufferGeometry;
	bytes: number;
}

/** A pick range and the material that draws it, made on the first pick. */
interface PickRange {
	base: number;
	material: ShaderMaterial | null;
}

/** A star a click picked: an exact star, or a row of a drawn node. */
export type PickedStar = { id: number } | { node: string; row: number };

/** A star drawn on its own at its record's place, with its photosphere. */
interface ExactStar {
	star: StarAnchor;
	points: Points;
	surface: Mesh<SphereGeometry, ShaderMaterial> | null;
	pick: PickRange | null;
	dust: DustShift;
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
	/** Largest visibility range in the node, pc at the tree's limit magnitude. */
	range: number;
	parent: StarNode | null;
	children: StarNode[];
	state: 'idle' | 'loading' | 'loaded';
	abort: AbortController | null;
	data: Loaded | null;
	points: Points | null;
	/** The drawn limit over which a star of the box can draw, from the camera
	 *  at the last selection (`boxDrawMag`). */
	magnitude: number;
	wanted: boolean;
	lastWantedMs: number;
	/** 0 to 1; drawn while above 0. */
	fade: number;
	/** The row of each exact star in this node, -1 where it has none, by star ID. */
	hidden: Map<number, number>;
	/** Kept while the node is cached. */
	pick: PickRange | null;
	ids: { column: Float64Array; bytes: number } | null;
	dust: NodeDust;
}

/** Whether the stars can draw. `unknown` until the tree's metadata is in. */
export type StarfieldAvailability = 'unknown' | 'yes' | 'no';

export interface StarfieldStats {
	drawnNodes: number;
	drawnPoints: number;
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
}

const _view = new Vector3();

/** The Sun in tree coordinates. */
const SUN_TREE: Vec3 = [0, 0, 0];

/** Bring a point's shift up to the origin in use. */
function shiftPoint(dust: StarDust, state: DustShift, at: Vec3): void {
	if (state.epoch === dust.epoch) return;
	state.shift = dust.pointShift(at);
	state.epoch = dust.epoch;
}

export class StarfieldSystem {
	/** Tree coordinates to the floating-origin scene. */
	readonly group = new Group();
	/** The same, for the exact stars: they draw before the nodes are in. */
	readonly exactGroup = new Group();
	private readonly uniforms = starUniforms();
	private readonly exactGain = { value: 0 };
	private tree: ExtrasolarTree | null = null;
	private credits: ExtrasolarCredit[] = [];
	private dustCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private mergedCredits: readonly ExtrasolarCredit[] = NO_CREDITS;
	private root: StarNode | null = null;
	private readonly nodes = new Map<string, StarNode>();
	private readonly drawn = new Set<StarNode>();
	private readonly retries = new RetryBackoff<string>(() => this.markDirty());
	/** ID files on their way, by node: a second click in the node waits for the same one. */
	private readonly idLoads = new Map<string, Promise<Float64Array>>();
	private loading = 0;
	private cachedBytes = 0;
	/** `no` when the map has no extrasolar base, opened without the layer,
	 *  or the metadata has no tree that this host may draw. */
	private drawable: StarfieldAvailability;
	private metadataLoading = false;
	private bootGate: Promise<void> | null = null;
	private endBootWait: (() => void) | null = null;
	private bootTimer: ReturnType<typeof setTimeout> | null = null;
	private stale = false;
	private disposed = false;
	private dirty = true;
	private lastSelectMs = -Infinity;
	private lastFrameMs = 0;
	private targetLimit = BASE_LIMIT_MAG;
	/** The limit that the wanted set allows. It is below the target when the budget is full. */
	private allowedLimit = BASE_LIMIT_MAG;
	/** The drawn limit, eased toward the allowed one from the uniform's first value. */
	private drawnLimit = this.uniforms.uLimit.value;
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
	private readonly matrix: number[] = [];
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
		this.group.name = 'starfield';
		this.exactGroup.name = 'starfield-exact';
		for (const group of [this.group, this.exactGroup]) {
			group.matrixAutoUpdate = false;
			group.visible = false;
			scene.add(group);
		}
		const open = tilesBase() !== '' && !ctx.layers.skipped.has('starfield');
		this.drawable = open ? 'unknown' : 'no';
	}

	setBudget(budget: StarfieldBudget): void {
		this.budget = budget;
		this.markDirty();
	}

	/**
	 * The stars to draw on their own: `stars`, the focused one, the trip ends
	 * and the hosts of the planets drawn, and `companions`, the other stars of
	 * the focused system. Each draws at its record's place or on its drawn
	 * orbit, which is exact where a node's float32 row is not, whatever the
	 * drawn limit or the budget. Its row in the tree draws nothing meanwhile, so
	 * it is never drawn twice. A held star on a drawn orbit has no row, and a
	 * held host takes its point's. A companion takes no floor: it shows the
	 * light its row would.
	 */
	setExactStars(stars: readonly StarAnchor[], companions: readonly StarAnchor[] = []): void {
		const next = new Map<number, StarAnchor>();
		for (const star of [...stars, ...companions]) {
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
			const { uFloor } = (points.material as ShaderMaterial).uniforms;
			uFloor.value = floored.has(id) ? FOCUS_FLOOR_MAG : NO_FLOOR;
		}
		if (!changed) return;
		for (const node of this.drawn) if (node.points) this.applyHidden(node);
		this.onChange();
	}

	private makeExact(star: StarAnchor): ExactStar {
		const points = this.exactPoint(star);
		let surface: ExactStar['surface'] = null;
		if (star.radiusKm !== null && Number.isFinite(star.radiusKm) && star.radiusKm > 0) {
			const colour = new Color(...photosphereColour(star.teff, star.colour));
			surface = new Mesh(
				new SphereGeometry(kmToScene(star.radiusKm) / PC_SCENE, 96, 64),
				makeStarSurfaceMaterial(colour)
			);
			surface.name = 'star-photosphere';
			surface.position.copy(points.position);
			surface.updateMatrix();
			surface.matrixAutoUpdate = false;
			surface.visible = false;
			surface.renderOrder = STAR_RENDER_ORDER - 1;
			this.exactGroup.add(surface);
		}
		return { star, points, surface, pick: null, dust: { shift: 0, epoch: -1 } };
	}

	private dropExact(exact: ExactStar): void {
		if (exact.surface) {
			exact.surface.removeFromParent();
			exact.surface.geometry.dispose();
			exact.surface.material.dispose();
		}
		exact.points.removeFromParent();
		exact.points.geometry.dispose();
		(exact.points.material as ShaderMaterial).dispose();
		this.dropPick(exact.pick, EXACT_PICK_PREFIX + exact.star.id);
		for (const node of this.nodes.values()) node.hidden.delete(exact.star.id);
	}

	/** The tree being drawn, once its metadata is in. */
	treeEntry(): ExtrasolarTree | null {
		return this.tree;
	}

	/** Every drawn node. */
	drawnNodes(): StarNodeView[] {
		const out: StarNodeView[] = [];
		for (const node of this.drawn) {
			const view = this.view(node);
			if (view) out.push(view);
		}
		return out;
	}

	/** A loaded node by name, drawn or only cached. */
	node(name: string): StarNodeView | undefined {
		const node = this.nodes.get(name);
		return node ? this.view(node) : undefined;
	}

	/** What a pick pass draws for the stars: each drawn node in view and the
	 *  exact stars. Empty while the starfield draws nothing. */
	pickDraws(): PickDraw[] {
		const out: PickDraw[] = [];
		for (const node of this.drawn) {
			const points = node.points;
			if (!this.group.visible || !points?.visible || !node.data) continue;
			node.pick ??= {
				base: this.pickRegistry.allocateRows(
					NODE_PICK_PREFIX + node.name,
					node.data.container.rows
				),
				material: null
			};
			out.push({ points, material: this.pickMaterial(node.pick, points) });
		}
		for (const exact of this.exact.values()) {
			if (!this.exactGroup.visible || !exact.points.visible) continue;
			exact.pick ??= {
				base: this.pickRegistry.allocateRows(EXACT_PICK_PREFIX + exact.star.id, 1),
				material: null
			};
			out.push({ points: exact.points, material: this.pickMaterial(exact.pick, exact.points) });
		}
		return out;
	}

	/** The star of a pick-id from {@link pickDraws}, or null. */
	pickedStar(pickId: number): PickedStar | null {
		const at = this.pickRegistry.locate(pickId);
		if (!at) return null;
		if (at.groupId.startsWith(EXACT_PICK_PREFIX)) {
			const id = Number(at.groupId.slice(EXACT_PICK_PREFIX.length));
			return this.exact.has(id) ? { id } : null;
		}
		if (!at.groupId.startsWith(NODE_PICK_PREFIX)) return null;
		return { node: at.groupId.slice(NODE_PICK_PREFIX.length), row: at.row };
	}

	/** The ID of a picked star. A node's ID file loads on the first pick in it
	 *  and stays while the node is cached. */
	async starId(star: PickedStar): Promise<number> {
		if ('id' in star) return star.id;
		const ids = this.nodes.get(star.node)?.ids?.column ?? (await this.idsOf(star.node));
		const id = ids[star.row];
		if (!id) throw new Error(`[starfield] row ${star.row} of node ${star.node} has no ID`);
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
		if (!tree) throw new Error('[starfield] no tree to read IDs from');
		const container = await fetchExtrasolarFile(extrasolarPath(tree.ids, { name }), tree.token, {
			priority: 'high'
		});
		const node = this.nodes.get(name);
		const rows = node?.data?.container.rows;
		if (rows !== undefined && container.rows !== rows) {
			throw new Error(
				`[starfield] ID file of node ${name} has ${container.rows} rows, not ${rows}`
			);
		}
		const column = container.ids('id');
		if (node?.data && !node.ids) {
			node.ids = { column, bytes: container.buffer.byteLength };
			this.cachedBytes += container.buffer.byteLength;
		}
		return column;
	}

	private pickMaterial(range: PickRange, points: Points): ShaderMaterial {
		range.material ??= makeStarPickMaterial(points.material as ShaderMaterial, range.base);
		return range.material;
	}

	private dropPick(range: PickRange | null, groupId: string): void {
		if (!range) return;
		range.material?.dispose();
		this.pickRegistry.release(groupId);
	}

	/** Scene position (barycentre origin, scene units) of a row of a loaded
	 *  node. Its float32 offset from the node centre limits it to about
	 *  half · 2^-24 of the node; a close approach takes the record's position. */
	rowPosition(name: string, row: number): Vec3 | null {
		const data = this.nodes.get(name)?.data;
		if (!data || row < 0 || row >= data.container.rows) return null;
		const at = data.geometry.getAttribute('position').array as Float32Array;
		const [cx, cy, cz] = data.info.centre;
		const p = treeToScene(cx + at[3 * row], cy + at[3 * row + 1], cz + at[3 * row + 2], {
			x: 0,
			y: 0,
			z: 0
		});
		return [p.x, p.y, p.z];
	}

	stats(): StarfieldStats {
		let drawnPoints = 0;
		for (const node of this.drawn) drawnPoints += node.data?.container.rows ?? 0;
		let cachedNodes = 0;
		for (const node of this.nodes.values()) if (node.data) cachedNodes++;
		return {
			drawnNodes: this.drawn.size,
			drawnPoints,
			cachedNodes,
			cachedBytes: this.cachedBytes,
			loading: this.loading,
			limit: this.drawnLimit,
			targetLimit: this.targetLimit,
			dotLimit: this.uniforms.uLimit.value,
			glowExposure: this.glowExposure,
			glowLimit: this.glowLimit,
			active: this.active,
			share: this.sky.share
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
	}

	/** Whether the stars can draw, so that the camera may leave the solar system. */
	availability(): StarfieldAvailability {
		return this.drawable;
	}

	/** True while stars or dust the view wants are still on their way. Unlike
	 *  {@link busy}, a fade is not a wait: it ends only as time passes. */
	loadingData(): boolean {
		if (this.loading > 0 || this.dustRaysLeft) return true;
		for (const node of this.nodes.values()) {
			if (!node.wanted || this.retries.waiting(node.name)) continue;
			if (!node.data || !node.points) return true;
		}
		return false;
	}

	/** True while a frame would change what draws. */
	busy(): boolean {
		// A preload draws nothing: each node that comes in asks for its own frame.
		if ((this.loading > 0 && this.whole) || this.dustRaysLeft) return true;
		if (this.dust?.busy() || this.glow?.busy()) return true;
		if (this.sky.fading || this.exactFade.fading || this.outsideFade.fading) return true;
		if (this.drawn.size === 0) return false;
		if (Math.abs(this.drawnLimit - this.allowedLimit) > 0.01) return true;
		for (const node of this.drawn) {
			if (node.fade !== (node.wanted ? 1 : 0)) return true;
			if (node.wanted && node.data && !node.points) return true;
		}
		return false;
	}

	/**
	 * Per drawn frame. `focus` is the floating origin (scene units from the
	 * barycentre); `gain` dims the stars with the sky.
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
		viewportHeight = 1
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
		if (this.walking && !this.loads) this.dropWalk();
		this.walking = this.loads;
		this.outsideFade.step(this.outside, dtMs);
		this.sky.step(shown && this.root !== null && this.outside, dtMs);
		this.exactFade.step(shown && this.root !== null && this.outside, dtMs);
		const skyShare = this.sky.share;
		this.group.visible = shown && this.root !== null && skyShare > 0;
		this.exactGroup.visible = shown && this.exactFade.share > 0;
		this.uniforms.uPixelRatio.value = pixelRatio;
		if (!this.root) return;

		this.group.matrix.fromArray(treeMatrixElements(focus, this.matrix));
		this.group.matrixWorldNeedsUpdate = true;
		this.exactGroup.matrix.copy(this.group.matrix);
		this.exactGroup.matrixWorldNeedsUpdate = true;

		const cam = sceneToTree(wx, wy, wz);
		const fromSunPc = Math.hypot(wx, wy, wz) / PC_SCENE;
		const target = targetLimitMag(fromSunPc);
		if (target !== this.targetLimit) this.dirty = true;
		this.targetLimit = target;
		// With no glow the dots hold all the catalogue's light, so they keep the drawn limit's exposure.
		const glowGain = this.glow?.dotsGain(cam) ?? null;
		this.glowExposure = glowGain === null ? 0 : glowExposureShare(fromSunPc);
		this.glowLimit = glowLimitMag(glowGain ?? 1);

		const due = this.dirty || nowMs - this.lastSelectMs >= SELECT_EVERY_MS;
		if (this.loads && due) this.select(cam, nowMs);

		const easeMs = this.allowedLimit < this.drawnLimit ? LIMIT_FALL_MS : LIMIT_RISE_MS;
		const ease = dtMs > 0 ? 1 - Math.exp(-dtMs / easeMs) : 1;
		this.drawnLimit += (this.allowedLimit - this.drawnLimit) * ease;
		this.uniforms.uLimit.value = dotLimit(this.drawnLimit, this.glowExposure, this.glowLimit);
		this.uniforms.uGain.value = gain * skyShare;
		this.exactGain.value = gain * this.exactFade.share;
		for (const exact of this.exact.values()) {
			this.moveExact(exact);
			this.updateSurface(exact, camera, focus, viewportHeight);
		}

		this.applyFades(dtMs, camera, focus);
		const drawing =
			(this.group.visible && this.drawn.size > 0) ||
			(this.exactGroup.visible && this.exact.size > 0);
		this.updateDust(cam, drawing, nowMs, dtMs);
		this.glow?.update({
			camera,
			at: cam,
			treeToScene: this.matrix,
			treeScale: PC_SCENE,
			active: this.milkyWay,
			drawing: shown && this.root !== null,
			share: gain * skyShare,
			skybox: this.ctx.layers.isVisible('stars') ? gain * this.skyboxShare() : 0,
			heightPx: viewportHeight,
			skyboxLayer: this.ctx.layers.isVisible('stars'),
			nowMs,
			dtMs
		});
		this.ctx.credits.setStars(drawing ? this.sceneCredits() : NO_CREDITS);
		this.ctx.credits.setGalaxyModel(this.glow?.modelInView ?? false);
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
		for (const node of this.drawn) {
			if (!node.points) continue;
			(node.points.material as ShaderMaterial).uniforms.uDustNode.value =
				node.dust.shift * dust.share;
		}
		for (const { points, dust: state } of this.exact.values()) {
			(points.material as ShaderMaterial).uniforms.uDustNode.value = state.shift * dust.share;
		}
	}

	/** Bring each drawn node's shift up to the origin in use, in the time one
	 *  frame may spend. */
	private runDustRays(dust: StarDust): void {
		const deadline = performance.now() + DUST_RAYS_MS;
		this.dustRaysLeft = false;
		for (const { points, dust: state } of this.exact.values()) {
			const at = points.position;
			shiftPoint(dust, state, [at.x, at.y, at.z]);
		}
		shiftPoint(dust, this.sunDust, SUN_TREE);
		const queue = this.dustQueue;
		queue.length = 0;
		for (const node of this.drawn) queue.push(node);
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
			const { geometry, info } = node.data;
			const offsets = geometry.getAttribute('position').array as Float32Array;
			const bounds = geometry.getAttribute('dustBound').array as Uint8Array;
			state.sample ??= dust.sample(offsets, bounds, info.centre);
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
		for (const node of this.nodes.values()) {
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

	private updateSurface(
		exact: ExactStar,
		camera: PerspectiveCamera,
		focus: Vec3,
		viewportHeight: number
	): void {
		const { star, surface, points: point } = exact;
		const light = star.light ?? 1;
		const fade = (point.material as ShaderMaterial).uniforms.uFade;
		const at = star.drawnAt ?? star.scene;
		if (!surface || !at || star.radiusKm === null) {
			fade.value = light;
			return;
		}
		const distance = Math.hypot(
			at[0] - focus[0] - camera.position.x,
			at[1] - focus[1] - camera.position.y,
			at[2] - focus[2] - camera.position.z
		);
		const radiusPx =
			((kmToScene(star.radiusKm) / distance) *
				camera.projectionMatrix.elements[5] *
				viewportHeight) /
			2;
		const share = updateStarTransition(surface.material, null, point, radiusPx);
		surface.visible = share > 0;
		surface.material.uniforms.uGain.value = this.exactGain.value;
		surface.material.uniforms.uFade.value *= light;
		fade.value *= light;
	}

	dispose(): void {
		this.disposed = true;
		if (this.bootTimer !== null) clearTimeout(this.bootTimer);
		for (const node of this.nodes.values()) {
			node.abort?.abort();
			this.undraw(node);
			this.dropPick(node.pick, NODE_PICK_PREFIX + node.name);
			node.data?.geometry.dispose();
		}
		this.nodes.clear();
		this.setExactStars([]);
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
		for (const node of this.nodes.values()) {
			node.wanted = false;
			node.abort?.abort();
		}
		this.markDirty();
	}

	/** Fetch the tree's metadata while the answer is unknown. A failed fetch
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
			const tree = meta?.trees[TREE];
			if (this.disposed) return;
			this.retries.clear(METADATA);
			if (!meta || !tree || !extrasolarAllowed(tree)) {
				this.noStars();
				return;
			}
			this.tree = tree;
			this.credits = meta.credits.filter(inSceneCredits);
			this.root = this.record(ROOT, 0, tree.centre, tree.half_size, Infinity, null);
			this.drawable = 'yes';
			this.markDirty();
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

	/** No star draws this session: the camera goes back inside the solar system. */
	private noStars(): void {
		this.drawable = 'no';
		this.onChange();
	}

	private record(
		name: string,
		depth: number,
		centre: Vec3,
		half: number,
		range: number,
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
			pick: null,
			ids: null,
			dust: { sample: null, shift: 0, epoch: -1 }
		};
		this.nodes.set(name, node);
		return node;
	}

	private markDirty(): void {
		this.dirty = true;
		this.onChange();
	}

	/** Walk the loaded tree from the root, brightest box first. */
	private select(cam: Vec3, nowMs: number): void {
		const tree = this.tree;
		const root = this.root;
		if (!tree || !root) return;
		this.dirty = false;
		this.lastSelectMs = nowMs;
		for (const node of this.nodes.values()) node.wanted = false;

		const magnitude = (node: StarNode) => {
			if (node === root) return -Infinity;
			const near = boxDistance(cam, node.centre, node.half);
			const brightest = boxMagnitude(near, node.range, tree.range_limit_mag);
			return boxDrawMag(brightest, this.glowExposure, this.glowLimit);
		};
		const heap = new NodeHeap();
		root.magnitude = magnitude(root);
		heap.push(root);
		let points = 0;
		let allowed = this.targetLimit;
		const reach = this.whole ? this.targetLimit : Math.min(this.targetLimit, PRELOAD_LIMIT_MAG);
		const wanted: StarNode[] = [];
		// The brightest box still on its way. None is, once the export is stale.
		let coming = Infinity;
		const loadable = (node: StarNode) => !this.stale && !this.retries.waiting(node.name);
		for (let node = heap.pop(); node; node = heap.pop()) {
			if (node.magnitude > reach) break;
			// Rows are known once a node is in; until then a full node is assumed.
			const rows = node.data?.container.rows ?? tree.node_rows;
			if (points + rows > this.budget.points && node.magnitude > MUST_LOAD_MAG) {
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
		this.allowedLimit = Math.min(allowed, Math.max(coming, this.allowedLimit));

		const fetches = this.whole ? this.budget.fetches : PRELOAD_FETCHES;
		for (const node of wanted) {
			// Files of a newer export than the tab's metadata: the walk still shrinks, and loads no more.
			if (this.stale || this.loading >= fetches) break;
			if (node.state === 'idle' && !this.retries.waiting(node.name)) this.load(node);
		}
		for (const node of this.nodes.values()) {
			if (node.state !== 'loading' || node.wanted) continue;
			if (node.magnitude > Math.min(allowed, reach) + ABORT_MARGIN_MAG || !node.parent?.wanted) {
				node.abort?.abort();
			}
		}
		for (const node of wanted) if (node.data) this.drawn.add(node);
		this.evict();
	}

	private load(node: StarNode): void {
		const tree = this.tree;
		if (!tree) return;
		node.state = 'loading';
		this.loading++;
		const abort = new AbortController();
		node.abort = abort;
		fetchExtrasolarFile(extrasolarPath(tree.node, { name: node.name }), tree.token, {
			signal: abort.signal,
			// Out of the solar system the nodes are the view, and go before the dust and the glow.
			priority: this.whole ? 'auto' : 'low'
		})
			.then((container) => {
				if (this.disposed) return;
				this.retries.clear(node.name);
				this.adopt(node, container);
			})
			.catch((err: unknown) => {
				node.state = 'idle';
				if (this.disposed || abort.signal.aborted) return;
				if (err instanceof ExtrasolarStaleError) {
					// The files are from a newer export than the tab's metadata. Load no more.
					this.stale = true;
					return;
				}
				this.retries.fail(node.name);
				console.warn(`[starfield] node ${node.name} did not load:`, err);
			})
			.finally(() => {
				this.loading--;
				node.abort = null;
				this.markDirty();
			});
	}

	private adopt(node: StarNode, container: Container): void {
		const info = nodeInfo(container);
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
		const bpRp = container.float32('colour');
		const mag = container.float32('mag');
		const colour = starColours(bpRp, new Uint8Array(3 * rows));
		const bound = dustBounds(bpRp, mag, new Uint8Array(rows));
		const geometry = new BufferGeometry();
		geometry.setAttribute('position', new BufferAttribute(position, 3));
		geometry.setAttribute('mag', new BufferAttribute(mag, 1));
		geometry.setAttribute('starColour', new BufferAttribute(colour, 3, true));
		geometry.setAttribute('dustBound', new BufferAttribute(bound, 1, true));
		const bytes =
			container.buffer.byteLength + position.byteLength + colour.byteLength + bound.byteLength;
		node.data = { container, info, geometry, bytes };
		node.state = 'loaded';
		node.centre = info.centre;
		node.half = info.half;
		node.range = info.maxRange;
		this.cachedBytes += bytes;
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
					node
				)
			);
		}
	}

	/** Drop the least recently wanted nodes past the byte budget; a node goes
	 *  after its children. */
	private evict(): void {
		if (this.cachedBytes <= this.budget.bytes) return;
		const candidates = [...this.nodes.values()].filter(
			(node) =>
				node.data &&
				!node.wanted &&
				!node.points &&
				node.children.every((child) => child.state === 'idle' && !child.data)
		);
		candidates.sort((a, b) => a.lastWantedMs - b.lastWantedMs || b.depth - a.depth);
		for (const node of candidates) {
			if (this.cachedBytes <= this.budget.bytes) break;
			// A child dropped earlier in this pass leaves its parent free to go next time.
			if (node.children.some((child) => child.data)) continue;
			this.release(node);
		}
	}

	private release(node: StarNode): void {
		const data = node.data;
		if (!data) return;
		data.geometry.dispose();
		this.cachedBytes -= data.bytes;
		node.data = null;
		node.state = 'idle';
		node.hidden.clear();
		this.dropPick(node.pick, NODE_PICK_PREFIX + node.name);
		node.pick = null;
		if (node.ids) this.cachedBytes -= node.ids.bytes;
		node.ids = null;
		for (const child of node.children) this.forget(child);
		node.children = [];
	}

	/** Drop the records of a subtree that holds no data. */
	private forget(node: StarNode): void {
		for (const child of node.children) this.forget(child);
		this.nodes.delete(node.name);
	}

	/** Step the fades, add the nodes that came in, cull the drawn ones to the
	 *  view and take out the ones that faded away. */
	private applyFades(dtMs: number, camera: PerspectiveCamera, focus: Vec3): void {
		// A hidden node has no fade to show, and one would hold the loop awake.
		const step = this.group.visible ? dtMs / NODE_FADE_MS : 1;
		let adds = 0;
		const view = new ViewCone(camera);
		for (const node of [...this.drawn]) {
			const target = node.wanted ? 1 : 0;
			if (!node.points) {
				if (!node.wanted || !node.data || adds >= ADDS_PER_FRAME) {
					if (!node.wanted) this.drawn.delete(node);
					continue;
				}
				adds++;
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
			points.visible = view.sees(node, focus);
		}
	}

	private draw(node: StarNode): void {
		const data = node.data!;
		const material = makeStarMaterial(this.uniforms);
		(material.uniforms.uStarBase.value as Vector3).set(...data.info.centre);
		const points = new Points(data.geometry, material);
		points.position.set(...data.info.centre);
		points.updateMatrix();
		points.matrixAutoUpdate = false;
		// Culled here against the view cone: three's frustum has a far plane,
		// and a star past it draws on it.
		points.frustumCulled = false;
		points.renderOrder = STAR_RENDER_ORDER;
		points.userData.starNode = node.name;
		node.points = points;
		node.fade = 0;
		this.applyHidden(node);
		this.group.add(points);
	}

	/** One point at an exact star's place, in the tree's frame. */
	private exactPoint(star: StarAnchor): Points {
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
		const material = makeStarMaterial({ ...this.uniforms, uGain: this.exactGain }, FOCUS_FLOOR_MAG);
		material.uniforms.uFade.value = 1;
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

	/** Hide the rows of the exact stars in a drawn node, where the node holds them. */
	private applyHidden(node: StarNode): void {
		const rows = (node.points!.material as ShaderMaterial).uniforms.uHidden.value as Int32Array;
		rows.fill(-1);
		if (!node.data) return;
		let k = 0;
		for (const { star } of this.exact.values()) {
			let row = node.hidden.get(star.id);
			if (row === undefined) {
				row = findStarRow(node.data, star);
				node.hidden.set(star.id, row);
			}
			if (row >= 0 && k < rows.length) rows[k++] = row;
		}
	}

	private undraw(node: StarNode): void {
		const points = node.points;
		if (!points) return;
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
	}

	private view(node: StarNode): StarNodeView | undefined {
		const data = node.data;
		if (!data || !node.points) return undefined;
		return {
			name: node.name,
			rows: data.container.rows,
			points: node.points,
			container: data.container,
			info: data.info
		};
	}
}

/** Two float32 steps: the record's place, computed again here, can round
 *  one step off the stored offset. */
const ROW_STEPS = 2 ** -22;
/** Floor of the match distance (pc) for a row at the node centre. */
const ROW_FLOOR_PC = 1e-9;
/** The tree rounds magnitudes to 1/1024. */
const ROW_MAG = 0.01;

/**
 * The row of `star` in a node, or -1 when the node does not hold it. A row
 * is the star when its float32 offset is the record's place to within the
 * rounding, and its magnitude is the record's. A star with no magnitude has
 * no row, so a row at its place is a different star.
 */
export function findStarRow(
	data: { container: Container; info: NodeInfo },
	star: Pick<StarAnchor, 'tree' | 'absMag'>
): number {
	const { tree, absMag } = star;
	if (!tree || absMag === null) return -1;
	const { centre, half } = data.info;
	const ox = tree[0] - centre[0];
	const oy = tree[1] - centre[1];
	const oz = tree[2] - centre[2];
	if (Math.max(Math.abs(ox), Math.abs(oy), Math.abs(oz)) > half * (1 + 1e-6)) return -1;
	const tx = Math.abs(ox) * ROW_STEPS + ROW_FLOOR_PC;
	const ty = Math.abs(oy) * ROW_STEPS + ROW_FLOOR_PC;
	const tz = Math.abs(oz) * ROW_STEPS + ROW_FLOOR_PC;
	const c = data.container;
	const x = c.float32('x');
	const y = c.float32('y');
	const z = c.float32('z');
	const mag = c.float32('mag');
	let best = -1;
	let bestDistance = Infinity;
	for (let i = 0; i < c.rows; i++) {
		const dx = Math.abs(x[i] - ox);
		const dy = Math.abs(y[i] - oy);
		const dz = Math.abs(z[i] - oz);
		if (dx > tx || dy > ty || dz > tz) continue;
		if (Math.abs(mag[i] - absMag) > ROW_MAG) continue;
		const distance = dx + dy + dz;
		if (distance < bestDistance) {
			best = i;
			bestDistance = distance;
		}
	}
	return best;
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

	/** Whether the bounding sphere of a node's box meets the view. */
	sees(node: StarNode, focus: Vec3): boolean {
		const [cx, cy, cz] = node.centre;
		const at = treeToScene(cx, cy, cz, _view);
		_view.set(at.x - focus[0], at.y - focus[1], at.z - focus[2]).applyMatrix4(this.inverse);
		const r = node.half * Math.sqrt(3) * PC_SCENE;
		const depth = -_view.z;
		if (depth < -r) return false;
		// Distance from the centre to each side plane, along its normal.
		const sideX = (Math.abs(_view.x) - depth * this.tanX) / Math.hypot(1, this.tanX);
		const sideY = (Math.abs(_view.y) - depth * this.tanY) / Math.hypot(1, this.tanY);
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
