/**
 * The light Galaxy in the scene, in place of the volume glow (`glow-sky.ts`)
 * where a device cannot hold that one's volumes, or by the debug switch.
 *
 * It keeps the volume glow's rules: the picture depends on the camera's pose
 * alone, its exposure on the camera's place alone (`placeGain`), and inside
 * the join the sky from the Sun shares the glow with the march by distance
 * (`joinShare`). It reads no catalogue grid: all of its
 * light is model light, so stars the dots draw count twice. Their share of
 * the sky is small past the Sun's neighbourhood, where the march takes over.
 */

import { Euler, Matrix3, Matrix4, Vector2, type Scene, type WebGLRenderer } from 'three';
import { GpuLoad, type LoadPhase } from '$lib/scene/dust/gpu-load';
import { treeToNest, type Mat3Rows } from '$lib/scene/dust/nest';
import type { Vec3 } from '$lib/scene/dust/octahedral';
import { SwitchFade } from '$lib/scene/visibility/switch-fade';
import { GlowComposite, ViewRays } from '$lib/scene/glow/composite';
import { SUN_EXPOSURE, joinShare, placeGain } from '$lib/scene/glow/exposure';
import type { GlowFrame, SkyboxSource } from '$lib/scene/glow/glow-sky';
import type { MilkyWayGlow } from '$lib/scene/glow/milky-way';
import type { StarlessSky } from '$lib/scene/glow/starless';
import {
	disposeLiteMaps,
	fetchLiteMaps,
	fetchLiteMetadata,
	type LiteMaps,
	type LiteMetadata,
	type LiteSize
} from './data';
import { DEFAULT_TUNING, LiteGalaxy, type LitePlan, type LiteTuning } from './lite-galaxy';

export interface LiteSkyPlan extends LitePlan {
	size: LiteSize;
}

/** Saturation of the look, fully outside; inside it is 1. */
export const LOOK_SATURATION = 1.6;
/** The asinh curve's softening in the look. */
export const LOOK_SOFTEN = 10;

/**
 * How far outside the disc the camera is, 0 to 1: by height above the plane,
 * or by distance from the Galactic centre past the disc's edge. Inside the
 * disc the glow keeps the volume glow's exposure and colour, so the join with
 * the skybox holds and the band from inside reads as a band. Outside, the
 * look lifts the Galaxy as a processed photograph would. Like `placeGain`, it
 * follows the camera's place alone.
 */
export function outsideness(at: Vec3): number {
	return Math.max(aboveness(at), smooth(radiusFromCentre(at), OUTSIDE_RADIUS_PC));
}

/** As `outsideness`, by height above the plane alone: seen edge-on, the
 *  young layer lies inside the dust lane, and lifting it would draw a bright
 *  line where the lane is dark. */
export function aboveness(at: Vec3): number {
	return smooth(Math.abs(at[2] - CENTRE[2]), OUTSIDE_HEIGHT_PC);
}

function radiusFromCentre(at: Vec3): number {
	return Math.hypot(at[0] - CENTRE[0], at[1] - CENTRE[1]);
}

function smooth(x: number, [a, b]: [number, number]): number {
	const t = Math.min(Math.max((x - a) / (b - a), 0), 1);
	return t * t * (3 - 2 * t);
}
export const OUTSIDE_HEIGHT_PC: [number, number] = [500, 4_000];
export const OUTSIDE_RADIUS_PC: [number, number] = [15_000, 25_000];
/** Gain (mag) of the look over the volume glow's exposure, fully outside. */
export const LOOK_GAIN_MAG = 3.5;

export function lookGain(at: Vec3): number {
	return 10 ** (0.4 * LOOK_GAIN_MAG * outsideness(at));
}

export function lookSaturation(at: Vec3): number {
	return 1 + (LOOK_SATURATION - 1) * outsideness(at);
}

/** Distances (pc) of the camera from the Sun over which the dust moves from
 *  the nest's to the model's. Near the Sun the nest's clouds are the sky;
 *  from far its spokes from the Sun, where each sightline holds its dust
 *  along one line, would draw a star about the Sun. */
export const MODEL_DUST_PC: [number, number] = [1_000, 4_000];

export function modelDustShare(at: Vec3): number {
	const d = Math.hypot(at[0], at[1], at[2]);
	const t = Math.min(
		Math.max((d - MODEL_DUST_PC[0]) / (MODEL_DUST_PC[1] - MODEL_DUST_PC[0]), 0),
		1
	);
	return t * t * (3 - 2 * t);
}

/** Distances (pc) of the camera from the Sun over which the local volume's
 *  clouds give way to the dust about them. It has no spokes, so it holds
 *  further out than the nest's maps; from far its clouds would stand as a
 *  patch in the model's smooth dust. */
export const VOLUME_DUST_PC: [number, number] = [2_000, 5_000];

export function volumeDustShare(at: Vec3): number {
	const d = Math.hypot(at[0], at[1], at[2]);
	const t = Math.min(
		Math.max((d - VOLUME_DUST_PC[0]) / (VOLUME_DUST_PC[1] - VOLUME_DUST_PC[0]), 0),
		1
	);
	return 1 - t * t * (3 - 2 * t);
}

/** The dust lanes lifted outside, where they draw the spiral. */
export const LOOK_DUST_GAIN = 2;

export function lookDustGain(at: Vec3): number {
	return 1 + (LOOK_DUST_GAIN - 1) * outsideness(at);
}

/** The young arms and H II regions lifted outside, where they draw the
 *  spiral; inside, their thin layer would draw a line along the band. */
export const LOOK_YOUNG_GAIN = 4;
export const LOOK_HII_GAIN = 10;

export function lookYoungGain(at: Vec3): [number, number] {
	const o = aboveness(at);
	return [1 + (LOOK_YOUNG_GAIN - 1) * o, 1 + (LOOK_HII_GAIN - 1) * o];
}

/** The procedural clumps and filaments, when the detail is on. */
export const SCENE_DETAIL = 0.6;

/** The tuning at a place (nest axes, pc). With `photo`, the look rises from
 *  the volume glow's inside the disc, so the join with the skybox holds, to
 *  a processed photograph's outside: an asinh stretch balanced on the disc at
 *  the Sun, more saturated, the spiral's young arms, H II regions and dust
 *  lifted. */
export function lookTuning(at: Vec3, photo: boolean, detail: boolean): LiteTuning {
	const look: Vec3 = photo ? at : [0, 0, 0];
	const [youngGain, hiiGain] = lookYoungGain(look);
	return {
		...DEFAULT_TUNING,
		curve: photo ? outsideness(at) : 0,
		soften: LOOK_SOFTEN,
		saturation: lookSaturation(look),
		dustGain: lookDustGain(look),
		youngGain,
		hiiGain,
		modelDust: modelDustShare(at),
		volumeDust: volumeDustShare(at),
		detail: detail ? SCENE_DETAIL : 0
	};
}

const FADE_MS = 800;
const SKYBOX_FACE_TEXELS = 256;
/** Share of the march past which the label says the view is model. */
const LABEL_JOIN_SHARE = 0.25;
/** The Galactic centre on nest axes (pc), as the model has it. */
const CENTRE: Vec3 = [8277, 0, -21];
/** Three's cube background flips x (`flipEnvMap`). */
const FLIP_X = new Matrix3().set(-1, 0, 0, 0, 1, 0, 0, 0, 1);
const _euler = new Euler();
const _matrix = new Matrix4();
const _camera = new Matrix3();

/** Done before it starts: the maps upload as the galaxy is built. */
const UPLOADED = { uploaded: true, step: () => {} };

export class LiteGalaxySky implements MilkyWayGlow {
	private readonly load: GpuLoad<LiteMetadata, LiteMaps | null>;
	private maps: LiteMaps | null = null;
	private galaxy: LiteGalaxy | null = null;
	private rays: ViewRays | null = null;
	private rotation: Mat3Rows | null = null;
	private cube: GlowComposite | null = null;
	private cubeShown = false;
	private readonly cubeRays = { axes: new Matrix3(), lens: null as unknown as ViewRays['lens'] };
	private readonly fade = new SwitchFade(false, FADE_MS);
	private readonly sceneToTree = new Matrix4();
	private readonly buffer = new Vector2();
	private at: Vec3 = [0, 0, 0];
	private gain = 1;
	private detail = true;
	private photo = true;
	/** Exposure over the look's own, for the debug hooks. */
	calibration = 1;

	constructor(
		private readonly renderer: WebGLRenderer,
		private readonly scene: Scene,
		private plan: LiteSkyPlan,
		private readonly onChange: () => void,
		private readonly skybox: () => SkyboxSource | null = () => null,
		private readonly starless: StarlessSky | null = null
	) {
		this.load = new GpuLoad(
			renderer,
			'lite galaxy',
			'the maps',
			{
				metadata: fetchLiteMetadata,
				received: (_meta, maps) => this.received(maps),
				release: (live) => this.release(live),
				reset: () => {}
			},
			onChange
		);
	}

	setPlan(plan: LiteSkyPlan): void {
		const reload = plan.size !== this.plan.size;
		this.plan = plan;
		if (reload) this.load.restart(true);
		else this.galaxy?.setPlan(plan);
	}

	/** `detail`: the procedural clumps and filaments. `photo`: the look by
	 *  place; without it the glow draws as the volume glow does everywhere. */
	setStyle(detail: boolean, photo: boolean): void {
		this.detail = detail;
		this.photo = photo;
		if (this.galaxy) this.galaxy.inverseOutput = photo;
		this.onChange();
	}

	private received(maps: LiteMaps | null): LoadPhase {
		this.maps = maps;
		return maps ? 'uploading' : 'none';
	}

	private build(maps: LiteMaps): void {
		this.rotation = maps.meta.frame.rotation_to_icrs;
		const [a, b, c] = this.rotation;
		this.rays = new ViewRays(
			new Matrix3().set(a[0], b[0], c[0], a[1], b[1], c[1], a[2], b[2], c[2])
		);
		this.galaxy = new LiteGalaxy(this.renderer, maps, this.plan);
		this.galaxy.inverseOutput = this.photo;
		const mesh = this.galaxy.composite;
		mesh.name = 'lite-galaxy';
		mesh.matrixAutoUpdate = false;
		mesh.visible = false;
		this.scene.add(mesh);
		this.cubeRays.lens = this.rays.lens;
		this.cube = new GlowComposite(this.scene, { kind: 'cube' }, this.cubeRays);
	}

	update(frame: GlowFrame): void {
		const { load } = this;
		if (load.phase === 'idle' && frame.active) {
			const size = this.plan.size;
			load.start((meta) => fetchLiteMaps(meta, size));
		}
		const { maps } = this;
		if (load.phase === 'uploading' && maps) load.upload(UPLOADED, () => this.build(maps), noLite);
		const { galaxy, rays, rotation } = this;
		if (load.phase !== 'ready' || !galaxy || !rays || !rotation) return;
		this.at = treeToNest(rotation, frame.at);
		this.gain = placeGain(this.at, CENTRE);
		this.setSceneToTree(frame);
		rays.set(frame.camera, this.sceneToTree);
		this.fade.step(frame.drawing, frame.dtMs);
		const share = this.fade.share * frame.share;
		const join = joinShare(Math.hypot(...this.at));
		const marched = share * join;
		const look: Vec3 = this.photo ? this.at : [0, 0, 0];
		const exposure = SUN_EXPOSURE * this.gain * lookGain(look) * this.calibration;
		if (marched > 0) {
			galaxy.rayAxes.copy(rays.axes);
			galaxy.lens.copy(rays.lens);
			galaxy.camera.set(...this.at);
			this.renderer.getDrawingBufferSize(this.buffer);
			galaxy.tuning = lookTuning(this.at, this.photo, this.detail);
			galaxy.update(this.buffer.x, this.buffer.y, 0);
			galaxy.show(exposure, marched);
		} else galaxy.show(exposure, 0);
		this.drawSkyFromSun(frame, share * (1 - join));
	}

	/** Near the join the sky from the Sun: the starless sky, or the skybox
	 *  blurred past the size of its stars until that loads. */
	private drawSkyFromSun(frame: GlowFrame, wanted: number): void {
		const { cube } = this;
		const sky = frame.skyboxLayer && wanted > 0 ? this.skybox() : null;
		const starless = sky ? (this.starless?.get() ?? null) : null;
		this.cubeShown = !!(cube && sky);
		if (!cube || !sky) {
			cube?.hide();
			return;
		}
		const r = sky.rotation;
		_euler.set(-r.x, r.y, r.z, r.order);
		_camera.setFromMatrix4(frame.camera.matrixWorld);
		this.cubeRays.axes.setFromMatrix4(_matrix.makeRotationFromEuler(_euler));
		this.cubeRays.axes.multiply(FLIP_X).multiply(_camera);
		const texels: number = starless ? starless.userData.faceTexels : sky.faceTexels;
		const lod = Math.max(Math.log2(texels / SKYBOX_FACE_TEXELS), 0);
		cube.show(starless ?? sky.texture, this.gain, wanted, lod);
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

	get skyFromSun(): boolean {
		return this.cubeShown;
	}

	get modelInView(): boolean {
		return (
			this.load.phase === 'ready' &&
			this.fade.share > 0 &&
			joinShare(Math.hypot(...this.at)) >= LABEL_JOIN_SHARE
		);
	}

	dotsGain(at: Vec3): number | null {
		if (this.load.phase === 'none') return null;
		if (!this.rotation) return 1;
		return placeGain(treeToNest(this.rotation, at), CENTRE);
	}

	busy(): boolean {
		const { phase } = this.load;
		return (
			phase === 'loading' || phase === 'uploading' || this.fade.fading || !!this.starless?.loading
		);
	}

	/** Free the GPU objects. A lost context took them already. */
	private release(live: boolean): void {
		this.galaxy?.composite.removeFromParent();
		if (live) {
			this.galaxy?.dispose();
			if (this.maps) disposeLiteMaps(this.maps);
		}
		this.cube?.dispose();
		this.cubeShown = false;
		this.galaxy = null;
		this.cube = null;
		this.maps = null;
		this.rays = null;
		this.rotation = null;
	}

	dispose(): void {
		this.load.dispose();
		this.starless?.dispose();
	}
}

/** A throw of the galaxy's GPU objects would repeat on every frame. */
function noLite(err: unknown): LoadPhase {
	console.warn('[lite galaxy] no Milky Way on this device:', err);
	return 'none';
}
