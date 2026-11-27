/**
 * A tiling noise texture for the light Galaxy's detail, made on the client so
 * it costs no download. Red is fBm, for clumps; green is ridged fBm, for
 * filaments. A fixed seed keeps the Galaxy the same on every load.
 */

import {
	DataTexture,
	LinearFilter,
	LinearMipmapLinearFilter,
	NoColorSpace,
	RGBAFormat,
	RepeatWrapping,
	UnsignedByteType
} from 'three';

const SIZE = 256;

function rng(seed: number): () => number {
	let s = seed >>> 0;
	return () => {
		s = (s + 0x6d2b79f5) >>> 0;
		let t = s;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

/** Periodic value noise of `cells` lattice cells across the tile. */
function valueNoise(cells: number, random: () => number): Float32Array {
	const lattice = Float32Array.from({ length: cells * cells }, random);
	const out = new Float32Array(SIZE * SIZE);
	const fade = (t: number) => t * t * t * (t * (t * 6 - 15) + 10);
	for (let y = 0; y < SIZE; y++) {
		const gy = (y / SIZE) * cells;
		const y0 = Math.floor(gy);
		const ty = fade(gy - y0);
		const r0 = (y0 % cells) * cells;
		const r1 = ((y0 + 1) % cells) * cells;
		for (let x = 0; x < SIZE; x++) {
			const gx = (x / SIZE) * cells;
			const x0 = Math.floor(gx);
			const tx = fade(gx - x0);
			const c0 = x0 % cells;
			const c1 = (x0 + 1) % cells;
			const a = lattice[r0 + c0] + (lattice[r0 + c1] - lattice[r0 + c0]) * tx;
			const b = lattice[r1 + c0] + (lattice[r1 + c1] - lattice[r1 + c0]) * tx;
			out[y * SIZE + x] = a + (b - a) * ty;
		}
	}
	return out;
}

function normalise(v: Float32Array): void {
	let lo = Infinity;
	let hi = -Infinity;
	for (const x of v) {
		lo = Math.min(lo, x);
		hi = Math.max(hi, x);
	}
	for (let i = 0; i < v.length; i++) v[i] = (v[i] - lo) / (hi - lo);
}

export function detailNoise(): DataTexture {
	const random = rng(1977);
	const fbm = new Float32Array(SIZE * SIZE);
	const ridged = new Float32Array(SIZE * SIZE);
	let amp = 1;
	for (const cells of [4, 8, 16, 32, 64]) {
		const a = valueNoise(cells, random);
		const b = valueNoise(cells, random);
		for (let i = 0; i < fbm.length; i++) {
			fbm[i] += amp * a[i];
			ridged[i] += amp * (1 - Math.abs(2 * b[i] - 1)) ** 2;
		}
		amp *= 0.55;
	}
	normalise(fbm);
	normalise(ridged);
	const data = new Uint8Array(SIZE * SIZE * 4);
	for (let i = 0; i < fbm.length; i++) {
		data[i * 4] = fbm[i] * 255;
		data[i * 4 + 1] = ridged[i] * 255;
		data[i * 4 + 3] = 255;
	}
	const t = new DataTexture(data, SIZE, SIZE, RGBAFormat, UnsignedByteType);
	t.colorSpace = NoColorSpace;
	t.wrapS = t.wrapT = RepeatWrapping;
	t.magFilter = LinearFilter;
	t.minFilter = LinearMipmapLinearFilter;
	t.generateMipmaps = true;
	t.needsUpdate = true;
	return t;
}
