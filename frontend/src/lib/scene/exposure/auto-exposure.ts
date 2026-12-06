/**
 * The exposure of the scene, metered from the frame before.
 *
 * The scene target holds luminance times the exposure of its frame. A pass
 * reduces it to a grid of cells, and the grid comes back to the CPU some frames
 * later. The exposure then moves toward the one the grid asks for.
 *
 * A capture draws frame by frame. There the grid comes back at once and the
 * exposure takes the metered value with no easing, so the same scene gives
 * the same frame.
 *
 * A pixel counts by its alpha. Decorative things write alpha 0
 * (`keepOutOfMeter`), so their display level does not move the exposure.
 */

import {
	DataUtils,
	FloatType,
	HalfFloatType,
	NearestFilter,
	ShaderMaterial,
	Vector2,
	WebGLRenderTarget,
	type WebGLRenderer
} from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';
import { HDR_HELD_GLSL } from '#lib/scene/setup/hdr-range.ts';
import { CITY_LUMINANCE } from '#lib/scene/objects/surface/night-lights.ts';
import { LUMA_GLSL } from './uniforms';
import { DAY_EXPOSURE, NIGHT_EXPOSURE, SUN_LUMINANCE } from './units';

/** `area` exposes for the brightest part that covers a set share of the frame,
 *  so a small source clips. `flux` exposes for the mean light, as a camera's
 *  average metering, so a small bright source darkens the frame. */
export type Metering = 'area' | 'flux';

export interface ExposureTuning {
	metering: Metering;
	/** Stops over the metered exposure. */
	compensationEv: number;
	/** Hold the present exposure. */
	locked: boolean;
	/** Share of the frame, by area, that the `area` metering lets clip. */
	clippedShare: number;
	/** Share of the light that the glare spreads over the frame. */
	glare: number;
	/** Luminance (cd/m²) of a night-light texel of 1. */
	nightLights: number;
	/** Sigma (CSS px) of a star dot's PSF. */
	starPsf: number;
	/** A star dot past a screen value of 1 grows in place of its peak. */
	starGrow: boolean;
}

/** Light that the scene target does not hold: the spacecraft overlay. */
export interface MeteredSource {
	/** Luminance (cd/m²) of its brightest part. */
	luminance: number;
	/** Share of the frame it covers. */
	share: number;
}

/** Screen value the `area` metering gives the brightest part it keeps. */
const AREA_KEY = 0.8;
/** Screen value the `flux` metering gives the mean of the frame. */
const FLUX_KEY = 0.18;
/** Least exposure: the Sun's disc at the `area` key. */
const LEAST_EXPOSURE = AREA_KEY / SUN_LUMINANCE;
/** Time constants (ms) of the move to a longer and to a shorter exposure. */
const RISE_MS = 800;
const FALL_MS = 200;
/** Stops from the metered exposure under which the exposure is at rest. */
const REST_EV = 0.02;
/** The same for a capture, which takes the metered exposure at once. */
const CAPTURE_REST_EV = 0.001;
/** Scene pixels on the side of a cell, at least, and cells on the long side, at most. */
const CELL_PX = 16;
const MOST_CELLS = 128;
/** Reads on the side of a cell. A read is bilinear, so 8 cover 16 pixels. */
const TAPS = 8;

/**
 * Exposure that `luminances` (cd/m², one per cell) and `source` ask for. The
 * longest is the night sky's, which a frame with no light takes. The `area`
 * metering sorts `luminances`.
 */
export function meteredExposure(
	luminances: Float32Array,
	metering: Metering,
	clippedShare: number,
	source: MeteredSource | null = null
): number {
	let level: number;
	let key: number;
	if (metering === 'flux') {
		let sum = 0;
		for (const l of luminances) sum += l;
		level = sum / luminances.length;
		if (source) level += (source.luminance - level) * source.share;
		key = FLUX_KEY;
	} else {
		luminances.sort();
		level = luminances[Math.floor((1 - clippedShare) * (luminances.length - 1))];
		// A source larger than the clipped share keeps its brightest part.
		if (source && source.share > clippedShare) level = Math.max(level, source.luminance);
		key = AREA_KEY;
	}
	if (!(level > 0)) return NIGHT_EXPOSURE;
	return Math.min(Math.max(key / level, LEAST_EXPOSURE), NIGHT_EXPOSURE);
}

export class AutoExposure {
	readonly tuning: ExposureTuning = {
		metering: 'area',
		compensationEv: 0,
		locked: false,
		clippedShare: 0.003,
		glare: 0.03,
		nightLights: CITY_LUMINANCE,
		starPsf: 0.6,
		starGrow: false
	};

	/** Exposure of the frame in draw (m²/cd). */
	value = DAY_EXPOSURE;
	/** Take the metered exposure at once, from a read that waits for the GPU. */
	instant = false;
	/** In the instant mode: the last frame moved the exposure, so it must be drawn again. */
	settling = false;

	/** The exposure without the compensation, and the one the last grid asked for. */
	private base = DAY_EXPOSURE;
	private metered: number | null = null;
	private reading = false;
	private disposed = false;
	/** The read grid and its luminances, kept from read to read. */
	private cells: Float32Array | Uint16Array = new Float32Array(0);
	private luminances = new Float32Array(0);

	private readonly target: WebGLRenderTarget;
	private readonly float: boolean;
	private readonly material = new ShaderMaterial({
		uniforms: { tScene: { value: null }, uCell: { value: new Vector2() } },
		vertexShader: /* glsl */ `
			varying vec2 vUv;
			void main() {
				vUv = uv;
				gl_Position = vec4(position.xy, 0.0, 1.0);
			}
		`,
		fragmentShader: /* glsl */ `
			uniform sampler2D tScene;
			uniform vec2 uCell;
			varying vec2 vUv;
			${HDR_HELD_GLSL}
			void main() {
				float sum = 0.0;
				for (int y = 0; y < ${TAPS}; y++) {
					for (int x = 0; x < ${TAPS}; x++) {
						vec2 at = vUv + ((vec2(float(x), float(y)) + 0.5) / ${TAPS}.0 - 0.5) * uCell;
						vec4 texel = texture2D(tScene, at);
						sum += dot(hdrHeld(texel.rgb), ${LUMA_GLSL}) * clamp(texel.a, 0.0, 1.0);
					}
				}
				gl_FragColor = vec4(sum / ${TAPS * TAPS}.0, 0.0, 0.0, 1.0);
			}
		`,
		depthTest: false,
		depthWrite: false
	});
	private readonly quad = new FullScreenQuad(this.material);

	/** `invalidate` asks for more frames while the exposure moves. */
	constructor(
		renderer: WebGLRenderer,
		private readonly invalidate: () => void
	) {
		this.float = renderer.extensions.has('EXT_color_buffer_float');
		this.target = new WebGLRenderTarget(1, 1, {
			type: this.float ? FloatType : HalfFloatType,
			minFilter: NearestFilter,
			magFilter: NearestFilter,
			depthBuffer: false
		});
	}

	/** Stops of the exposure over the one of a sunlit surface at 1 AU. */
	get ev(): number {
		return Math.log2(this.value / DAY_EXPOSURE);
	}

	/**
	 * Step the exposure by `dtMs`, then meter `scene`, drawn at the present
	 * exposure, with `source` beside it.
	 */
	frame(
		renderer: WebGLRenderer,
		scene: WebGLRenderTarget,
		dtMs: number,
		source: MeteredSource | null
	): void {
		const { tuning } = this;
		if (this.instant) {
			const cells = this.reduce(renderer, scene);
			renderer.readRenderTargetPixels(
				this.target,
				0,
				0,
				this.target.width,
				this.target.height,
				cells
			);
			this.metered = this.meter(cells, this.value, source);
			const moved = Math.abs(Math.log2(this.metered / this.base)) > CAPTURE_REST_EV;
			this.settling = moved && !tuning.locked;
			if (this.settling) this.base = this.metered;
			this.value = this.base * 2 ** tuning.compensationEv;
			return;
		}
		if (this.metered !== null && !tuning.locked) {
			const stops = Math.log2(this.metered / this.base);
			const share = 1 - Math.exp(-dtMs / (stops > 0 ? RISE_MS : FALL_MS));
			this.base *= 2 ** (stops * share);
			if (Math.abs(stops) > REST_EV) this.invalidate();
		}
		const used = this.value;
		this.value = this.base * 2 ** tuning.compensationEv;
		if (this.reading) return;

		const cells = this.reduce(renderer, scene);
		this.reading = true;
		const { width, height } = this.target;
		const read = renderer.readRenderTargetPixelsAsync(this.target, 0, 0, width, height, cells);
		// three keeps its pack buffer bound until the read ends, and a read to memory
		// (the GPU pick) fails while one is bound. three binds it again to copy it out.
		const gl = renderer.getContext() as WebGL2RenderingContext;
		gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
		read
			.then(() => {
				if (this.disposed) return;
				const first = this.metered === null;
				this.metered = this.meter(cells, used, source);
				// No frame to move from: the first one takes the metered exposure.
				if (first) this.base = this.metered;
				if (first || Math.abs(Math.log2(this.metered / this.base)) > REST_EV) this.invalidate();
			})
			// A lost context fails the read. The next frame reads again.
			.catch(() => {})
			.finally(() => {
				this.reading = false;
			});
	}

	/** Reduce `scene` to the grid of cells. Returns the buffer to read the grid into. */
	private reduce(renderer: WebGLRenderer, scene: WebGLRenderTarget): Float32Array | Uint16Array {
		const cellPx = Math.max(CELL_PX, scene.width / MOST_CELLS);
		const w = Math.max(1, Math.ceil(scene.width / cellPx));
		const h = Math.max(1, Math.ceil(scene.height / cellPx));
		this.target.setSize(w, h);
		this.material.uniforms.tScene.value = scene.texture;
		(this.material.uniforms.uCell.value as Vector2).set(1 / w, 1 / h);
		const before = renderer.getRenderTarget();
		renderer.setRenderTarget(this.target);
		this.quad.render(renderer);
		renderer.setRenderTarget(before);
		if (this.cells.length !== w * h * 4) {
			this.cells = this.float ? new Float32Array(w * h * 4) : new Uint16Array(w * h * 4);
		}
		return this.cells;
	}

	/** The exposure that the read `cells` of a frame at exposure `used` ask for. */
	private meter(
		cells: Float32Array | Uint16Array,
		used: number,
		source: MeteredSource | null
	): number {
		if (this.luminances.length !== cells.length / 4) {
			this.luminances = new Float32Array(cells.length / 4);
		}
		const { luminances } = this;
		for (let i = 0; i < luminances.length; i++) {
			const held = cells[i * 4];
			luminances[i] = (cells instanceof Float32Array ? held : DataUtils.fromHalfFloat(held)) / used;
		}
		const { metering, clippedShare } = this.tuning;
		return meteredExposure(luminances, metering, clippedShare, source);
	}

	dispose(): void {
		this.disposed = true;
		this.target.dispose();
		this.material.dispose();
		this.quad.dispose();
	}
}
