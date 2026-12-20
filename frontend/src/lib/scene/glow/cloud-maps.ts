/**
 * The Magellanic Clouds' light and dust maps of glow format 3
 * (`docs/export-format/glow.md`), as both glows and the stars read them.
 *
 * Each Cloud is one square of four RGBA16F layers on a reference plane. A
 * texel is a ray from the Sun: it holds the light seen from the Sun along that
 * ray, the part of it in the drawn members, a tint, the dust, and the light's
 * one or two Gaussian profiles along the plane's normal. A march holds the
 * texel of a point fixed and integrates each profile across a step in closed
 * form.
 *
 * The maps are the light seen from the Sun, through the Galaxy's dust and the
 * Cloud's own. A march gives both back by the Sun's columns (the Galaxy's from
 * the entry's `foreground_a0`) and dims by its own, so a view from the Sun
 * draws the maps as they are and the dust is never counted twice.
 *
 * Only the marches draw the maps. Near the Sun the skybox's Clouds are the
 * sky, and they hand over to the march's by `joinShare` as its Milky Way does.
 * The maps are about 9× fainter than the skybox's haze, so its Clouds must
 * fade with the rest of it: taken out alone, they leave a dark oval.
 */

import {
	DataUtils,
	ExternalTexture,
	Matrix3,
	Matrix4,
	Vector3,
	type IUniform,
	type Texture,
	type WebGLRenderer
} from 'three';
import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { fetchExtrasolarFile } from '#lib/fetch/extrasolar/files.ts';
import { K_G, K_RGB, MAG_LN } from '#lib/scene/dust/extinction.ts';
import { glslFloat as f, glslVec3 } from '#lib/scene/dust/glsl.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { StarDust } from '#lib/scene/dust/star-dust.ts';
import { planckianRgb, teffFromBpRp } from '#lib/scene/starfield/colour.ts';

/** One Cloud's block of `clouds` in the glow's metadata. */
export interface CloudMapEntry {
	path: string;
	bytes: number;
	texture: number;
	size: number;
	half_kpc: number;
	/** Centre (kpc), then the plane's two axes and its normal, away from the Sun. */
	frame: [Vec3, Vec3, Vec3, Vec3];
	outside_diffuse_share: number;
	layers: (string | null)[][];
	/** The nest's column A0 from the Sun to the centre, which the maps' light holds. */
	foreground_a0: number;
}

export type CloudMapEntries = Record<string, CloudMapEntry>;

/** The layers as the march reads them. */
export const CLOUD_LAYERS: (string | null)[][] = [
	['total_v_sr', 'resolved_v_sr', 'red', 'green'],
	['blue', 'av', 'dust_z', 'dust_sigma'],
	['near_z', 'near_sigma', 'far_z', 'far_sigma'],
	['near_share', 'mu', null, null]
];

/** Layers of a map, and channels of a layer. */
const LAYERS = 4;
const CHANNELS = 4;
/** The members' faintest G: the DR4 member samples stop at 20.5. */
const MEMBER_LIMIT_G = 20.5;
/** Most a Sun column of the Cloud's dust may lift a texel's light. */
const MOST_GAIN = 4;
/** Profiles reach this many sigmas into the region a ray marches. */
const REACH_SIGMAS = 4;
/** Riello et al. 2021, Table C.2: G − V in ascending powers of BP − RP. */
const G_MINUS_V = [-0.02704, 0.01424, -0.2156, 0.01426];
/** A0 to an optical depth in V. */
const TAU_PER_MAG = 0.4 * Math.LN10;

/** One Cloud in memory, with what the shaders take from its texels. */
export interface Cloud {
	name: string;
	entry: CloudMapEntry;
	/** Texels on a side; a half-size copy has half the file's. */
	size: number;
	/** Half floats, layer by layer, row (V) by row, then column (U). */
	texels: Uint16Array;
	/** Centre and axes on nest axes, the centre in pc. */
	centre: Vec3;
	u: Vec3;
	v: Vec3;
	n: Vec3;
	halfPc: number;
	/** Heights (pc, along `n`) between which the profiles hold their light and dust. */
	low: number;
	high: number;
	/** The dust follows the near profile in every texel, so a Sun column of it
	 *  keeps (1 − e^−τ) / τ of the light. */
	matched: boolean;
	/** G flux over V flux of the map's mean tint. */
	gPerV: number;
	/** Absolute G of the faintest member at the Cloud's distance. */
	memberLimit: number;
	/** Gain per channel that gives back the Galaxy's dust in front of the map. */
	foreground: Vec3;
}

/** A block of `clouds` the march cannot read is a format error. */
export function checkCloudMaps(entries: CloudMapEntries): void {
	const fail = (what: string) => {
		throw new NestFormatError(`glow metadata.json: clouds ${what}`);
	};
	const names = Object.keys(entries);
	if (names.length === 0) fail('empty');
	for (const name of names) {
		const e = entries[name];
		if (!Number.isInteger(e.size) || e.size < 2) fail(`${name} size`);
		if (!(e.half_kpc > 0)) fail(`${name} half_kpc`);
		if (!(e.outside_diffuse_share >= 0 && e.outside_diffuse_share < 1)) fail(`${name} share`);
		if (!(Number.isFinite(e.foreground_a0) && e.foreground_a0 >= 0)) fail(`${name} foreground_a0`);
		if (!Array.isArray(e.frame) || e.frame.length !== 4 || !e.frame.every(isVec3)) {
			fail(`${name} frame`);
		}
		if (JSON.stringify(e.layers) !== JSON.stringify(CLOUD_LAYERS)) fail(`${name} layers`);
	}
}

const isVec3 = (v: unknown): boolean =>
	Array.isArray(v) && v.length === 3 && v.every((x) => Number.isFinite(x));

const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const scaled = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];

let halfTable: Float32Array | null = null;

function halfFloats(): Float32Array {
	halfTable ??= Float32Array.from({ length: 65536 }, (_, i) => DataUtils.fromHalfFloat(i));
	return halfTable;
}

/** BP − RP of the star colour whose blue share B / (R + B) is `rgb`'s. */
function bpRpOfTint(rgb: Vec3): number {
	const share = rgb[2] / (rgb[0] + rgb[2]);
	const out: [number, number, number] = [0, 0, 0];
	let best = 0;
	let error = Infinity;
	for (let c = -0.3; c <= 3; c += 0.01) {
		planckianRgb(teffFromBpRp(c), out);
		const e = Math.abs(out[2] / (out[0] + out[2]) - share);
		if (e < error) [best, error] = [c, e];
	}
	return best;
}

/** The Cloud as the shaders read it, from its entry and its texels. */
export function cloudOf(
	name: string,
	entry: CloudMapEntry,
	size: number,
	texels: Uint16Array
): Cloud {
	const half = halfFloats();
	const plane = size * size * CHANNELS;
	const at = (layer: number, i: number, channel: number) =>
		half[texels[layer * plane + i * CHANNELS + channel]];
	let low = Infinity;
	let high = -Infinity;
	let matched = true;
	const tint: Vec3 = [0, 0, 0];
	for (let i = 0; i < size * size; i++) {
		const total = at(0, i, 0);
		const dust = at(1, i, 1);
		if (total > 0) {
			tint[0] += total * at(0, i, 2);
			tint[1] += total * at(0, i, 3);
			tint[2] += total * at(1, i, 0);
			const share = at(3, i, 0);
			for (const k of share > 0 ? (share < 1 ? [0, 2] : [0]) : [2]) {
				const h = at(2, i, k);
				const s = at(2, i, k + 1);
				low = Math.min(low, h - REACH_SIGMAS * s);
				high = Math.max(high, h + REACH_SIGMAS * s);
			}
		}
		if (dust > 0) {
			const h = at(1, i, 2);
			const s = at(1, i, 3);
			low = Math.min(low, h - REACH_SIGMAS * s);
			high = Math.max(high, h + REACH_SIGMAS * s);
		}
		if (at(1, i, 2) !== at(2, i, 0) || at(1, i, 3) !== at(2, i, 1)) matched = false;
	}
	const [c, u, v, n] = entry.frame;
	const centre = scaled(c, 1000);
	const bpRp = bpRpOfTint(tint);
	const gMinusV = G_MINUS_V.reduce((sum, a, k) => sum + a * bpRp ** k, 0);
	const distance = Math.hypot(...centre);
	// The Sun must stay outside the region a ray marches.
	const sunHeight = -dot(centre, n) / 1000;
	if (!(low > sunHeight)) throw new NestFormatError(`glow ${name}: profiles reach the Sun`);
	return {
		name,
		entry,
		size,
		texels,
		centre,
		u,
		v,
		n,
		halfPc: entry.half_kpc * 1000,
		low: low * 1000,
		high: high * 1000,
		matched,
		gPerV: 10 ** (-0.4 * gMinusV),
		memberLimit: MEMBER_LIMIT_G - 5 * Math.log10(distance / 10),
		foreground: K_RGB.map((k) => Math.exp(MAG_LN * k * entry.foreground_a0)) as Vec3
	};
}

/** Both Clouds' maps, checked against their entries. */
export async function fetchCloudMaps(token: string, entries: CloudMapEntries): Promise<Cloud[]> {
	return Promise.all(
		Object.entries(entries).map(async ([name, entry]) => {
			const container = await fetchExtrasolarFile(entry.path, token, {
				prefix: 'glow',
				priority: 'low'
			});
			if (container.kind !== KIND_VOLUME) {
				throw new NestFormatError(`glow ${entry.path}: kind ${container.kind}, not a volume`);
			}
			const info = container.info;
			const size = entry.size;
			if (
				info.getUint16(0, true) !== size ||
				info.getUint16(2, true) !== size ||
				info.getUint16(4, true) !== LAYERS ||
				info.getUint8(6) !== entry.texture
			) {
				throw new NestFormatError(`glow ${entry.path}: not the map its entry names`);
			}
			const texels = container.uint16('texels');
			if (texels.length !== LAYERS * size * size * CHANNELS) {
				throw new NestFormatError(`glow ${entry.path}: texel count`);
			}
			return cloudOf(name, entry, size, texels);
		})
	);
}

/** A copy at half the size, each texel the mean of four: the light Galaxy's. */
export function halfCloud(cloud: Cloud): Cloud {
	const half = halfFloats();
	const size = cloud.size >> 1;
	const from = cloud.texels;
	const out = new Uint16Array(LAYERS * size * size * CHANNELS);
	const row = cloud.size * CHANNELS;
	for (let layer = 0; layer < LAYERS; layer++) {
		const base = layer * cloud.size * row;
		const into = layer * size * size * CHANNELS;
		for (let y = 0; y < size; y++) {
			for (let x = 0; x < size; x++) {
				const a = base + 2 * y * row + 2 * x * CHANNELS;
				for (let c = 0; c < CHANNELS; c++) {
					const mean =
						0.25 *
						(half[from[a + c]] +
							half[from[a + CHANNELS + c]] +
							half[from[a + row + c]] +
							half[from[a + row + CHANNELS + c]]);
					out[into + (y * size + x) * CHANNELS + c] = DataUtils.toHalfFloat(mean);
				}
			}
		}
	}
	return { ...cloud, size, texels: out };
}

/** Bytes of a Cloud's texture on the GPU. */
export const cloudBytes = (cloud: Cloud): number => cloud.texels.byteLength;

/** Rows of a layer that upload in one frame. */
const UPLOAD_BYTES_PER_FRAME = 4 * 1024 * 1024;

/** The Clouds' 2D array textures, uploaded a few rows a frame. Three's
 *  materials read them through `external`. */
export class CloudTextures {
	readonly textures: WebGLTexture[];
	readonly external: ExternalTexture[];
	private next = 0;

	constructor(
		private readonly renderer: WebGLRenderer,
		readonly clouds: readonly Cloud[]
	) {
		const gl = renderer.getContext() as WebGL2RenderingContext;
		this.textures = clouds.map(({ size }) => {
			const texture = gl.createTexture();
			renderer.state.bindTexture(gl.TEXTURE_2D_ARRAY, texture);
			gl.texStorage3D(gl.TEXTURE_2D_ARRAY, 1, gl.RGBA16F, size, size, LAYERS);
			gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
			gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
			gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
			gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
			return texture;
		});
		this.external = this.textures.map((t) => new ExternalTexture(t));
	}

	get uploaded(): boolean {
		return this.next >= this.clouds.length * LAYERS * this.clouds[0].size;
	}

	/** Upload the next rows. */
	step(): void {
		const gl = this.renderer.getContext() as WebGL2RenderingContext;
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 2);
		gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
		gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
		let bytes = UPLOAD_BYTES_PER_FRAME;
		while (bytes > 0 && !this.uploaded) {
			const size = this.clouds[0].size;
			const perCloud = LAYERS * size;
			const k = Math.floor(this.next / perCloud);
			const layer = Math.floor((this.next % perCloud) / size);
			const y = this.next % size;
			const rowValues = size * CHANNELS;
			const rows = Math.min(Math.max(Math.floor(bytes / (2 * rowValues)), 1), size - y);
			this.renderer.state.bindTexture(gl.TEXTURE_2D_ARRAY, this.textures[k]);
			gl.texSubImage3D(
				gl.TEXTURE_2D_ARRAY,
				0,
				0,
				y,
				layer,
				size,
				rows,
				1,
				gl.RGBA,
				gl.HALF_FLOAT,
				this.clouds[k].texels,
				(layer * size + y) * rowValues
			);
			this.next += rows;
			bytes -= 2 * rows * rowValues;
		}
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
	}

	/** Upload what is left at once. */
	finish(): void {
		while (!this.uploaded) this.step();
	}

	dispose(): void {
		const gl = this.renderer.getContext() as WebGL2RenderingContext;
		for (const t of this.external) t.dispose();
		for (const t of this.textures) gl.deleteTexture(t);
	}
}

/** The mean over channels of the share of the light in stars fainter than each
 *  of `magnitudes`, evenly spaced: the glow's `fainter` table. */
export interface CloudFainter {
	magnitudes: number[];
	share: [number, number, number][];
}

/** The fainter share's mean over channels at `m`, as the GLSL reads it. */
function fainterAt(fainter: CloudFainter, m: number): number {
	const { magnitudes, share } = fainter;
	const first = magnitudes[0];
	const step = (magnitudes[magnitudes.length - 1] - first) / (magnitudes.length - 1);
	const at = Math.min(Math.max((m - first) / step, 0), magnitudes.length - 1.001);
	const i = Math.floor(at);
	const mean = (row: number[]) => (row[0] + row[1] + row[2]) / 3;
	return mean(share[i]) + (at - i) * (mean(share[i + 1]) - mean(share[i]));
}

/** Uniform names of the Clouds' textures. */
export const cloudSampler = (k: number): string => `uCloudMap${k}`;

/** GLSL shared by the march and the sky of the Clouds: the normal CDF, a
 *  Gaussian across a step, and a Cloud's frame. */
function commonGlsl(clouds: readonly Cloud[]): string {
	return /* glsl */ `
${clouds.map((_, k) => `uniform highp sampler2DArray ${cloudSampler(k)};`).join('\n')}

float cloudErf(float x) {
	float x2 = x * x;
	float t = x2 * (1.2732395 + 0.147 * x2) / (1.0 + 0.147 * x2);
	return sign(x) * sqrt(1.0 - exp(-t));
}

// The glow's channels sum to the light; the tint's largest channel is 1.
vec3 cloudTint(vec3 rgb) {
	return rgb / max(rgb.r + rgb.g + rgb.b, 1e-6);
}

float cloudPhi(float x) {
	return 0.5 + 0.5 * cloudErf(0.70710678 * x);
}

// Share of a Gaussian (height h, sigma s) between heights z0 and z1 of a step of
// length ds: its column along the step per unit of normal column.
float cloudAcross(float z0, float z1, float ds, float h, float s) {
	float dz = z1 - z0;
	if (abs(dz) < 0.1 * s) {
		float t = (0.5 * (z0 + z1) - h) / s;
		return exp(-0.5 * t * t) * 0.39894228 / s * ds;
	}
	return max((cloudPhi((z1 - h) / s) - cloudPhi((z0 - h) / s)) / dz, 0.0) * ds;
}
`;
}

/** The texel of a point p (pc, nest axes) of Cloud k as GLSL: `uv` and the
 *  point's height `z`; false where it is outside the map. */
function placeGlsl(cloud: Cloud, k: number): string {
	const cn = dot(cloud.centre, cloud.n);
	return /* glsl */ `
bool cloudPlace${k}(highp vec3 p, out highp vec2 uv, out highp float z) {
	highp float pn = dot(p, ${glslVec3(cloud.n)});
	z = pn - ${f(cn)};
	if (pn <= 0.0) return false;
	highp vec3 q = p * (${f(cn)} / pn) - ${glslVec3(cloud.centre)};
	uv = vec2(dot(q, ${glslVec3(cloud.u)}), dot(q, ${glslVec3(cloud.v)})) * ${f(1 / (2 * cloud.halfPc))} + 0.5;
	return all(greaterThanEqual(uv, vec2(0.0))) && all(lessThanEqual(uv, vec2(1.0)));
}`;
}

/**
 * The planes that bound where Cloud k holds light: its map's four edges,
 * extended along rays from the Sun, and the heights that hold its profiles.
 * Each is (n, c), with a point p inside where dot(n, p) + c >= 0.
 */
export function cloudPlanes(cloud: Cloud): [number, number, number, number][] {
	const { centre: c, u, v, n, halfPc: h } = cloud;
	const cross = (a: Vec3, b: Vec3): Vec3 => [
		a[1] * b[2] - a[2] * b[1],
		a[2] * b[0] - a[0] * b[2],
		a[0] * b[1] - a[1] * b[0]
	];
	const add = (a: Vec3, b: Vec3, k: number): Vec3 => [
		a[0] + k * b[0],
		a[1] + k * b[1],
		a[2] + k * b[2]
	];
	const sides = [
		cross(add(c, u, h), v),
		cross(add(c, u, -h), v),
		cross(add(c, v, h), u),
		cross(add(c, v, -h), u)
	].map((normal) => {
		const s = Math.sign(dot(normal, c)) / Math.hypot(...normal);
		return [normal[0] * s, normal[1] * s, normal[2] * s, 0] as [number, number, number, number];
	});
	const cn = dot(c, n);
	return [...sides, [n[0], n[1], n[2], -(cn + cloud.low)], [-n[0], -n[1], -n[2], cn + cloud.high]];
}

/** Corners of the region `cloudPlanes` bounds. */
export function cloudCorners(cloud: Cloud): Vec3[] {
	const { centre: c, u, v, n, halfPc: h } = cloud;
	const cn = dot(c, n);
	const out: Vec3[] = [];
	for (const z of [cloud.low, cloud.high]) {
		for (const [a, b] of [
			[-h, -h],
			[h, -h],
			[-h, h],
			[h, h]
		]) {
			const edge = [0, 1, 2].map((i) => c[i] + a * u[i] + b * v[i]) as Vec3;
			out.push(scaled(edge, (cn + z) / dot(edge, n)));
		}
	}
	return out;
}

/** GLSL of `cloudSpan{k}(o, d)`: where a ray is inside Cloud k's planes. */
function spanGlsl(cloud: Cloud, k: number): string {
	const clips = cloudPlanes(cloud)
		.map(
			([x, y, z, c]) => `
	a = dot(vec3(${f(x)}, ${f(y)}, ${f(z)}), o) + ${f(c)};
	b = dot(vec3(${f(x)}, ${f(y)}, ${f(z)}), d);
	if (abs(b) < 1e-9) { if (a < 0.0) return vec2(1.0, 0.0); }
	else if (b > 0.0) span.x = max(span.x, -a / b);
	else span.y = min(span.y, -a / b);`
		)
		.join('');
	return /* glsl */ `
highp vec2 cloudSpan${k}(highp vec3 o, highp vec3 d) {
	highp vec2 span = vec2(0.0, 1e30);
	highp float a;
	highp float b;${clips}
	return span;
}`;
}

/**
 * GLSL of `cloudLight(o, d, j, far, seen, column, cut)`: the light of the
 * Clouds along a ray from o (pc, nest axes) in direction d, as the glow's sum
 * holds it (flux of M = 0 at 10 pc per pc² and channel). `steps` steps a Cloud,
 * spaced as the log of the distance and moved by the jitter `j`. Past `far` the
 * Galaxy's dust dims it by `seen`, of `column` A0. `cut` is the apparent
 * magnitude under which the stars draw as dots; their share of the members'
 * light leaves the maps, as does the outlying members' share of the diffuse
 * light.
 */
export function cloudLightGlsl(
	clouds: readonly Cloud[],
	steps: number,
	fainter: CloudFainter
): string {
	const { magnitudes, share } = fainter;
	const first = magnitudes[0];
	const step = (magnitudes[magnitudes.length - 1] - first) / (magnitudes.length - 1);
	const entries = magnitudes.length;
	const marches = clouds.map((cloud, k) => {
		const cn = dot(cloud.centre, cloud.n);
		const limit = fainterAt(fainter, cloud.memberLimit);
		const kept = cloud.matched
			? /* glsl */ `mix(1.0 - 0.5 * tau, (1.0 - exp(-tau)) / max(tau, 1e-6), step(1e-3, tau))`
			: /* glsl */ `1.0 - (1.0 - exp(-tau)) * cloudPhi((h - hd) / sqrt(s * s + sd * sd))`;
		return /* glsl */ `
${placeGlsl(cloud, k)}
${spanGlsl(cloud, k)}

// Share of a Gaussian's light that the Cloud's dust lets through to the Sun:
// mixed through the light, or a sheet in front of part of it.
vec3 cloudKept${k}(vec3 tau, float h, float s, float hd, float sd) {
	return max(${kept}, vec3(${f(1 / MOST_GAIN)}));
}

vec3 cloudMarch${k}(highp vec3 o, highp vec3 d, float j, float far, vec3 seen, float column, float cut0) {
	highp vec2 span = cloudSpan${k}(o, d);
	if (span.y <= span.x) return vec3(0.0);
	float scale = max(span.x, 100.0);
	float lnq = log(1.0 + (span.y - span.x) / scale) / ${f(steps)};
	vec3 sum = vec3(0.0);
	vec3 through = vec3(1.0);
	float front = 0.0;
	float t0 = span.x;
	for (int i = 0; i <= ${steps}; i++) {
		float t1 = i < ${steps} ? min(span.x + scale * (exp((float(i) + j) * lnq) - 1.0), span.y) : span.y;
		float ds = t1 - t0;
		highp vec2 uv;
		highp float zm;
		highp vec3 p0 = o + d * t0;
		highp vec3 p1 = o + d * t1;
		if (ds > 0.0 && cloudPlace${k}(0.5 * (p0 + p1), uv, zm)) {
			vec4 a = textureLod(${cloudSampler(k)}, vec3(uv, 0.0), 0.0);
			vec4 b = textureLod(${cloudSampler(k)}, vec3(uv, 1.0), 0.0);
			if (a.r > 0.0 || b.g > 0.0) {
				vec4 c = textureLod(${cloudSampler(k)}, vec3(uv, 2.0), 0.0) * vec4(1000.0, 1000.0, 1000.0, 1000.0);
				vec2 e = textureLod(${cloudSampler(k)}, vec3(uv, 3.0), 0.0).rg;
				float z0 = dot(p0, ${glslVec3(cloud.n)}) - ${f(cn)};
				float z1 = dot(p1, ${glslVec3(cloud.n)}) - ${f(cn)};
				float hd = 1000.0 * b.b;
				float sd = 1000.0 * b.a;
				// The dust's column along the Sun's ray, and across this step.
				vec3 tauSun = ${glslVec3(K_RGB)} * (${f(TAU_PER_MAG)} * b.g);
				float dust = b.g * e.g * cloudAcross(z0, z1, ds, hd, sd);
				vec3 tau = ${glslVec3(K_RGB)} * (${f(TAU_PER_MAG)} * dust);
				vec3 emit = e.g * (e.r * cloudAcross(z0, z1, ds, c.x, c.y) / cloudKept${k}(tauSun, c.x, c.y, hd, sd)
					+ (1.0 - e.r) * cloudAcross(z0, z1, ds, c.z, c.w) / cloudKept${k}(tauSun, c.z, c.w, hd, sd));
				float s = 0.5 * (t0 + t1);
				bool behind = s >= far;
				float cut = cut0 - ${f(2 / MAG_LN)} * log(max(s, 1e-3) / 10.0)
					- ${f(K_G)} * ((behind ? column : 0.0) + front + 0.5 * dust);
				float faint = clamp((cloudFainter(cut) - ${f(limit)}) / ${f(1 - limit)}, 0.0, 1.0);
				float light = faint * a.g + (1.0 - (1.0 - faint) * ${f(cloud.entry.outside_diffuse_share)}) * (a.r - a.g);
				vec3 mean = mix(1.0 - 0.5 * tau, (1.0 - exp(-tau)) / max(tau, vec3(1e-6)), step(vec3(1e-3), tau));
				sum += light * cloudTint(vec3(a.b, a.a, b.r)) * emit * through * mean * (behind ? seen : vec3(1.0));
				through *= exp(-tau);
				front += dust;
			}
		}
		t0 = t1;
	}
	return sum * ${f(cloud.gPerV / 100)} * ${glslVec3(cloud.foreground)};
}`;
	});
	return /* glsl */ `
${commonGlsl(clouds)}
const float CLOUD_FAINTER[${entries}] = float[](${share.map((row) => f((row[0] + row[1] + row[2]) / 3)).join(', ')});

// Mean share over channels of the light in stars fainter than the absolute
// magnitude cut.
float cloudFainter(float cut) {
	float at = clamp((cut + ${f(-first)}) * ${f(1 / step)}, 0.0, ${(entries - 1.001).toFixed(3)});
	int i = int(at);
	return mix(CLOUD_FAINTER[i], CLOUD_FAINTER[i + 1], at - float(i));
}
${marches.join('\n')}

vec3 cloudLight(highp vec3 o, highp vec3 d, float j, float far, vec3 seen, float column, float cut) {
	return ${clouds.map((_, k) => `cloudMarch${k}(o, d, j, far, seen, column, cut)`).join(' + ')};
}
`;
}

/** Most Clouds whose dust the stars take. */
const DUST_CLOUDS = 2;

/** What the stars read of the Clouds' dust (`CLOUD_DUST_GLSL`). */
export interface CloudDustUniforms {
	uCloudMap0: IUniform<Texture | null>;
	uCloudMap1: IUniform<Texture | null>;
	/** Per Cloud, columns: centre and dot(centre, n), u and half size, v, n; pc. */
	uCloudFrame: IUniform<Matrix4[]>;
	uCloudCount: IUniform<number>;
	/** Share of the change that draws: the nest dust's. */
	uCloudShare: IUniform<number>;
	/** The camera on nest axes (pc). */
	uCloudCam: IUniform<Vector3>;
	/** Tree axes to nest axes. */
	uCloudAxes: IUniform<Matrix3>;
}

export function cloudDustUniforms(): CloudDustUniforms {
	return {
		uCloudMap0: { value: null },
		uCloudMap1: { value: null },
		uCloudFrame: { value: Array.from({ length: DUST_CLOUDS }, () => new Matrix4()) },
		uCloudCount: { value: 0 },
		uCloudShare: { value: 0 },
		uCloudCam: { value: new Vector3() },
		uCloudAxes: { value: new Matrix3() }
	};
}

/** Write this frame's Cloud dust into the star uniforms, at the nest dust's
 *  share, so it fades in and turns off with it: none without maps or the
 *  nest's axes. `camera` is on tree axes (pc). */
export function applyCloudDust(
	uniforms: CloudDustUniforms,
	textures: CloudTextures | null,
	dust: Pick<StarDust, 'frame' | 'share'> | null,
	camera: Vec3
): void {
	if (!textures || !dust?.frame || !(dust.share > 0)) {
		uniforms.uCloudCount.value = 0;
		uniforms.uCloudMap0.value = uniforms.uCloudMap1.value = null;
		return;
	}
	const clouds = textures.clouds.slice(0, DUST_CLOUDS);
	clouds.forEach(({ centre: c, u, v, n, halfPc }, k) => {
		uniforms.uCloudFrame.value[k].elements.splice(
			0,
			16,
			...[...c, dot(c, n), ...u, halfPc, ...v, 0, ...n, 0]
		);
	});
	uniforms.uCloudMap0.value = textures.external[0];
	uniforms.uCloudMap1.value = textures.external[1] ?? textures.external[0];
	uniforms.uCloudCount.value = clouds.length;
	uniforms.uCloudShare.value = dust.share;
	const [a, b, c] = dust.frame.rotation_to_icrs;
	uniforms.uCloudAxes.value.set(a[0], b[0], c[0], a[1], b[1], c[1], a[2], b[2], c[2]);
	uniforms.uCloudCam.value.set(...camera).applyMatrix3(uniforms.uCloudAxes.value);
}

/**
 * GLSL of `cloudDust(p)`: the change (A0) in the Clouds' dust in front of a
 * star at p (pc, nest axes) between the view from the camera and the view
 * from the Sun, which its catalogue magnitude holds. A texel's dust profile is
 * taken as flat, so a column goes as its height over the cosine of its ray,
 * held to a tenth of the Sun's. The camera's column is read at the texel where
 * its ray to the star is nearest the dust's height; where that is off the map
 * the ray meets none. From the Sun that is the star's own texel, so the change
 * is 0.
 */
export const CLOUD_DUST_GLSL = /* glsl */ `
uniform highp sampler2DArray uCloudMap0;
uniform highp sampler2DArray uCloudMap1;
uniform highp mat4 uCloudFrame[${DUST_CLOUDS}];
uniform int uCloudCount;
uniform float uCloudShare;
uniform highp vec3 uCloudCam;
uniform highp mat3 uCloudAxes;

float cloudDustPhi(float x) {
	float y = 0.70710678 * x;
	float y2 = y * y;
	float t = y2 * (1.2732395 + 0.147 * y2) / (1.0 + 0.147 * y2);
	return 0.5 + 0.5 * sign(y) * sqrt(1.0 - exp(-t));
}

// The dust layer (av, height, sigma) of Cloud k's texel under p; false off the map.
bool cloudDustTexel(int k, highp vec3 p, out vec4 b) {
	highp mat4 f = uCloudFrame[k];
	highp float pn = dot(p, f[3].xyz);
	if (pn <= 0.0) return false;
	highp vec3 q = p * (f[0].w / pn) - f[0].xyz;
	highp vec2 uv = vec2(dot(q, f[1].xyz), dot(q, f[2].xyz)) / (2.0 * f[1].w) + 0.5;
	if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0)))) return false;
	b = k == 0 ? textureLod(uCloudMap0, vec3(uv, 1.0), 0.0) : textureLod(uCloudMap1, vec3(uv, 1.0), 0.0);
	b.ba *= 1000.0;
	return b.g > 0.0;
}

highp float cloudDustOf(int k, highp vec3 p) {
	highp vec3 n = uCloudFrame[k][3].xyz;
	vec4 b;
	if (!cloudDustTexel(k, p, b)) return 0.0;
	highp float zp = dot(p, n) - uCloudFrame[k][0].w;
	highp float zc = dot(uCloudCam, n) - uCloudFrame[k][0].w;
	float sun = b.g * cloudDustPhi((zp - b.b) / b.a);
	highp float t = abs(zc - zp) > 1e-3 ? clamp((b.b - zp) / (zc - zp), 0.0, 1.0) : 0.0;
	highp vec3 x = p + (uCloudCam - p) * t;
	vec4 c;
	if (!cloudDustTexel(k, x, c)) return -sun;
	highp vec3 ray = p - uCloudCam;
	float mu = dot(x, n) / length(x);
	float cosine = max(abs(dot(ray, n)) / max(length(ray), 1e-6), 0.1 * mu);
	return c.g * mu * abs(cloudDustPhi((zp - c.b) / c.a) - cloudDustPhi((zc - c.b) / c.a)) / cosine - sun;
}

highp float cloudDust(highp vec3 p) {
	highp float sum = 0.0;
	for (int k = 0; k < ${DUST_CLOUDS}; k++) {
		if (k < uCloudCount) sum += cloudDustOf(k, p);
	}
	return uCloudShare * sum;
}
`;
