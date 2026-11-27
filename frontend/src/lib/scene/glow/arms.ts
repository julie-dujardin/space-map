/**
 * The young arms' light apart from the rest of the model's. The model light is
 * one channel, where the old disc drowns the arms face-on, so the look from
 * outside (`look.ts`) lifts the young light alone, as the light Galaxy does.
 * It reads that one's face-on map (`galaxy-lite/data.ts`), so the two tiers
 * lift the same arms.
 */

import type { WebGLRenderer } from 'three';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { LITE_PREFIX, fetchLiteMetadata } from '#lib/scene/galaxy-lite/data.ts';
import { decodePng } from '#lib/scene/galaxy-lite/png.ts';

/** The map's size: its texels are 39 pc, under the arms' width. */
const MAP_SIZE = '1024';

export interface GlowArms {
	size: number;
	/** The young light's code and the warp's, two bytes a texel. */
	codes: Uint8Array;
	half_pc: number;
	/** log10 of the young surface density at codes 1 and 255. */
	range: [number, number];
	warp_range_pc: number;
	colour: Vec3;
	r0_pc: number;
	z0_pc: number;
	sigma_pc: number;
	flare_start_pc: number;
	flare_slope: number;
}

/** The young arms' map, or null where the host has none: the glow then draws
 *  without the lift. */
export async function fetchGlowArms(): Promise<GlowArms | null> {
	try {
		const meta = await fetchLiteMetadata();
		const tier = meta?.tiers[MAP_SIZE];
		if (!meta || !tier) return null;
		const { file, channels } = tier.maps.a;
		const young = channels.indexOf('young');
		const warp = channels.indexOf('warp');
		const range = tier.log_ranges.young;
		if (young < 0 || warp < 0 || !range) return null;
		const res = await fetchWithTimeout(`${tilesBase()}/v1/${LITE_PREFIX}/${file}?v=${meta.token}`);
		if (!res.ok) return null;
		const png = await decodePng(new Uint8Array(await res.arrayBuffer()));
		const codes = new Uint8Array(png.width * png.height * 2);
		for (let i = 0; i < png.width * png.height; i++) {
			codes[2 * i] = png.data[4 * i + young];
			codes[2 * i + 1] = png.data[4 * i + warp];
		}
		const s = meta.shape;
		return {
			size: png.width,
			codes,
			half_pc: meta.half_pc,
			range,
			warp_range_pc: meta.warp_range_pc,
			colour: meta.colours.young,
			r0_pc: s.r0_pc,
			z0_pc: s.z0_pc,
			sigma_pc: s.young_sigma_pc,
			flare_start_pc: s.flare_start_pc,
			flare_slope: s.flare_slope
		};
	} catch {
		return null;
	}
}

export class ArmsTexture {
	readonly texture: WebGLTexture;

	constructor(
		private readonly renderer: WebGLRenderer,
		readonly arms: GlowArms
	) {
		const gl = renderer.getContext() as WebGL2RenderingContext;
		this.texture = gl.createTexture();
		renderer.state.bindTexture(gl.TEXTURE_2D, this.texture);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
		gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
		gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
		const { size, codes } = arms;
		gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG8, size, size, 0, gl.RG, gl.UNSIGNED_BYTE, codes);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
		renderer.state.unbindTexture();
	}

	dispose(): void {
		this.renderer.getContext().deleteTexture(this.texture);
	}
}

/**
 * GLSL of `armsLight(p, d, ds)`: the young arms' light per pc^3 and channel,
 * times `uYoung`, as the mean over a step of length `ds` along `d` about `p`
 * (pc from the Sun). The layer is thinner than a step from outside, so a read
 * at a point would take all of it or none.
 */
export function armsGlsl(arms: GlowArms): string {
	const { range } = arms;
	return /* glsl */ `
uniform highp sampler2D uArms;
uniform float uYoung;

float armsErf(float x) {
	float x2 = x * x;
	float t = x2 * (1.2732395 + 0.147 * x2) / (1.0 + 0.147 * x2);
	return sign(x) * sqrt(1.0 - exp(-t));
}

vec3 armsLight(highp vec3 p, vec3 d, float ds) {
	if (uYoung <= 0.0) return vec3(0.0);
	// Read where the step crosses the plane: at a slanted step's middle the
	// map would smear along the ray.
	float toPlane = abs(d.z) > 1e-3 ? clamp(-(p.z + ${glslFloat(arms.z0_pc)}) / d.z, -0.5 * ds, 0.5 * ds) : 0.0;
	highp vec2 g = p.xy + d.xy * toPlane - vec2(${glslFloat(arms.r0_pc)}, 0.0);
	if (any(greaterThan(abs(g), vec2(${glslFloat(arms.half_pc)})))) return vec3(0.0);
	vec2 code = textureLod(uArms, g * ${glslFloat(0.5 / arms.half_pc)} + 0.5, 0.0).rg * 255.0;
	// Under code 1 the density ramps to none, as the maps' reader has it.
	float surface = exp2((${glslFloat(range[0])} + max(code.r - 1.0, 0.0) * ${glslFloat((range[1] - range[0]) / 254)}) * 3.321928) * min(code.r, 1.0);
	float z = p.z + ${glslFloat(arms.z0_pc)} - (code.g * ${glslFloat(2 / 255)} - 1.0) * ${glslFloat(arms.warp_range_pc)};
	float sigma = ${glslFloat(arms.sigma_pc)} + ${glslFloat(arms.flare_slope)} * max(length(g) - ${glslFloat(arms.flare_start_pc)}, 0.0);
	float reach = 0.5 * abs(d.z) * ds;
	float k = 0.70710678 / sigma;
	float across = reach < 0.05 * sigma
		? exp(-0.5 * z * z / (sigma * sigma)) / (2.5066283 * sigma)
		: 0.25 * (armsErf((z + reach) * k) - armsErf((z - reach) * k)) / reach;
	return ${glslVec3(arms.colour)} * (uYoung * surface * across);
}
`;
}
