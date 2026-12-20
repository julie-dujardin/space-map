/**
 * The march that draws the glow: the model's light of the whole Galaxy
 * (`model.ts`), seen through the dust. A ray holds its column of dust as it
 * goes, so the cut changes along it: a star's light is in the glow where the
 * star, seen through that dust, is under the limit.
 *
 * A ray has two spans. The first is inside the box of the dust and of the
 * model's inner box, and its steps restart at the entry, so a view from outside
 * spends them on the disc. One step's light takes the integral of the dust
 * across the step (Hillaire 2016), so brightness does not depend on step
 * length. The second is the rest of the ray out to the model's reach, where
 * the halo is. It has no dust of its own, so it needs few steps. Its steps grow
 * with distance, so the Magellanic Clouds take steps of their own: in format 3
 * through their maps (`cloud-maps.ts`), which the model leaves out; in format 2
 * through their boxes in the model (`clouds.ts`), which the second span skips.
 *
 * Light that is not starlight (`emission.ts`) adds in the first span, where the
 * dust is: H-alpha at the lines' own K, and starlight that dust scatters at the
 * stars'.
 *
 * Two kinds of target. The screen target holds one ray per texel from the
 * camera, so the glow is a function of the camera's pose alone. Its jitter is
 * fixed per pixel and its place in the texel per pass, so a pose always gives
 * the same pixels, and the passes together cover each texel. The octahedral
 * sky map holds the emission alone from the Sun, for the sky inside the solar
 * system, where the skybox holds none of it. A second octahedral map holds
 * the screen's light in every direction about a place (`runAround`), for the
 * rays that a black hole bends out of the view.
 *
 * Alpha is 0: nothing reads it.
 *
 * It draws through the `FullscreenPass` of the dust march.
 */

import type { WebGLRenderer } from 'three';
import { K_G, K_RGB, MAG_LN } from '#lib/scene/dust/extinction.ts';
import { DUST_BOX, DUST_RAY_GLSL } from '#lib/scene/dust/layout.ts';
import {
	FullscreenPass,
	type NestTextures,
	type PassTarget,
	type SkyMap,
	type VolumeTextures
} from '#lib/scene/dust/march.ts';
import { octDirectionGlsl, type Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { GlowMetadata, GlowTier } from './volume';
import {
	NO_PARTS,
	emissionGlsl,
	emissionSamplers,
	type EmissionParts,
	type EmissionTextures,
	type GlowEmission
} from './emission';
import { armsGlsl, type ArmsTexture } from './arms';
import type { CloudBox } from './clouds';
import { cloudLightGlsl, cloudSampler, type Cloud, type CloudTextures } from './cloud-maps';
import { glowDensityGlsl, type FarDustEntry } from './far-dust';
import { BLUE_NOISE_SIZE, blueNoise } from './blue-noise';
import { modelColours, modelFainter, modelGlsl, modelReach, type GlowModel } from './model';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';

/** Flux per sr from flux per pc³ along a ray in pc: (10 pc)². */
const AT_TEN_PC = 100;
/** The distance modulus per natural log of distance: 5 / ln 10. */
const MODULUS_LN = (2 / MAG_LN).toFixed(8);
/** Steps of the span past the box. */
export const OUTER_STEPS = 16;
/** Steps through a Cloud's box, from the steps of the first span: from far a
 *  Cloud is a few pixels, from inside it is the sky. */
export function cloudSteps(steps: number): number {
	return Math.max(Math.round(steps / 3), 8);
}
/** Least scale (pc) of the outer span's steps. A camera far outside, as in a
 *  Magellanic Cloud, has light about it, so the steps start fine there too. */
const OUTER_SCALE_PC = 100;

/** Which target a program fills: the screen, an octahedral sky map, or an
 *  octahedral map sampled as the screen is. */
export type MapKind = 'screen' | 'sky' | 'around';

/** What a program marches: everything, or the emission alone. */
interface MarchLight {
	stars: boolean;
	/** The young arms' light lifts by place: with the stars' alone. */
	arms: boolean;
	parts: EmissionParts;
	emission: GlowEmission | null;
}

function directionGlsl(kind: MapKind, size: number): string {
	const octahedral = `${octDirectionGlsl(size)}
uniform float uJitter;
vec3 rayDirection() { return dustOctDirection(gl_FragCoord.xy / ${size.toFixed(1)}); }`;
	if (kind === 'sky') return `${octahedral}\nfloat rayJitter() { return uJitter; }`;
	const direction =
		kind === 'around'
			? octahedral
			: /* glsl */ `
uniform highp mat3 uRayAxes;
uniform highp vec4 uLens;
uniform highp vec2 uTexel;
uniform highp vec2 uSubTexel;
uniform float uJitter;
vec3 rayDirection() {
	highp vec2 q = (gl_FragCoord.xy + uSubTexel) * uTexel * 2.0 - 1.0;
	return normalize(uRayAxes * vec3((q + uLens.zw) * uLens.xy, -1.0));
}`;
	return /* glsl */ `${direction}
uniform highp sampler2D uNoise;
// The jitter is fixed per texel, so a pose always gives the same pixels: a
// tile of blue noise (blue-noise.ts) plus the pass's offset.
float rayJitter() {
	ivec2 p = ivec2(gl_FragCoord.xy) & ${BLUE_NOISE_SIZE - 1};
	return fract(texelFetch(uNoise, p, 0).r + uJitter);
}`;
}

/**
 * GLSL of `glowSpan`, where a ray is in the first span: the box that holds the
 * dust's and the model's inner box, so the model's disc past the dust box gets
 * the fine steps too.
 */
function spanGlsl(model: GlowModel): string {
	const { centre_pc: c, boxes } = model;
	const half = boxes.inner.half_extent_pc;
	const lo = [0, 1, 2].map((i) => Math.min(-DUST_BOX[i], c[i] - half[i]));
	const hi = [0, 1, 2].map((i) => Math.max(DUST_BOX[i], c[i] + half[i]));
	return /* glsl */ `
highp vec2 glowSpan(highp vec3 o, highp vec3 d) {
	highp vec3 m = 1.0 / (d + 1e-7);
	highp vec3 a = (${glslVec3(lo)} - o) * m;
	highp vec3 b = (${glslVec3(hi)} - o) * m;
	highp vec3 lo = min(a, b);
	highp vec3 hi = max(a, b);
	return vec2(max(max(lo.x, lo.y), max(lo.z, 0.0)), min(hi.x, min(hi.y, hi.z)));
}`;
}

/** The rest of the ray past the first span, out to the model's reach. The emission
 *  alone has none: it is all where the dust is. */
function outerSpanGlsl(clouds: number): string {
	return /* glsl */ `
	// The outer span is the reach less the box, as one length u: the part
	// before the box, then the part behind it, which the box's column dims.
	vec2 sphere = reachSpan(uOrigin, d);
	float gap = hit ? far - near : 0.0;
	float before = hit ? max(near - sphere.x, 0.0) : 1e30;
	float outer = sphere.y - sphere.x - gap;
	if (outer > 1.0) {
		float start = sphere.x + (before > 0.0 ? 0.0 : gap);
		float scale = max(start, ${OUTER_SCALE_PC.toFixed(1)});
		float lnq = log(1.0 + outer / scale) / ${OUTER_STEPS.toFixed(1)};
		float q = exp(lnq);
		float e = scale * exp(jitter * lnq);
		for (int i = 0; i < ${OUTER_STEPS}; i++) {
			float u = e - scale;
			bool behind = u >= before;
			float s = sphere.x + u + (behind ? gap : 0.0);
			vec3 p = uOrigin + d * s;
			float cut = uCut - ${MODULUS_LN} * log(max(s, 1e-3) / 10.0) - ${K_G.toFixed(3)} * (behind ? column : 0.0);
			if (!inCloud(p, ${clouds})) {
				vec3 gain = (behind ? seen : vec3(1.0)) * e * lnq;
				sum += glowLight(p, cut) * gain;
			}
			e *= q;
		}
	}
`;
}

/**
 * GLSL of `inCloud(p, n)`, whether p is in one of the first n Cloud boxes, and
 * of the march through each box with `steps` steps of its own. A box's steps
 * skip the first span, where that span's steps hold the light, and the boxes
 * before it, so no light counts twice. Behind the first span the box's light
 * takes that span's dust.
 */
function cloudGlsl(
	clouds: readonly CloudBox[],
	steps: number
): { functions: string; march: string } {
	const test = clouds.map(
		({ lo, hi }, k) =>
			`(n > ${k} && all(greaterThanEqual(p, ${glslVec3(lo)})) && all(lessThanEqual(p, ${glslVec3(hi)})))`
	);
	const functions = /* glsl */ `
bool inCloud(highp vec3 p, int n) { return ${test.length ? test.join(' || ') : 'false'}; }

// Where a ray from o is in the box from lo to hi.
highp vec2 boxSpan(highp vec3 o, highp vec3 d, highp vec3 lo, highp vec3 hi) {
	highp vec3 m = 1.0 / (d + 1e-7);
	highp vec3 a = (lo - o) * m;
	highp vec3 b = (hi - o) * m;
	highp vec3 near = min(a, b);
	highp vec3 far = max(a, b);
	return vec2(max(max(near.x, near.y), max(near.z, 0.0)), min(far.x, min(far.y, far.z)));
}`;
	const march = clouds
		.map(
			({ lo, hi }, k) => /* glsl */ `
	{
		vec2 box = boxSpan(uOrigin, d, ${glslVec3(lo)}, ${glslVec3(hi)});
		if (box.y > box.x) {
			float scale = max(box.x, ${OUTER_SCALE_PC.toFixed(1)});
			float lnq = log(1.0 + (box.y - box.x) / scale) / ${steps.toFixed(1)};
			float q = exp(lnq);
			float e = scale * exp(jitter * lnq);
			for (int i = 0; i < ${steps}; i++) {
				float s = box.x + e - scale;
				vec3 p = uOrigin + d * s;
				bool first = hit && s > near && s < far;
				if (!first && !inCloud(p, ${k})) {
					bool behind = hit && s >= far;
					float cut = uCut - ${MODULUS_LN} * log(max(s, 1e-3) / 10.0) - ${K_G.toFixed(3)} * (behind ? column : 0.0);
					vec3 gain = (behind ? seen : vec3(1.0)) * e * lnq;
					sum += glowLight(p, cut) * gain;
				}
				e *= q;
			}
		}
	}`
		)
		.join('');
	return { functions, march };
}

/**
 * The lines of a step of the first span that read and add its light. With
 * `twin`, the dust is the mean of two reads half a step apart. The reads take
 * the level of the nest that fits their spacing (`glowDensityGlsl`).
 */
function stepGlsl(
	{ stars, arms, parts }: MarchLight,
	twin: boolean
): { density: string; light: string } {
	const read = twin
		? '0.5 * (glowDensity(p, 0.5 * ds) + glowDensity(uOrigin + d * (near + e * twin - scale), 0.5 * ds))'
		: 'glowDensity(p, ds)';
	const density = `float rho = ${read};
			float rise = rho * ds;`;
	const terms = [
		...(stars ? ['glowLight(p, cut)'] : []),
		...(arms ? ['armsLight(p, d, ds) * fainter(cut)'] : []),
		...(parts.scatter ? ['scatteredLight(p, rho)'] : [])
	];
	const lines = parts.halpha ? 'sum += lineLight(p, column, rise, ds);' : '';
	return {
		density,
		light: `${terms.length ? `sum += (${terms.join(' + ')}) * seen * mean * ds;` : ''}
			${lines}`
	};
}

function fragmentShader(
	nest: NestTextures,
	meta: GlowMetadata,
	steps: number,
	kind: MapKind,
	size: number,
	far: FarDustEntry | null,
	marched: MarchLight,
	tier: GlowTier,
	clouds: readonly CloudBox[],
	maps: readonly Cloud[],
	arms: ArmsTexture | null
): string {
	const levels = nest.levels;
	const twin = kind !== 'sky';
	const step = stepGlsl(marched, twin);
	const emission = marched.emission ? emissionGlsl(marched.emission, marched.parts, tier) : '';
	const cloud = cloudGlsl(marched.stars ? clouds : [], cloudSteps(steps));
	const cloudMaps = marched.stars && maps.length > 0;
	return /* glsl */ `#version 300 es
precision highp float;
precision highp sampler3D;
precision highp sampler2DArray;
${levels.map((_, i) => `uniform sampler3D uLevel${i};`).join('\n')}
uniform vec3 uOrigin;
uniform float uCut;
layout(location = 0) out highp vec4 outLight;
${directionGlsl(kind, size)}
${DUST_RAY_GLSL}
${spanGlsl(meta.model)}
${glowDensityGlsl(levels, far)}
${modelGlsl(meta.model)}
${marched.arms && arms ? armsGlsl(arms.arms) : ''}
${emission}
${cloud.functions}
${cloudMaps ? cloudLightGlsl(maps, cloudSteps(steps), meta.model.fainter) : ''}

// Flux per pc^3 and channel at p, of the stars fainter than the absolute
// magnitude cut.
vec3 glowLight(vec3 p, float cut) {
	return modelLight(p) * fainter(cut);
}

// Where a ray is inside the model's reach, a sphere about the Sun.
vec2 reachSpan(vec3 o, vec3 d) {
	float b = dot(o, d);
	float c = dot(o, o) - ${glslFloat(modelReach(meta.model) ** 2)};
	float h = b * b - c;
	if (h <= 0.0) return vec2(0.0);
	h = sqrt(h);
	return vec2(max(-b - h, 0.0), -b + h);
}

void main() {
	vec3 d = rayDirection();
	float jitter = rayJitter();
	vec2 span = glowSpan(uOrigin, d);
	float near = span.x;
	float far = span.y;
	bool hit = far > near;
	vec3 sum = vec3(0.0);
	float column = 0.0;
	vec3 seen = vec3(1.0);
	if (hit) {
		float scale = dustSliceScale(near);
		float lnq = dustSliceSpan(near, far) / ${steps.toFixed(1)};
		float q = exp(lnq);
		// e is s + scale, so ds = e * lnq for each step of the log.
		float e = scale * exp(jitter * lnq);
		${twin ? 'float twin = exp((jitter < 0.5 ? 0.5 : -0.5) * lnq);' : ''}
		for (int i = 0; i < ${steps}; i++) {
			float s = near + e - scale;
			vec3 p = uOrigin + d * s;
			float ds = e * lnq;
			${step.density}
			float cut = uCut - ${MODULUS_LN} * log(max(s, 1e-3) / 10.0) - ${K_G.toFixed(3)} * (column + 0.5 * rise);
			vec3 depth = rise * vec3(${K_RGB.map((k) => glslFloat(MAG_LN * k)).join(', ')});
			vec3 through = exp(-depth);
			// The mean of the light through the step. A thin step needs the series.
			vec3 mean = rise > 0.01 ? (1.0 - through) / depth : 1.0 - 0.5 * depth;
			${step.light}
			seen *= through;
			column += rise;
			e *= q;
		}
	}
	${marched.stars ? outerSpanGlsl(clouds.length) : ''}
	${cloud.march}
	${cloudMaps ? 'sum += cloudLight(uOrigin, d, jitter, hit ? far : 1e30, seen, column, uCut);' : ''}
	outLight = vec4(sum * ${glslFloat(AT_TEN_PC)}, 0.0);
}
`;
}

/** One program of the march and its uniforms. */
class MarchProgram {
	readonly pass: FullscreenPass;
	readonly uOrigin: WebGLUniformLocation | null;
	readonly uCut: WebGLUniformLocation | null;
	readonly uJitter: WebGLUniformLocation | null;
	readonly uRayAxes: WebGLUniformLocation | null;
	readonly uLens: WebGLUniformLocation | null;
	readonly uTexel: WebGLUniformLocation | null;
	readonly uSubTexel: WebGLUniformLocation | null;
	readonly uYoung: WebGLUniformLocation | null;

	constructor(renderer: WebGLRenderer, fragment: string, samplers: string[], meta: GlowMetadata) {
		const gl = renderer.getContext() as WebGL2RenderingContext;
		this.pass = new FullscreenPass(renderer, fragment);
		this.uOrigin = this.pass.uniform('uOrigin');
		this.uCut = this.pass.uniform('uCut');
		this.uJitter = this.pass.uniform('uJitter');
		this.uRayAxes = this.pass.uniform('uRayAxes');
		this.uLens = this.pass.uniform('uLens');
		this.uTexel = this.pass.uniform('uTexel');
		this.uSubTexel = this.pass.uniform('uSubTexel');
		this.uYoung = this.pass.uniform('uYoung');
		this.pass.samplers(samplers);
		gl.uniform3fv(this.pass.uniform('uModelColour'), modelColours(meta.model));
		gl.uniform3fv(this.pass.uniform('uFainter'), modelFainter(meta.model));
	}
}

/** What the march reads of the emission: its block, its textures and the parts
 *  that draw. */
export interface MarchEmission {
	meta: GlowEmission;
	textures: EmissionTextures;
	parts: EmissionParts;
}

/** The camera's rays for the screen target: view to nest axes, as the columns of
 *  a GLSL mat3, the lens as the composite has it, and where in its texel this
 *  pass's ray goes (`subTexel`). */
export interface MarchView {
	axes: Float32List;
	lens: readonly [number, number, number, number];
	offset: readonly [number, number];
}

/**
 * Where in its texel a pass's ray goes, from the centre, in texels. Pass 0 is
 * at the centre, so a view in motion does not shift. The others are on a ring
 * at even angles, so all passes together have their mean at the centre and the
 * spread of a box one texel wide: the picture at rest is anti-aliased.
 */
export function subTexel(pass: number, passes: number, out: [number, number]): [number, number] {
	const ring = passes - 1;
	if (pass === 0 || ring < 2) {
		out[0] = out[1] = 0;
		return out;
	}
	const radius = Math.sqrt(passes / (6 * ring));
	const angle = (2 * Math.PI * (pass - 1)) / ring;
	out[0] = radius * Math.cos(angle);
	out[1] = radius * Math.sin(angle);
	return out;
}

export class GlowMarch {
	private readonly screen: MarchProgram;
	/** The emission alone, for the sky map at the Sun inside the solar system. */
	private readonly alone: MarchProgram | null;
	/** The screen's light into an all-sky map of one size, made at the first
	 *  `runAround`: a hole in range is rare. */
	private around: { program: MarchProgram; size: number } | null = null;
	private readonly program: (kind: MapKind, size: number, stars: boolean) => MarchProgram;
	private readonly textures: { target: number; texture: WebGLTexture }[];
	private readonly noise: WebGLTexture;
	/** Gain of the young arms' light over the model's own, by place. */
	young = 0;

	constructor(
		private readonly renderer: WebGLRenderer,
		nest: NestTextures,
		model: VolumeTextures,
		far: { textures: VolumeTextures; entry: FarDustEntry } | null,
		meta: GlowMetadata,
		steps: { screen: number; sky: number },
		sunSize: number,
		tier: GlowTier,
		emission: MarchEmission | null = null,
		clouds: readonly CloudBox[] = [],
		arms: ArmsTexture | null = null,
		maps: CloudTextures | null = null
	) {
		const gl = renderer.getContext() as WebGL2RenderingContext;
		this.noise = noiseTexture(renderer);
		const parts = emission?.parts ?? NO_PARTS;
		const samplers = [
			...nest.levels.map((_, i) => `uLevel${i}`),
			'uModelInner',
			'uModelOuter',
			...(far ? ['uFar'] : []),
			...emissionSamplers(parts),
			...(arms ? ['uArms'] : []),
			...(maps?.clouds.map((_, k) => cloudSampler(k)) ?? []),
			'uNoise'
		];
		const volume = (texture: WebGLTexture) => ({ target: gl.TEXTURE_3D, texture });
		this.textures = [
			...nest.textures.map(volume),
			...model.textures.map(volume),
			...(far?.textures.textures ?? []).map(volume),
			...(emission ? emission.textures.bindings(parts, gl) : []),
			...(arms ? [{ target: gl.TEXTURE_2D, texture: arms.texture }] : []),
			...(maps?.textures.map((texture) => ({ target: gl.TEXTURE_2D_ARRAY, texture })) ?? []),
			{ target: gl.TEXTURE_2D, texture: this.noise }
		];
		this.program = (kind, size, stars) => {
			const light = { stars, arms: stars && !!arms, parts, emission: emission?.meta ?? null };
			const fragment = fragmentShader(
				nest,
				meta,
				kind === 'sky' ? steps.sky : steps.screen,
				kind,
				size,
				far?.entry ?? null,
				light,
				tier,
				clouds,
				maps?.clouds ?? [],
				arms
			);
			return new MarchProgram(renderer, fragment, samplers, meta);
		};
		let screen: MarchProgram | null = null;
		try {
			this.screen = screen = this.program('screen', 0, true);
			this.alone = parts.halpha || parts.scatter ? this.program('sky', sunSize, false) : null;
		} catch (err) {
			screen?.pass.dispose();
			gl.deleteTexture(this.noise);
			throw err;
		}
	}

	/** The emission alone draws: a sky map at the Sun of it is of use. */
	get emissionAlone(): boolean {
		return this.alone !== null;
	}

	/**
	 * March a whole target from `origin`. The first pass writes; a later one
	 * blends in with `weight`, so the target stays the mean of its passes. With
	 * a `view`, the target is the screen's; without, it is the octahedral map of
	 * the emission alone.
	 */
	run(
		target: PassTarget,
		origin: Vec3,
		cut: number,
		jitter: number,
		weight: number,
		view: MarchView | null
	): void {
		const program = view ? this.screen : this.alone;
		if (program) this.march(program, target, origin, cut, jitter, weight, view);
	}

	/**
	 * As `run`, into an octahedral map of every direction about `origin`: the
	 * light, the steps and the jitter of the screen target. Throws where the
	 * program does not link.
	 */
	runAround(target: SkyMap, origin: Vec3, cut: number, jitter: number, weight: number): void {
		if (this.around?.size !== target.size) {
			this.around?.program.pass.dispose();
			// A throw below leaves none.
			this.around = null;
			this.around = { program: this.program('around', target.size, true), size: target.size };
		}
		this.march(this.around.program, target, origin, cut, jitter, weight, null);
	}

	private march(
		program: MarchProgram,
		target: PassTarget,
		origin: Vec3,
		cut: number,
		jitter: number,
		weight: number,
		view: MarchView | null
	): void {
		program.pass.run(
			target,
			(gl) => {
				const { state } = this.renderer;
				this.textures.forEach(({ target: kind, texture }, i) => {
					state.bindTexture(kind, texture, gl.TEXTURE0 + i);
				});
				gl.uniform3f(program.uOrigin, origin[0], origin[1], origin[2]);
				gl.uniform1f(program.uCut, cut);
				gl.uniform1f(program.uJitter, jitter);
				gl.uniform1f(program.uYoung, this.young);
				if (view) {
					gl.uniformMatrix3fv(program.uRayAxes, false, view.axes);
					gl.uniform4f(program.uLens, ...view.lens);
					gl.uniform2f(program.uTexel, 1 / target.width, 1 / target.height);
					gl.uniform2f(program.uSubTexel, view.offset[0], view.offset[1]);
				}
			},
			weight
		);
	}

	dispose(): void {
		this.screen.pass.dispose();
		this.alone?.pass.dispose();
		this.around?.program.pass.dispose();
		this.renderer.getContext().deleteTexture(this.noise);
	}
}

/** The jitter's tile as a float texture, read texel by texel. */
function noiseTexture(renderer: WebGLRenderer): WebGLTexture {
	const gl = renderer.getContext() as WebGL2RenderingContext;
	const texture = gl.createTexture();
	renderer.state.bindTexture(gl.TEXTURE_2D, texture);
	gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
	gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
	gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
	gl.texImage2D(
		gl.TEXTURE_2D,
		0,
		gl.R32F,
		BLUE_NOISE_SIZE,
		BLUE_NOISE_SIZE,
		0,
		gl.RED,
		gl.FLOAT,
		blueNoise()
	);
	for (const name of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER])
		gl.texParameteri(gl.TEXTURE_2D, name, gl.NEAREST);
	renderer.state.unbindTexture();
	return texture;
}
