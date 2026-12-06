/**
 * The inverse radius table `U(e, φ)` of a Schwarzschild black hole, after
 * Bruneton 2020 (arXiv 2010.08735), built in the browser at first use: the
 * inverse radius of a ray from infinity where it has swept `φ` about the
 * hole. The disk shader reads it to find where a view ray meets the disk's
 * plane; `tableInverseRadius` reads it the same way on the CPU.
 *
 * Columns hold `e / (e + DISK_E)`, from `e = 0` to the radial ray. Rows hold
 * `φ / diskSpan(e²)`. The value is `u / (e · sin φ)`, the ray's inverse radius
 * over a straight line's: 1 in row 0 and in both end columns, so a crossing
 * far from the hole keeps its relative precision.
 *
 * Adapted from black_hole_shader (https://github.com/ebruneton/black_hole_shader):
 * the table's definition and the bound `diskSpan` (`GetPhiUbFromEsquare`). The
 * column mapping, the stored ratio, the integrator and the 16-bit layout are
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
	HalfFloatType,
	LinearFilter,
	RGFormat
} from 'three';

/** Columns and rows: 5e-5 of the radius at worst, 1e-5 for 99% of the rays. */
export const DISK_TABLE_SIZE = 128;
/** `e` of the middle column, near the critical ray's `√MU`. */
export const DISK_E = 0.4;
/** Steps of the integrator between two rows. */
const STEPS = 16;

/**
 * Upper end of the table's rows for a ray: no less than the angle it has
 * swept at its apsis, or where it comes within 3 Schwarzschild radii,
 * whichever is first. A thin disk is never past either.
 */
export function diskSpan(e2: number): number {
	return (1 + e2) / (1 / 3 + 2 * e2 * Math.sqrt(e2));
}

let table: Float64Array | null = null;

/** The table's values, row by row from `φ = 0`. */
export function diskTable(): Float64Array {
	if (table) return table;
	const size = DISK_TABLE_SIZE;
	table = new Float64Array(size * size).fill(1);
	const pull = (u: number) => 1.5 * u * u - u;
	for (let i = 1; i < size - 1; i++) {
		const x = i / (size - 1);
		const e = (DISK_E * x) / (1 - x);
		const span = diskSpan(e * e);
		const h = span / ((size - 1) * STEPS);
		// Runge-Kutta on u″ = 3u²/2 − u from u = 0, u′ = e.
		let u = 0;
		let v = e;
		for (let j = 1; j < size; j++) {
			for (let k = 0; k < STEPS; k++) {
				const a1 = pull(u);
				const v2 = v + 0.5 * h * a1;
				const a2 = pull(u + 0.5 * h * v);
				const v3 = v + 0.5 * h * a2;
				const a3 = pull(u + 0.5 * h * v2);
				const v4 = v + h * a3;
				const a4 = pull(u + h * v3);
				u += (h / 6) * (v + 2 * v2 + 2 * v3 + v4);
				v += (h / 6) * (a1 + 2 * a2 + 2 * a3 + a4);
			}
			table[j * size + i] = u / (e * Math.sin((j / (size - 1)) * span));
		}
	}
	return table;
}

let texture: DataTexture | null = null;

/** The table as a texture with linear filtering: each value's half float and
 *  what that left out, whose filtered sum is the filtered value. Never disposed. */
export function diskTexture(): DataTexture {
	if (texture) return texture;
	const values = diskTable();
	const data = new Uint16Array(values.length * 2);
	for (let i = 0; i < values.length; i++) {
		const high = DataUtils.toHalfFloat(values[i]);
		data[i * 2] = high;
		data[i * 2 + 1] = DataUtils.toHalfFloat(values[i] - DataUtils.fromHalfFloat(high));
	}
	texture = new DataTexture(data, DISK_TABLE_SIZE, DISK_TABLE_SIZE, RGFormat, HalfFloatType);
	texture.magFilter = texture.minFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return texture;
}

/** A filtered read of the table at a column and a row coordinate in [0, 1]. */
export type DiskSampler = (x: number, y: number) => number;

/** The GPU's read of the table: its stored precision, and a bilinear filter
 *  whose weights have `weightBits` fraction bits (0 for exact weights). */
export function diskSampler(weightBits = 8): DiskSampler {
	const size = DISK_TABLE_SIZE;
	const stored = Float64Array.from(diskTable(), (value) => {
		const high = DataUtils.fromHalfFloat(DataUtils.toHalfFloat(value));
		return high + DataUtils.fromHalfFloat(DataUtils.toHalfFloat(value - high));
	});
	const steps = weightBits > 0 ? 2 ** weightBits : 0;
	const split = (coordinate: number): [number, number] => {
		const at = Math.min(Math.max(coordinate, 0), 1) * (size - 1);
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

/**
 * `bhDiskRadius` of the disk shader, in double precision: the inverse radius
 * of the ray `e2` where it has swept `phi` from far away. Past the table's
 * end it holds the end's value, which is inside 3 Schwarzschild radii; under
 * `phi = 0`, where the ray has left, it goes on below 0.
 */
export function tableInverseRadius(sample: DiskSampler, e2: number, phi: number): number {
	const e = Math.sqrt(e2);
	if (phi < 0) return e * Math.max(phi, -1);
	const span = diskSpan(e2);
	const at = Math.min(phi, span);
	return e * Math.sin(at) * sample(e / (e + DISK_E), at / span);
}
