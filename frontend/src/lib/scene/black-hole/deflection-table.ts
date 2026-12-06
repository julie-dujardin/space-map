/**
 * The ray deflection table `D(e², u)` of a Schwarzschild black hole, after
 * Bruneton 2020 (arXiv 2010.08735), built in the browser at first use. The
 * lens shader reads it; `tableBend` reads it the same way on the CPU.
 *
 * Columns hold `e²`, in two halves that share no texel. The left half is
 * `e² < MU`, from the critical ray at column 0 to `e = 0` at column 255, and
 * stores `D / e`, which stays near 1 far from the hole. The right half is
 * `e² > MU`, from `e = ∞` at column 256 to the critical ray at column 511, and
 * stores `D`. Rows hold `u`: 0 at row 0; at the last row the apsis (left) or
 * the horizon (right).
 *
 * Adapted from black_hole_shader (https://github.com/ebruneton/black_hole_shader):
 * the two texture coordinate mappings (`GetRayDeflectionTextureUFromEsquare`,
 * `GetRayDeflectionTextureVFromEsquareAndU`) and the table's definition. The
 * split halves, the `D / e` scale, the integrator and the 16-bit layout are
 * not his.
 *
 * Copyright (c) 2020 Eric Bruneton
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * 1. Redistributions of source code must retain the above copyright notice, this
 * list of conditions and the following disclaimer.
 *
 * 2. Redistributions in binary form must reproduce the above copyright notice,
 * this list of conditions and the following disclaimer in the documentation
 * and/or other materials provided with the distribution.
 *
 * 3. Neither the name of the copyright holder nor the names of its contributors
 * may be used to endorse or promote products derived from this software without
 * specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
 * SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 * CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 * OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */
import {
	ClampToEdgeWrapping,
	DataTexture,
	DataUtils,
	FloatType,
	HalfFloatType,
	LinearFilter,
	RedFormat,
	RGFormat
} from 'three';
import { apsis, MU, orbitDeflections } from './geodesic.ts';

export const DEFLECTION_SIZE = 512;
/** Columns of one half. */
const SIDE = DEFLECTION_SIZE / 2;
/** Column coordinate `s = √(−ln(1 − w) / STEEP)`, with `w` the ratio of `e²`
 *  and `MU` that is under 1. `s` is 0.5 at the critical end of a half. */
export const DEFLECTION_STEEP = 50;
/** `1 − w` at the critical end. Rays nearer to critical read that column. */
export const DEFLECTION_CRITICAL_GAP = Math.exp(-DEFLECTION_STEEP / 4);
/** Stands for `e = 0` in the column that holds the limit of `D / e`. */
const E2_ZERO = 1e-14;

const ROOT_OUT = Math.sqrt(2 / 3);
const ROOT_IN = Math.sqrt(1 / 3);

/**
 * How the table is stored.
 * - `r32f`: one float. Linear filtering needs OES_texture_float_linear.
 * - `r16f`: one half float.
 * - `rg16f`: two half floats, the value's half float and what that left out.
 *   Their filtered sum is the filtered value, on a GPU that filters half
 *   floats in more than half-float precision.
 */
export type DeflectionFormat = 'r32f' | 'r16f' | 'rg16f';

/** The format every GPU filters. */
export const DEFLECTION_FORMAT: DeflectionFormat = 'rg16f';

/** The format the app uses on a GPU. `floatLinear`: whether it has
 *  OES_texture_float_linear. An NVIDIA GPU rounds a filtered half float to a
 *  half float, which leaves `rg16f` ten times the error of `r32f`. */
export function deflectionFormat(floatLinear: boolean): DeflectionFormat {
	return floatLinear ? 'r32f' : DEFLECTION_FORMAT;
}

let table: Float64Array | null = null;

/** The table's values, row by row from `u = 0`. */
export function deflectionTable(): Float64Array {
	if (table) return table;
	const size = DEFLECTION_SIZE;
	table = new Float64Array(size * size);
	const us = new Float64Array(size);
	for (let k = 0; k < SIDE; k++) {
		const s = (0.5 * k) / (SIDE - 1);
		const w = -Math.expm1(-DEFLECTION_STEEP * s * s);

		const below = k === 0 ? E2_ZERO : MU * w;
		const ua = apsis(below);
		for (let j = 0; j < size; j++) us[j] = ua * (1 - (1 - j / (size - 1)) ** 2);
		const left = orbitDeflections(below, us);
		const e = Math.sqrt(below);
		for (let j = 0; j < size; j++) table[j * size + SIDE - 1 - k] = left[j] / e;

		// Column 256 is a radial ray: no deflection.
		if (k === 0) continue;
		for (let j = 0; j < size; j++) {
			const x = (j / (size - 1)) * (ROOT_OUT + ROOT_IN) - ROOT_OUT;
			us[j] = Math.min(Math.max(2 / 3 + x * Math.abs(x), 0), 1);
		}
		const right = orbitDeflections(MU / w, us);
		for (let j = 0; j < size; j++) table[j * size + SIDE + k] = right[j];
	}
	return table;
}

const textures = new Map<DeflectionFormat, DataTexture>();

/** The table as a texture with linear filtering. One per format, never disposed. */
export function deflectionTexture(format: DeflectionFormat = DEFLECTION_FORMAT): DataTexture {
	let texture = textures.get(format);
	if (texture) return texture;
	const values = deflectionTable();
	const size = DEFLECTION_SIZE;
	if (format === 'r32f') {
		texture = new DataTexture(Float32Array.from(values), size, size, RedFormat, FloatType);
	} else {
		const channels = format === 'rg16f' ? 2 : 1;
		const data = new Uint16Array(values.length * channels);
		for (let i = 0; i < values.length; i++) {
			const high = DataUtils.toHalfFloat(values[i]);
			data[i * channels] = high;
			if (channels === 2) {
				data[i * 2 + 1] = DataUtils.toHalfFloat(values[i] - DataUtils.fromHalfFloat(high));
			}
		}
		texture = new DataTexture(
			data,
			size,
			size,
			channels === 2 ? RGFormat : RedFormat,
			HalfFloatType
		);
	}
	texture.magFilter = texture.minFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	textures.set(format, texture);
	return texture;
}

/** A filtered read of the table at texture coordinates in [0, 1]. */
export type DeflectionSampler = (x: number, y: number) => number;

/**
 * The GPU's read of the table in `format`: its stored precision, and a
 * bilinear filter whose weights have `weightBits` fraction bits (8 on current
 * GPUs; 0 for exact weights).
 */
export function deflectionSampler(format: DeflectionFormat, weightBits = 8): DeflectionSampler {
	const size = DEFLECTION_SIZE;
	const stored = Float64Array.from(deflectionTable(), (value) => {
		if (format === 'r32f') return Math.fround(value);
		const high = DataUtils.fromHalfFloat(DataUtils.toHalfFloat(value));
		if (format === 'r16f') return high;
		return high + DataUtils.fromHalfFloat(DataUtils.toHalfFloat(value - high));
	});
	const steps = weightBits > 0 ? 2 ** weightBits : 0;
	const split = (coordinate: number): [number, number] => {
		const at = Math.min(Math.max(coordinate * size - 0.5, 0), size - 1);
		const low = Math.min(Math.floor(at), size - 2);
		const weight = at - low;
		return [low, steps ? Math.round(weight * steps) / steps : weight];
	};
	return (x, y) => {
		const [i, wx] = split(x);
		const [j, wy] = split(y);
		const row = j * size + i;
		const near = stored[row] * (1 - wx) + stored[row + 1] * wx;
		const far = stored[row + size] * (1 - wx) + stored[row + size + 1] * wx;
		return near * (1 - wy) + far * wy;
	};
}

/** Column coordinate of a ratio `w` of `e²` and `MU`, as the shader has it. */
function columnS(w: number): number {
	const log = w < 0.01 ? w * (1 + w * (0.5 + w / 3)) : -Math.log(1 - w);
	return Math.min(Math.sqrt(log / DEFLECTION_STEEP), 0.5);
}

/** The apsis as the shader has it: a series where float32 loses the closed form. */
function shaderApsis(e2: number): number {
	const e = Math.sqrt(e2);
	if (e2 < 0.01) {
		return (
			e * (1 + e * (0.5 + e * (0.625 + e * (1 + e * (1.8046875 + e * (3.5 + e * 7.1220703125))))))
		);
	}
	return 1 / 3 + (2 / 3) * Math.sin(Math.asin(Math.min((2 * e2) / MU - 1, 1)) / 3);
}

/**
 * `bhMargin` of the lens shader: over 0 where the view ray escapes, 0 on the
 * shadow's edge. `u = 1 / r` of the observer; `sinPsi`, `cosPsi` of the angle
 * from the ray to the hole's centre.
 */
export function lensMargin(u: number, sinPsi: number, cosPsi: number): number {
	const barrier = u * u * (1 - u);
	const outside = u < 2 / 3 ? MU - barrier : barrier - MU;
	return outside * sinPsi * sinPsi - cosPsi * Math.abs(cosPsi) * barrier;
}

/**
 * `bhBend` of the lens shader, in double precision: the bend (rad) of a view
 * ray toward the hole, from the table as `sample` reads it. A captured ray
 * gets the bend of the shadow's edge, or 0 inbound under the photon sphere.
 */
export function tableBend(
	sample: DeflectionSampler,
	u: number,
	sinPsi: number,
	cosPsi: number
): number {
	const size = DEFLECTION_SIZE;
	const k = Math.sqrt(1 - u);
	const frame = Math.atan2((sinPsi * cosPsi * u) / (1 + k), sinPsi * sinPsi + k * cosPsi * cosPsi);
	const raw = (u * u * (1 - u)) / Math.max(sinPsi * sinPsi, 1e-24);
	const inbound = cosPsi > 0;
	if (u < 2 / 3 && (inbound || raw < MU)) {
		const e2 = Math.min(raw, MU);
		const x = 0.5 - (0.5 + (size - 2) * columnS(e2 / MU)) / size;
		const ua = shaderApsis(e2);
		const rho = Math.min(u / ua, 1);
		const short =
			(cosPsi * cosPsi * (1 - u)) / Math.max((1 + rho) * (1 - u) - sinPsi * sinPsi * ua, 1e-6);
		const v = 1 - Math.sqrt(Math.min(Math.max(short, 0), 1));
		const here = sample(x, (0.5 + (size - 1) * v) / size);
		const e = Math.sqrt(e2);
		if (!inbound) return here * e - frame;
		return (2 * sample(x, 1 - 0.5 / size) - here) * e - frame;
	}
	if (inbound) return 0;
	const e2 = Math.max(raw, MU);
	const x = 0.5 + (0.5 + (size - 2) * columnS(MU / e2)) / size;
	const offset = u < 2 / 3 ? -Math.sqrt(2 / 3 - u) : Math.sqrt(u - 2 / 3);
	const v = (ROOT_OUT + offset) / (ROOT_OUT + ROOT_IN);
	return sample(x, (0.5 + (size - 1) * v) / size) - frame;
}

/** A view ray on its orbit about the hole, as a ray that comes from far away. */
export interface TableOrbit {
	e2: number;
	/** Angle about the hole that the ray has swept when it reaches the observer. */
	here: number;
	/** That angle at its apsis; Infinity for a ray that ends in the hole. */
	apsis: number;
	/** The sense of the view ray along the orbit: 1 inward, -1 outward, 0 for
	 *  a ray that stays under the photon sphere. */
	sense: number;
}

/** `bhOrbit` of the lens shader, in double precision, from the table as
 *  `sample` reads it. */
export function tableOrbit(
	sample: DeflectionSampler,
	u: number,
	sinPsi: number,
	cosPsi: number
): TableOrbit {
	const size = DEFLECTION_SIZE;
	const e2 = (u * u * (1 - u)) / Math.max(sinPsi * sinPsi, 1e-24);
	const sense = cosPsi > 0 ? 1 : -1;
	const own = Math.atan2(u, Math.sqrt(e2) * Math.abs(cosPsi));
	if (e2 < MU) {
		if (u >= 2 / 3) return { e2, here: 0, apsis: Infinity, sense: 0 };
		const x = 0.5 - (0.5 + (size - 2) * columnS(e2 / MU)) / size;
		const ua = shaderApsis(e2);
		const rho = Math.min(u / ua, 1);
		const short =
			(cosPsi * cosPsi * (1 - u)) / Math.max((1 + rho) * (1 - u) - sinPsi * sinPsi * ua, 1e-6);
		const v = 1 - Math.sqrt(Math.min(Math.max(short, 0), 1));
		const e = Math.sqrt(e2);
		return {
			e2,
			here: sample(x, (0.5 + (size - 1) * v) / size) * e + own,
			apsis: sense > 0 ? sample(x, 1 - 0.5 / size) * e + Math.PI / 2 : Infinity,
			sense
		};
	}
	const x = 0.5 + (0.5 + (size - 2) * columnS(MU / e2)) / size;
	const offset = u < 2 / 3 ? -Math.sqrt(2 / 3 - u) : Math.sqrt(u - 2 / 3);
	const v = (ROOT_OUT + offset) / (ROOT_OUT + ROOT_IN);
	return { e2, here: sample(x, (0.5 + (size - 1) * v) / size) + own, apsis: Infinity, sense };
}
