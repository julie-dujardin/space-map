/**
 * The light of the stars that do not draw as points, on the sky.
 *
 * The tree draws the stars to a limit. The light of the stars fainter than it
 * is the model's (`model.ts`), the same wherever the catalogue is deep or
 * thin. Each frame that the camera moves, a march through the model and the
 * dust draws the view from the camera into a target at a part of the screen's
 * resolution, and the composite scales it up. So the glow is a
 * function of the camera's pose alone, and it shows the pose of the frame it
 * draws in. At rest a few more passes, each with another fixed jitter and
 * another fixed place in the texel, blend in, and then it does no work.
 *
 * Its cut and its exposure are fixed by the camera's place, never by the drawn
 * limit, the nodes that load or the sky, so the glow holds still while they
 * change.
 *
 * Light that is not starlight (`emission.ts`) is in the march. Inside the solar
 * system the skybox is the sky, and it holds none of it, so a map of the
 * emission alone from the Sun draws over the skybox, and the far H II regions
 * (`regions.ts`) draw from the camera on both sides of the join. So the join
 * does not step by them. The nebulae's sprites and 3D shapes draw past the
 * join only, as the stars do.
 *
 * Past the join the sky from the Sun shares the glow with the march, by the
 * camera's distance from the Sun (`joinShare`): the sky without its bright
 * stars (`starless.ts`), blurred past the parallax of the stars near the join,
 * and the emission map. So the sky does not step where the march and the
 * skybox differ, and the dots alone draw the bright stars. Until that sky
 * loads, and where the export has none, the skybox stands in for it, blurred
 * past the size of its stars.
 *
 * A black hole close by bends rays out of the view, where the screen target
 * holds nothing. While its lens reaches past the view (`lensed`), an all-sky
 * map of the march from the camera's place stands in for those directions.
 * It is made in the frame after the lens first does, and freed in the first
 * that follows a frame where it does not. In each frame that the lens draws,
 * the regions, sprites and shapes draw into a target that it reads too
 * (`held-regions.ts`).
 *
 * A device too slow for its plan while the camera moves steps down at most
 * twice a session (`stepDown`).
 *
 * It needs the GPU nest of the dust, so the `low` tier goes without it.
 */

import { frameThreshold } from '#lib/scene/perf/frame-limit.ts';
import {
	Euler,
	Matrix3,
	Matrix4,
	Vector2,
	Vector4,
	type CubeTexture,
	type PerspectiveCamera,
	type Scene,
	type Texture,
	type WebGLRenderer
} from 'three';
import { GpuLoad, type LoadPhase } from '#lib/scene/dust/gpu-load.ts';
import { FloatTarget, SkyMap, VolumeTextures, type NestTextures } from '#lib/scene/dust/march.ts';
import { treeToNest, type Mat3Rows } from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { passJitter, type StarDust } from '#lib/scene/dust/star-dust.ts';
import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import { GLOW_CUT_MAG } from '#lib/scene/starfield/band.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { ArmsTexture } from './arms';
import { GlowComposite, ViewRays } from './composite';
import { HeldRegions } from './held-regions';
import { EDGE_BAND, lensedGlow } from './lensed';
import { SUN_EXPOSURE, joinShare, placeGain } from './exposure';
import { lookGain, lookYoungGain, outsideness } from './look';
import type { StarlessSky } from './starless';
import { ALL_PARTS, EmissionTextures, type EmissionParts, type EmissionRegions } from './emission';
import {
	fetchGlowMetadata,
	fetchGlowVolume,
	type GlowMetadata,
	type GlowTier,
	type GlowVolume
} from './volume';
import type { CloudBox } from './clouds';
import { CloudTextures } from './cloud-maps';
import type { FarDustEntry } from './far-dust';
import { GlowMarch, subTexel, type MarchView } from './march';
import type { MilkyWayGlow, MilkyWayPoint, NebulaGlow } from './milky-way';
import { GlowRegions, ballSprites, glowBands, type GaussianSet, type Bands } from './regions';
import type { ShapeDraw } from '#lib/scene/nebulae/shapes.ts';

/** How a device draws the glow. */
export interface GlowPlan {
	tier: GlowTier;
	/** The screen target is the view in CSS pixels over this, on each side. */
	divisor: number;
	/** Steps of a ray's first span. */
	steps: number;
	/** Passes that blend in at rest. */
	passes: number;
	/** Edge of the map of the emission alone at the Sun. */
	sunSize: number;
	/** The most Gaussians of the nebulae's 3D shapes drawn at once: their
	 *  detail stops there. */
	shapes: number;
}

/** What the starfield knows of this frame. */
export interface GlowFrame {
	camera: PerspectiveCamera;
	/** Camera, in tree coordinates. */
	at: Vec3;
	/** Tree positions to the scene, column-major, with the scale of the tree. */
	treeToScene: readonly number[];
	treeScale: number;
	/** Past the prefetch distance: nothing loads before it. */
	active: boolean;
	/** The stars can draw: their layer is on and the tree is in. Not their
	 *  share of the sky: `share` fades the glow with them, and a second fade
	 *  on top would dim the sky as the stars take it from the skybox. */
	drawing: boolean;
	/** Share of the sky, with the daylight gain, less the light that the Milky
	 *  Way's point holds (once its node draws). */
	share: number;
	/** Distance (pc) of the camera from the Galactic centre. */
	fromCentrePc: number;
	/** The Milky Way's point while a glow that draws from outside takes its
	 *  light; null otherwise. */
	point: MilkyWayPoint | null;
	/** Share (0 to 1) of the Magellanic Clouds' light that the glow draws.
	 *  The galaxy tree's rows of them draw the rest. */
	clouds: number;
	/** Share of the sky that the skybox holds, with the daylight gain. */
	skybox: number;
	/** Height of the view in CSS pixels. */
	heightPx: number;
	/** The skybox's layer is on. */
	skyboxLayer: boolean;
	nowMs: number;
	dtMs: number;
}

const FADE_MS = 800;
/** The Sun, on nest axes: the map of the emission alone is made there. */
const SUN: Vec3 = [0, 0, 0];
/** Steps of the map at the Sun on every tier, so the join holds on each. */
const SUN_STEPS = 48;
/** Texels on a face of the sky's cube as the glow reads it: 0.35 degrees
 *  each, wider than the parallax of the bright stars near the join. */
const SKYBOX_FACE_TEXELS = 256;
/** Edge of the all-sky map for a hole's lens, times the plan's divisor: a
 *  pass of it marches half the rays of a 1080p screen target's. A divisor of
 *  2 gives 0.35 degrees a texel at most; the lens squeezes the sky out of
 *  view, so it draws smaller than that. */
const AROUND_TEXELS = 1024;
/** Share of the finest cell of the dust that the camera moves before the
 *  all-sky map is marched again from its new place. */
const AROUND_SHIFT_CELLS = 0.1;
/** Share of the march past which the label says the view is model: the label
 *  needs 0.25 of the glow, and the march's glow is all model. */
const LABEL_JOIN_SHARE = 0.25;

/** The skybox as the glow reads it past the join. */
export interface SkyboxSource {
	texture: CubeTexture;
	/** `scene.backgroundRotation`. */
	rotation: Euler;
	/** Texels on a face of the cube's first level. */
	faceTexels: number;
}

const _euler = new Euler();
const _matrix = new Matrix4();
const _camera = new Matrix3();
const _shapeFrame = new Matrix3();
/** Three's cube background flips x (`flipEnvMap`). */
const FLIP_X = new Matrix3().set(-1, 0, 0, 0, 1, 0, 0, 0, 1);

/** The pose a screen target was marched for: the camera on nest axes, the view
 *  to nest axes and the lens. */
const POSE_LENGTH = 3 + 9 + 4;
/**
 * A move of the camera under this share of the finest cell of the dust, or a
 * change of its axes or lens under `POSE_TURN`, is no new pose. The march cannot
 * show it, and with the focus on a body the camera moves with time and its axes
 * by rounding: the target would start again at pass 0 in each frame and never
 * settle, and a frame that happened to round the same would blend in a pass.
 */
const POSE_SHIFT_CELLS = 1e-4;
/** Radians: far under a texel of any target. */
const POSE_TURN = 1e-7;

/** The median frame (ms) after a march of a new pose over which a device is
 *  too slow for its plan. */
const SLOW_FRAME_MS = 25;
/** Frames after a march of a new pose that one step of the plan is judged on. */
const JUDGED_FRAMES = 30;
/** Steps down from a tier's plan: a coarser target, then fewer steps too. */
const LAST_RUNG = 2;

/**
 * The plan on a device that was too slow for it `rung` times. Each step cuts
 * the cost of a moving frame's march by about half or more. A step is never
 * taken back in a session, so a flight never goes back and forth between two
 * pictures of one pose.
 */
export function stepDown(plan: GlowPlan, rung: number): GlowPlan {
	if (rung <= 0) return plan;
	return {
		...plan,
		divisor: plan.divisor * 2,
		steps: rung >= 2 ? Math.max(Math.round(plan.steps / 2), 8) : plan.steps,
		shapes: Math.round(plan.shapes / 2 ** rung)
	};
}

export class GlowSky implements MilkyWayGlow {
	readonly outside = 0;
	/** Another glow draws in the same frames. Their length is not this
	 *  glow's cost, so they judge no plan. */
	shared = false;
	private enabled = true;
	/** The tier's plan, and the plan that draws: the tier's, stepped down on a
	 *  slow device. */
	private tierPlan: GlowPlan | null;
	private plan: GlowPlan | null;
	/** Steps down from the tier's plan, and the frames that judge the next. */
	private rung = 0;
	private readonly judged = new Float64Array(JUDGED_FRAMES);
	private judgedCount = 0;
	private judging = true;
	/** The last frame marched a new pose: this frame's length is its cost. */
	private marchedPose = false;
	private readonly load: GpuLoad<GlowMetadata, GlowVolume>;
	private model: VolumeTextures | null = null;
	private emission: EmissionTextures | null = null;
	private regionRows: EmissionRegions | null = null;
	/** Boxes of the Magellanic Clouds, where the march takes steps of its own. */
	private clouds: CloudBox[] = [];
	/** The Clouds' maps on the GPU, format 3. */
	private cloudMaps: CloudTextures | null = null;
	/** The parts of the emission that draw: all of them, but in the gates. */
	private parts: EmissionParts = ALL_PARTS;
	/** The emission alone from the Sun, over the skybox, and its passes. */
	private sunEmission: SkyMap | null = null;
	private sunPass = 0;
	private inside: GlowComposite | null = null;
	private regions: GlowRegions | null = null;
	/** The nebulae's sprites, on tree axes, and their bands; null bands are the glow's. */
	private nebulaSprites: { set: GaussianSet; bands: Bands | null } | null = null;
	private nebulae: GlowRegions | null = null;
	private nebulaeStale = false;
	/** The nebulae's 3D shapes, and their meshes by key. */
	private shapeDraws: readonly ShapeDraw[] = [];
	private readonly shapes = new Map<string, { mesh: GlowRegions; draw: ShapeDraw }>();
	private insideFade = new SwitchFade(false, FADE_MS);
	private far: { textures: VolumeTextures; entry: FarDustEntry } | null = null;
	/** The dust's nest that the march reads. */
	private nest: NestTextures | null = null;
	private march: GlowMarch | null = null;
	/** This frame's rays from the camera, and the target they fill. */
	private rays: ViewRays | null = null;
	private view: MarchView | null = null;
	private readonly lens: [number, number, number, number] = [0, 0, 0, 0];
	private readonly offset: [number, number] = [0, 0];
	private screen: FloatTarget | null = null;
	/** The pose of the screen target, and its passes. No pose: it holds none. */
	private readonly pose = new Float64Array(POSE_LENGTH);
	/** The place the pose was marched from, on nest axes. */
	private readonly origin: Vec3 = [0, 0, 0];
	/** Least move (pc) of the camera that is a new pose. */
	private poseShift = 0;
	private posed = false;
	private pass = 0;
	/** The march from the camera shows this frame. */
	private marching = false;
	/** The glow's share in the last frame. */
	private share = 0;
	private composite: GlowComposite | null = null;
	/** The regions, sprites and shapes while a hole's lens draws them. */
	private held: HeldRegions | null = null;
	/** This frame's camera. */
	private camera: PerspectiveCamera | null = null;
	/** A hole's lens reached past the view since the last update. */
	private lensAsked = false;
	/** What the lens draws, for the composite that is built and a map of `size`. */
	private lensedSky: { sky: DrawnSky; size: number } | null = null;
	/** The march in every direction about `aroundOrigin`, its passes, and the
	 *  texture as the lensed sky reads it: none until the first pass. */
	private around: SkyMap | null = null;
	private aroundPass = 0;
	private readonly aroundOrigin: Vec3 = [0, 0, 0];
	private readonly aroundMap = { value: null as Texture | null };
	/** Least move (pc) of the camera that marches the map again. */
	private aroundShift = 0;
	/** No all-sky map on this device: its target or its program failed. */
	private aroundFailed = false;
	/** The sky from the Sun past the join, and its rays: view to the cube's axes. */
	private cube: GlowComposite | null = null;
	private cubeShown = false;
	private readonly cubeRays = { axes: new Matrix3(), lens: new Vector4() };
	/** Gain by the camera's place, this frame. */
	private placeGain = 1;
	/** How the nebulae drew in the last frame; null for not at all. */
	private nebulaDraw: NebulaGlow | null = null;
	private arms: ArmsTexture | null = null;
	private fade = new SwitchFade(false, FADE_MS);
	private readonly sceneToTree = new Matrix4();
	/** Tree axes to nest axes, and the rows it comes from. */
	private readonly treeToNest = new Matrix3();
	private rotation: Mat3Rows | null = null;
	private readonly buffer = new Vector2();
	/** The camera on nest axes, this frame. */
	private at: Vec3 = [0, 0, 0];
	/** The nest the emission was made through was checked against the one that
	 *  draws, once a session. */
	private inputsChecked = false;
	private passesMarched = 0;
	/** For the gates: the passes at rest stop after this many. */
	private passLimit = Infinity;
	private poses = 0;

	constructor(
		private readonly renderer: WebGLRenderer,
		private readonly scene: Scene,
		plan: GlowPlan | null,
		private readonly dust: StarDust,
		private readonly onChange: () => void,
		private readonly skybox: () => SkyboxSource | null = () => null,
		private readonly starless: StarlessSky | null = null
	) {
		this.tierPlan = this.plan = plan;
		this.load = new GpuLoad(
			renderer,
			'glow',
			'the model',
			{
				metadata: fetchGlowMetadata,
				received: (meta, volume) => this.received(meta, volume),
				release: (live) => this.release(live),
				reset: () => this.reset()
			},
			onChange
		);
	}

	/** The tier changed. A slow device keeps its steps down. */
	setPlan(plan: GlowPlan | null): void {
		this.tierPlan = plan;
		this.usePlan(plan && stepDown(plan, this.rung));
	}

	/** On the same tier the data stays, and only what is built on it is made
	 *  again. A new divisor needs only a new target, which the next march makes. */
	private usePlan(plan: GlowPlan | null): void {
		const old = this.plan;
		this.plan = plan;
		const built =
			plan?.steps === old?.steps && plan?.passes === old?.passes && plan?.sunSize === old?.sunSize;
		if (plan?.tier === old?.tier && built) return;
		if (plan?.tier !== old?.tier || this.renderer.getContext().isContextLost()) {
			this.load.restart(true);
		} else if (this.load.phase === 'ready') {
			this.rebuild();
		}
	}

	/** No target holds a pose, for a load or a build that starts again. */
	private reset(): void {
		this.posed = false;
		this.pass = 0;
		this.sunPass = 0;
		this.aroundPass = 0;
		this.lensAsked = false;
	}

	/** Free the GPU objects. A lost context took them already. */
	private release(live: boolean): void {
		this.releaseBuild(live);
		if (live) {
			this.model?.dispose();
			this.far?.textures.dispose();
			this.emission?.dispose();
			this.arms?.dispose();
			this.cloudMaps?.dispose();
		}
		this.cloudMaps = null;
		this.arms = null;
		this.model = null;
		this.far = null;
		this.emission = null;
		this.regionRows = null;
		this.clouds = [];
	}

	/** Free what the build made on the data. */
	private releaseBuild(live: boolean): void {
		if (live) {
			this.screen?.dispose();
			this.march?.dispose();
			this.sunEmission?.dispose();
			this.around?.dispose();
		}
		this.around = this.lensedSky = this.aroundMap.value = null;
		this.composite?.dispose();
		this.held?.dispose();
		this.held = null;
		this.cube?.dispose();
		this.cubeShown = false;
		this.inside?.dispose();
		this.regions?.dispose();
		this.nebulae?.dispose();
		this.nebulaeStale = true;
		for (const { mesh } of this.shapes.values()) mesh.dispose();
		this.shapes.clear();
		this.screen = null;
		this.march = this.nest = this.composite = this.cube = this.rays = this.view = null;
		this.sunEmission = this.inside = this.regions = this.nebulae = null;
	}

	/** Build the march, the targets and the composites again on the data as it
	 *  is. The data does not depend on the dust's nest or on the plan's shape. */
	private rebuild(): void {
		this.releaseBuild(true);
		this.reset();
		this.load.phase = 'uploading';
		this.onChange();
	}

	/** For the gate scripts and the phone page: a comparison with no glow, from
	 *  the next frame. */
	setEnabled(on: boolean): void {
		this.enabled = on;
		this.fade = new SwitchFade(on && this.fade.share > 0, FADE_MS);
		this.insideFade = new SwitchFade(on && this.insideFade.share > 0, FADE_MS);
		this.onChange();
	}

	/** For the gate scripts: march no more than `passes` passes of a pose, so
	 *  pass 0 alone can be read at rest. The pose is marched again. */
	limitPasses(passes: number): void {
		this.passLimit = passes;
		this.posed = false;
		this.onChange();
	}

	/** For the gate scripts: the parts of the emission that draw. The march is
	 *  built again on the data as it is. With none, the glow draws as on a host
	 *  with no emission. */
	setEmission(parts: EmissionParts): void {
		this.parts = { ...parts };
		if (this.load.phase === 'ready') this.rebuild();
		else this.onChange();
	}

	/** A throw here makes the load try again. So the fields change only once
	 *  every texture is made, and a throw frees what it made. */
	private received(meta: GlowMetadata, volume: GlowVolume): LoadPhase {
		const { model, far, emission, arms, cloudMaps } = volume;
		const made: { dispose(): void }[] = [];
		const keep = <T extends { dispose(): void }>(textures: T): T => {
			made.push(textures);
			return textures;
		};
		try {
			const boxes = keep(new VolumeTextures(this.renderer, [model.inner, model.outer], 'r16f'));
			const lines =
				emission && meta.emission
					? keep(new EmissionTextures(this.renderer, emission, meta.emission))
					: null;
			const farDust = far
				? {
						textures: keep(
							new VolumeTextures(this.renderer, [{ size: far.size, data: far.codes }], 'r8')
						),
						entry: far.entry
					}
				: null;
			const maps = cloudMaps.length ? keep(new CloudTextures(this.renderer, cloudMaps)) : null;
			this.arms = arms ? keep(new ArmsTexture(this.renderer, arms)) : null;
			this.cloudMaps = maps;
			this.emission = lines;
			this.regionRows = emission?.regions ?? null;
			this.clouds = volume.clouds;
			this.model = boxes;
			this.far = farDust;
		} catch (err) {
			for (const textures of made) textures.dispose();
			throw err;
		}
		return 'uploading';
	}

	/** The model, then the far dust, the emission and the Clouds, a few slices a frame. */
	private uploads(volumes: ({ uploaded: boolean; step(): void } | null | undefined)[]) {
		const all = volumes.filter((v): v is { uploaded: boolean; step(): void } => !!v);
		return {
			get uploaded() {
				return all.every((v) => v.uploaded);
			},
			step() {
				all.find((v) => !v.uploaded)?.step();
			}
		};
	}

	private build(
		nest: NestTextures,
		model: VolumeTextures,
		plan: GlowPlan,
		meta: GlowMetadata,
		rotation: Mat3Rows
	): void {
		const { renderer, scene, emission, parts } = this;
		this.march = new GlowMarch(
			renderer,
			nest,
			model,
			this.far,
			meta,
			{ screen: plan.steps, sky: SUN_STEPS },
			plan.sunSize,
			plan.tier,
			emission && meta.emission ? { meta: meta.emission, textures: emission, parts } : null,
			this.clouds,
			this.arms,
			this.cloudMaps
		);
		const [a, b, c] = rotation;
		const axes = new Matrix3().set(a[0], b[0], c[0], a[1], b[1], c[1], a[2], b[2], c[2]);
		this.rays = new ViewRays(axes);
		this.view = { axes: this.rays.axes.elements, lens: this.lens, offset: this.offset };
		this.composite = new GlowComposite(scene, { kind: 'screen' }, this.rays);
		this.held = new HeldRegions(renderer, scene);
		this.cubeRays.lens = this.rays.lens;
		this.cube = new GlowComposite(scene, { kind: 'cube' }, this.cubeRays);
		if (this.march.emissionAlone) {
			this.sunEmission = new SkyMap(renderer, plan.sunSize);
			this.inside = new GlowComposite(scene, { kind: 'sky', size: plan.sunSize }, this.rays);
		}
		if (meta.emission && this.regionRows && parts.regions) {
			this.regions = new GlowRegions(
				scene,
				ballSprites(this.regionRows),
				glowBands(meta.emission),
				this.rays
			);
		}
		const cells = nest.levels.flatMap(({ half, size }) => half.map((h, i) => (2 * h) / size[i]));
		this.poseShift = POSE_SHIFT_CELLS * Math.min(...cells);
		this.aroundShift = AROUND_SHIFT_CELLS * Math.min(...cells);
		this.nest = nest;
	}

	/** The export made the emission through a nest. Another still draws: a
	 *  Milky Way a little stale is better than none. */
	private checkInputs(meta: GlowMetadata): void {
		if (this.inputsChecked) return;
		this.inputsChecked = true;
		const nest = this.dust.token;
		if (meta.inputs.dust === nest) return;
		console.warn(`[glow] the glow is of nest ${meta.inputs.dust}; this page draws nest ${nest}`);
	}

	/** Per drawn frame, after the dust has updated and the camera has its pose. */
	update(frame: GlowFrame): void {
		if (this.marchedPose && !this.shared) this.judge(frame.dtMs);
		this.marchedPose = false;
		const { load, plan, model } = this;
		const nest = this.dust.marchNest;
		if (this.nest && this.nest !== nest) this.rebuild();
		if (load.phase === 'idle' && frame.active && plan && nest) {
			load.start((meta) => fetchGlowVolume(meta, plan.tier));
		}
		const { meta } = load;
		const rotation = this.dust.frame?.rotation_to_icrs;
		if (load.phase === 'uploading' && model && nest && plan && meta && rotation) {
			this.checkInputs(meta);
			load.upload(
				this.uploads([model, this.far?.textures, this.emission, this.cloudMaps]),
				() => this.build(nest, model, plan, meta, rotation),
				noGlow
			);
		}
		if (load.phase !== 'ready' || !rotation || !plan || !meta) return;
		this.at = treeToNest(rotation, frame.at);
		this.setTreeToNest(rotation);
		if (this.nebulaeStale) this.placeNebulae(meta);
		this.placeShapes();
		this.placeGain = placeGain(this.at, meta.model.centre_pc);
		this.setSceneToTree(frame);
		this.camera = frame.camera;
		this.rays?.set(frame.camera, this.sceneToTree);
		if (this.enabled) this.marchSun(plan);
		this.fade.step(this.enabled && frame.drawing, frame.dtMs);
		const share = this.fade.share * frame.share;
		this.share = share;
		this.marching = share * joinShare(Math.hypot(...this.at)) > 0;
		if (this.marching) this.marchScreen(plan);
		this.marchAround(plan);
		this.draw(frame, share);
	}

	/**
	 * The glow that the composite shows, for the lens of a black hole, or null
	 * while the march does not draw all of the sky: the lensed sky draws over
	 * the sky from the Sun too. Asked after `update`, in each frame that the
	 * lens draws. `past`: how far (rad) the lens reaches past the view's edge
	 * for the sky (`skyPastView`). Past the band where the view's edge stands
	 * in, the next update marches the all-sky map.
	 */
	lensed(past: number): DrawnSky | null {
		const { composite, rays, plan, held, camera } = this;
		if (!composite || !rays || !plan || !held || !camera || !this.screen || !this.marching) {
			return null;
		}
		if (joinShare(Math.hypot(...this.at)) < 1) return null;
		this.lensAsked = past > EDGE_BAND * Math.min(rays.lens.x, rays.lens.y);
		const size = Math.round(AROUND_TEXELS / plan.divisor);
		if (this.lensedSky?.size !== size) {
			const around = { map: this.aroundMap, size, axes: rays.axes };
			const sky = lensedGlow(composite.uniforms, around, null, held.map);
			this.lensedSky = { sky, size };
		}
		const sets = [this.regions, this.nebulae, ...[...this.shapes.values()].map((s) => s.mesh)];
		held.hold(
			sets.filter((set) => set !== null),
			camera
		);
		return this.lensedSky.sky;
	}

	/**
	 * The all-sky map for a lens that reached past the view: its first pass
	 * in the update after it does, then one a frame at rest. Else it is freed.
	 */
	private marchAround(plan: GlowPlan): void {
		const asked = this.lensAsked;
		this.lensAsked = false;
		const { march, at, aroundOrigin: origin } = this;
		const size = Math.round(AROUND_TEXELS / plan.divisor);
		const wanted = asked && this.marching && !this.aroundFailed;
		if (!wanted || this.around?.size !== size) {
			this.around?.dispose();
			this.around = this.aroundMap.value = null;
		}
		if (!wanted || !march) return;
		const moved = Math.hypot(at[0] - origin[0], at[1] - origin[1], at[2] - origin[2]);
		if (!this.around || moved > this.aroundShift) this.aroundPass = 0;
		if (this.aroundPass >= Math.min(plan.passes, this.passLimit)) return;
		// A later pass waits for a frame with no new pose to march.
		if (this.aroundPass > 0 && this.marchedPose) return;
		const pass = this.aroundPass++;
		if (pass === 0) origin.splice(0, 3, ...at);
		try {
			this.around ??= new SkyMap(this.renderer, size);
			march.young = lookYoungGain(origin)[0] - 1;
			march.runAround(
				this.around,
				origin,
				GLOW_CUT_MAG,
				passJitter(pass, plan.passes),
				1 / (pass + 1)
			);
		} catch (err) {
			this.around?.dispose();
			this.around = this.aroundMap.value = null;
			// A lost context is no fault of the device: the restore builds again.
			if (this.renderer.getContext().isContextLost()) return;
			console.warn('[glow] no all-sky map for a lens on this device:', err);
			this.aroundFailed = true;
			return;
		}
		this.aroundMap.value = this.around.external;
		// Its cost is not the plan's.
		this.marchedPose = false;
	}

	/** The nebulae's sprites, on tree axes, and the bands that light them (null
	 *  for the glow's own); null for none. */
	setNebulae(sprites: { set: GaussianSet; bands: Bands | null } | null): void {
		this.nebulaSprites = sprites;
		this.nebulaeStale = true;
	}

	/** The nebulae's 3D shapes to draw from now on. */
	setShapes(draws: readonly ShapeDraw[]): void {
		this.shapeDraws = draws;
	}

	/** Hand the nebulae's sprites to their mesh. */
	private placeNebulae(meta: GlowMetadata): void {
		const sprites = this.nebulaSprites;
		if (!this.rays || !meta.emission) return;
		this.nebulaeStale = false;
		if (!sprites || sprites.set.at.length === 0 || !this.parts.regions) {
			this.nebulae?.dispose();
			this.nebulae = null;
			return;
		}
		const bands = sprites.bands ?? glowBands(meta.emission);
		if (this.nebulae) {
			this.nebulae.set(sprites.set);
			this.nebulae.setBands(bands);
		} else {
			this.nebulae = new GlowRegions(this.scene, sprites.set, bands, this.rays, 'glow-nebulae');
		}
		this.nebulae.place(this.treeToNest, [0, 0, 0]);
	}

	/** A mesh for each shape, made, changed and dropped as the list changes. */
	private placeShapes(): void {
		const keep = new Set<string>();
		for (const draw of this.parts.regions && this.rays ? this.shapeDraws : []) {
			keep.add(draw.key);
			const held = this.shapes.get(draw.key);
			if (!held) {
				const mesh = new GlowRegions(this.scene, draw.set, draw.bands, this.rays!, 'glow-shape');
				this.shapes.set(draw.key, { mesh, draw });
				continue;
			}
			if (held.draw.set !== draw.set) held.mesh.set(draw.set);
			if (held.draw.bands !== draw.bands) held.mesh.setBands(draw.bands);
			held.draw = draw;
		}
		for (const [key, { mesh }] of this.shapes) {
			if (keep.has(key)) continue;
			mesh.dispose();
			this.shapes.delete(key);
		}
	}

	private setTreeToNest(rotation: Mat3Rows): void {
		if (rotation === this.rotation) return;
		this.rotation = rotation;
		const [a, b, c] = rotation;
		this.treeToNest.set(a[0], b[0], c[0], a[1], b[1], c[1], a[2], b[2], c[2]);
	}

	/** The rotation only: the transpose of tree to scene. */
	private setSceneToTree(frame: GlowFrame): void {
		const e = frame.treeToScene;
		const k = 1 / frame.treeScale;
		this.sceneToTree.set(
			e[0] * k,
			e[1] * k,
			e[2] * k,
			0,
			e[4] * k,
			e[5] * k,
			e[6] * k,
			0,
			e[8] * k,
			e[9] * k,
			e[10] * k,
			0,
			0,
			0,
			0,
			1
		);
	}

	/** One pass a frame of the map of the emission alone at the Sun, once. */
	private marchSun(plan: GlowPlan): void {
		const { march, sunEmission } = this;
		if (!march || !sunEmission || this.sunPass >= plan.passes) return;
		const pass = this.sunPass++;
		march.run(sunEmission, SUN, GLOW_CUT_MAG, passJitter(pass, plan.passes), 1 / (pass + 1), null);
	}

	/**
	 * March this frame's pose into the screen target. A new pose starts again
	 * from the first pass; the same pose blends in the next, until the last.
	 * The target is sized from CSS pixels, so its cost does not grow with the
	 * pixel ratio.
	 */
	private marchScreen(plan: GlowPlan): void {
		const { march, rays, view } = this;
		if (!march || !rays || !view) return;
		const size = this.renderer.getSize(this.buffer);
		const width = Math.max(Math.ceil(size.x / plan.divisor), 1);
		const height = Math.max(Math.ceil(size.y / plan.divisor), 1);
		if (this.screen?.width !== width || this.screen.height !== height) {
			this.screen?.dispose();
			this.screen = null;
			this.posed = false;
			try {
				this.screen = new FloatTarget(this.renderer, width, height);
			} catch (err) {
				this.load.fail(err, noGlow);
				return;
			}
		}
		if (!this.samePose(rays)) this.pass = 0;
		if (this.pass >= Math.min(plan.passes, this.passLimit)) return;
		const pass = this.pass++;
		rays.lens.toArray(this.lens);
		subTexel(pass, plan.passes, this.offset);
		const jitter = passJitter(pass, plan.passes);
		march.young = lookYoungGain(this.origin)[0] - 1;
		march.run(this.screen, this.origin, GLOW_CUT_MAG, jitter, 1 / (pass + 1), view);
		this.passesMarched++;
		this.marchedPose = pass === 0;
	}

	/** Whether the target holds this pose. If not, it takes it, from this place. */
	private samePose(rays: ViewRays): boolean {
		const { pose, at } = this;
		const axes = rays.axes.elements;
		const { x, y, z, w } = rays.lens;
		let same =
			this.posed &&
			Math.hypot(at[0] - pose[0], at[1] - pose[1], at[2] - pose[2]) <= this.poseShift &&
			Math.abs(x - pose[12]) <= POSE_TURN &&
			Math.abs(y - pose[13]) <= POSE_TURN &&
			Math.abs(z - pose[14]) <= POSE_TURN &&
			Math.abs(w - pose[15]) <= POSE_TURN;
		for (let i = 0; same && i < 9; i++) same = Math.abs(axes[i] - pose[3 + i]) <= POSE_TURN;
		if (same) return true;
		pose.set(at);
		pose.set(axes, 3);
		pose[12] = x;
		pose[13] = y;
		pose[14] = z;
		pose[15] = w;
		this.origin[0] = at[0];
		this.origin[1] = at[1];
		this.origin[2] = at[2];
		this.posed = true;
		this.poses++;
		return false;
	}

	/**
	 * Note the length of a frame after a march of a new pose. A device whose
	 * median is over the budget takes the next step down, and is judged again;
	 * one under it keeps its plan for the session.
	 */
	private judge(frameMs: number): void {
		if (!this.judging || frameMs <= 0) return;
		this.judged[this.judgedCount++] = frameMs;
		if (this.judgedCount < JUDGED_FRAMES) return;
		this.judgedCount = 0;
		const median = [...this.judged].sort((a, b) => a - b)[JUDGED_FRAMES >> 1];
		if (median <= frameThreshold(SLOW_FRAME_MS, 1.2) || this.rung >= LAST_RUNG) {
			this.judging = false;
			return;
		}
		this.rung++;
		console.warn(`[glow] moving frames take ${median.toFixed(1)} ms: step ${this.rung} down`);
		if (this.tierPlan) this.usePlan(stepDown(this.tierPlan, this.rung));
	}

	private draw(frame: GlowFrame, share: number): void {
		const { composite, screen } = this;
		if (!composite) return;
		this.held?.begin();
		const join = joinShare(Math.hypot(...this.at));
		// The sky inside the solar system: the emission alone once its map is made.
		const plan = this.plan;
		const sunDone = !!plan && this.sunPass >= plan.passes;
		const insideReady = this.sunEmission ? sunDone : this.regions !== null;
		this.insideFade.step(this.enabled && insideReady, frame.dtMs);
		const inside = this.insideFade.share * frame.skybox;
		const columns = this.dust.columns ?? null;
		const exposure = SUN_EXPOSURE * this.placeGain;
		const marched = share * join;
		composite.setLook(outsideness(this.at), lookGain(this.at));
		if (marched > 0 && screen) composite.show(screen.external, exposure, marched);
		else composite.hide();
		// The sky from the Sun past the join, at the place's gain as the march.
		// The starless sky is asked for only here, so it loads at the join.
		const wanted = frame.skyboxLayer ? share * (1 - join) : 0;
		const sky = wanted > 0 ? this.skybox() : null;
		const fromSun = sky ? wanted : 0;
		const starless = sky ? (this.starless?.get() ?? null) : null;
		this.cubeShown = !!(this.cube && sky);
		if (this.cube && sky) {
			this.setCubeRays(frame.camera, sky);
			const texels: number = starless ? starless.userData.faceTexels : sky.faceTexels;
			const lod = Math.max(Math.log2(texels / SKYBOX_FACE_TEXELS), 0);
			this.cube.show(starless ?? sky.texture, this.placeGain, fromSun, lod);
		} else this.cube?.hide();
		const sun = this.sunEmission?.external;
		const emission = inside + this.insideFade.share * fromSun;
		if (this.inside && sun && emission > 0) this.inside.show(sun, exposure, emission);
		else this.inside?.hide();
		// The far regions are in the sky on both sides of the join.
		const regions = share + inside;
		if (this.regions && this.rays && columns && regions > 0) {
			const pixel = (2 * this.rays.lens.y) / Math.max(frame.heightPx, 1);
			this.regions.show(this.at, columns, exposure * lookGain(this.at), regions, pixel);
		} else this.regions?.hide();
		// The nebulae draw out of the solar system only, with the stars.
		const pixel = this.rays ? (2 * this.rays.lens.y) / Math.max(frame.heightPx, 1) : 0;
		const gain = exposure * lookGain(this.at);
		const drawn = !!(this.rays && columns && this.parts.regions) && share > 0;
		this.nebulaDraw = drawn ? { gain, shapes: this.plan?.shapes ?? 0, dust: this.dust } : null;
		if (this.nebulae && drawn) {
			this.nebulae.show(this.at, columns!, gain, share, pixel);
		} else this.nebulae?.hide();
		for (const { mesh, draw } of this.shapes.values()) {
			if (!drawn || draw.share <= 0) {
				mesh.hide();
				continue;
			}
			mesh.place(
				_shapeFrame.multiplyMatrices(this.treeToNest, draw.frame),
				treeToNest(this.rotation!, draw.origin)
			);
			// The shape's share scales its light before the curve, as the sprite's.
			mesh.show(this.at, columns!, gain * draw.share, share, pixel);
		}
	}

	/** View to the cube's axes, as three draws the skybox. */
	private setCubeRays(camera: PerspectiveCamera, sky: SkyboxSource): void {
		const r = sky.rotation;
		_euler.set(-r.x, r.y, r.z, r.order);
		_camera.setFromMatrix4(camera.matrixWorld);
		this.cubeRays.axes.setFromMatrix4(_matrix.makeRotationFromEuler(_euler));
		this.cubeRays.axes.multiply(FLIP_X).multiply(_camera);
	}

	nebulaGlow(): NebulaGlow | null {
		return this.load.phase === 'ready' ? this.nebulaDraw : null;
	}

	/** The Clouds' maps for the stars' dust, once they draw. */
	get cloudDust(): CloudTextures | null {
		return this.load.phase === 'ready' ? this.cloudMaps : null;
	}

	/** The sky from the Sun draws in the glow, so the UI credits it. */
	get skyFromSun(): boolean {
		return this.cubeShown;
	}

	/** Model light holds a visible share of the glow that shows, so the UI must
	 *  say the view is model. */
	get modelInView(): boolean {
		return (
			this.load.phase === 'ready' &&
			this.share > 0 &&
			joinShare(Math.hypot(...this.at)) >= LABEL_JOIN_SHARE
		);
	}

	/**
	 * The gain by place (`placeGain`) with the camera at `at` (tree axes, pc),
	 * for the dots. Null where no glow can draw: then the dots hold all the
	 * catalogue's light. 1 until the model's centre and the nest's axes are
	 * in: the dots then draw to the glow's cut, the least they draw to, so the
	 * walk fetches no box too early.
	 */
	dotsGain(at: Vec3): number | null {
		if (!this.tierPlan || this.load.phase === 'none') return null;
		const rotation = this.dust.frame?.rotation_to_icrs;
		const { meta } = this.load;
		if (!rotation || !meta) return 1;
		return placeGain(treeToNest(rotation, at), meta.model.centre_pc);
	}

	/** True while a frame would change what draws. */
	busy(): boolean {
		if (this.load.phase === 'uploading') return this.dust.marchNest !== null;
		if (this.load.phase !== 'ready' || !this.plan) return false;
		if (this.fade.fading || this.insideFade.fading || this.starless?.loading) return true;
		if (this.enabled && this.sunEmission && this.sunPass < this.plan.passes) return true;
		const passes = Math.min(this.plan.passes, this.passLimit);
		// The next update marches a pass of the all-sky map, or frees it.
		const { around, lensAsked } = this;
		if (around ? !lensAsked || this.aroundPass < passes : lensAsked && !this.aroundFailed) {
			return true;
		}
		// The passes at rest blend in, one a frame, while the march shows.
		return this.marching && this.posed && this.pass < passes;
	}

	/** For the gates and the bench. */
	stats() {
		return {
			phase: this.load.phase,
			plan: this.plan,
			rung: this.rung,
			judging: this.judging,
			passes: this.passesMarched,
			poses: this.poses,
			pass: this.pass,
			target: this.screen ? [this.screen.width, this.screen.height] : null,
			around: this.around ? { size: this.around.size, pass: this.aroundPass } : null,
			origin: this.posed ? [...this.origin] : null,
			poseShift: this.poseShift,
			cut: GLOW_CUT_MAG,
			model: this.load.meta?.model ? true : false,
			clouds: this.clouds,
			cloudMaps:
				this.cloudMaps?.clouds.map(({ name, size, foreground }) => ({ name, size, foreground })) ??
				null,
			modelInView: this.modelInView,
			placeGain: this.placeGain,
			joinShare: joinShare(Math.hypot(...this.at)),
			exposure: SUN_EXPOSURE * this.placeGain,
			share: this.fade.share,
			emission: this.load.meta?.emission
				? {
						parts: this.parts,
						sunMap: !!this.plan && this.sunPass >= this.plan.passes,
						insideShare: this.insideFade.share,
						regions: this.regions ? (this.regionRows?.light.length ?? 0) : 0
					}
				: null,
			busy: this.busy()
		};
	}

	dispose(): void {
		this.load.dispose();
		this.starless?.dispose();
	}
}

/** A throw of the glow's GPU objects would repeat on every frame. */
function noGlow(err: unknown): LoadPhase {
	console.warn('[glow] no glow on this device:', err);
	return 'none';
}
