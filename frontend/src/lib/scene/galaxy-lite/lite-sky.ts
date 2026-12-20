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
 *
 * From outside it draws the Milky Way until its point takes it over
 * (`MilkyWayPoint`): from POINT_LAW_PX on, its light moves from the place's
 * exposure onto the light the point would draw. Its Clouds draw the share
 * that the galaxy tree's rows of them leave (`GlowFrame.clouds`).
 */

import { Euler, Matrix3, Matrix4, Vector2, type Scene, type WebGLRenderer } from 'three';
import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import { GpuLoad, type LoadPhase } from '#lib/scene/dust/gpu-load.ts';
import { treeToNest, type Mat3Rows } from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { GlowComposite, ViewRays } from '#lib/scene/glow/composite.ts';
import type { CloudTextures } from '#lib/scene/glow/cloud-maps.ts';
import { SUN_EXPOSURE, joinShare, placeGain } from '#lib/scene/glow/exposure.ts';
import type { GlowFrame, SkyboxSource } from '#lib/scene/glow/glow-sky.ts';
import { CENTRE, LOOK_SOFTEN, lookGain, lookYoungGain, outsideness } from '#lib/scene/glow/look.ts';
import type { MilkyWayGlow } from '#lib/scene/glow/milky-way.ts';
import { SPRITE_FULL_PX } from '#lib/scene/starfield/galaxy-shape.ts';
import type { StarlessSky } from '#lib/scene/glow/starless.ts';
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

/** The procedural clumps and filaments, when the detail is on. */
export const SCENE_DETAIL = 0.6;

/** The tuning at a place (nest axes, pc). With `photo`, the look by place
 *  (`look.ts`), and outside the disc the spiral's young arms, H II regions
 *  and dust lifted. */
export function lookTuning(at: Vec3, photo: boolean, detail: boolean): LiteTuning {
	const look: Vec3 = photo ? at : [0, 0, 0];
	const [youngGain, hiiGain] = lookYoungGain(look);
	return {
		...DEFAULT_TUNING,
		curve: photo ? outsideness(at) : 0,
		lift: lookGain(look),
		soften: LOOK_SOFTEN,
		dustGain: lookDustGain(look),
		youngGain,
		hiiGain,
		modelDust: modelDustShare(at),
		volumeDust: volumeDustShare(at),
		detail: detail ? SCENE_DETAIL : 0
	};
}

/** Half-light diameters (CSS px) of the Milky Way over which its light moves
 *  onto the point's law: all of it at the first, where the point starts to
 *  take it, none at the second. */
export const POINT_LAW_PX: [number, number] = [SPRITE_FULL_PX, 16];

/** Share (0 to 1) of the point's law at half-light diameter `px`: smooth on
 *  the log of `px`. */
export function pointWeight(px: number): number {
	const [a, b] = POINT_LAW_PX;
	const t = Math.min(Math.max(Math.log(px / b) / Math.log(a / b), 0), 1);
	return t * t * (3 - 2 * t);
}

const FADE_MS = 800;
const SKYBOX_FACE_TEXELS = 256;
/** Share of the march past which the label says the view is model. */
const LABEL_JOIN_SHARE = 0.25;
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
	private fade = new SwitchFade(false, FADE_MS);
	/** The glow's share in the last frame. */
	private share = 0;
	/** What a hole's lens draws, for the galaxy that is built. */
	private lensedSky: DrawnSky | null = null;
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

	/** Share (0 to 1) of its glow that it draws: none until the maps are in,
	 *  then it fades in. */
	get outside(): number {
		return this.load.phase === 'ready' ? this.fade.share : 0;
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
		const mesh = this.galaxy.composite;
		mesh.name = 'lite-galaxy';
		mesh.matrixAutoUpdate = false;
		mesh.visible = false;
		this.scene.add(mesh);
		this.cubeRays.lens = this.rays.lens;
		this.cube = new GlowComposite(this.scene, { kind: 'cube' }, this.cubeRays);
	}

	/** `beside`: another glow draws under this one in the frame, so this one
	 *  adds its light to that one's. */
	update(frame: GlowFrame, beside = false): void {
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
		this.share = share;
		const join = joinShare(Math.hypot(...this.at));
		const marched = share * join;
		const exposure = SUN_EXPOSURE * this.gain * this.calibration;
		const { point } = frame;
		const weight = point ? pointWeight(point.px) * point.arrival : 0;
		if (marched > 0) {
			galaxy.rayAxes.copy(rays.axes);
			galaxy.lens.copy(rays.lens);
			galaxy.camera.set(...this.at);
			this.renderer.getDrawingBufferSize(this.buffer);
			galaxy.tuning = lookTuning(this.at, this.photo, this.detail);
			galaxy.update(this.buffer.x, this.buffer.y, 0, {
				clouds: frame.clouds,
				weight,
				blurPx2: point?.blurPx2 ?? 0
			});
			galaxy.show(exposure, marched, beside, weight, point?.light);
		} else galaxy.show(exposure, 0, beside);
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

	/** Null while the sky from the Sun shares the glow: the lensed sky draws
	 *  over that too. */
	lensed(): DrawnSky | null {
		const { galaxy } = this;
		if (!galaxy?.composite.visible || joinShare(Math.hypot(...this.at)) < 1) return null;
		return (this.lensedSky ??= galaxy.lensed());
	}

	get skyFromSun(): boolean {
		return this.cubeShown;
	}

	get cloudDust(): CloudTextures | null {
		return this.load.phase === 'ready' ? (this.maps?.clouds?.textures ?? null) : null;
	}

	get modelInView(): boolean {
		return (
			this.load.phase === 'ready' &&
			this.share > 0 &&
			joinShare(Math.hypot(...this.at)) >= LABEL_JOIN_SHARE
		);
	}

	dotsGain(at: Vec3): number | null {
		if (this.load.phase === 'none') return null;
		if (!this.rotation) return 1;
		return placeGain(treeToNest(this.rotation, at), CENTRE);
	}

	/** The light galaxy draws no sprites and no shapes. */
	setNebulae(): void {}

	setShapes(): void {}

	nebulaGlow(): null {
		return null;
	}

	busy(): boolean {
		const { phase } = this.load;
		return phase === 'uploading' || this.fade.fading || !!this.starless?.loading;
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
		this.fade = new SwitchFade(false, FADE_MS);
		this.galaxy = null;
		this.lensedSky = null;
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
