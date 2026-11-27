/**
 * A tile of blue noise for the march's jitter: each value once, from 0 to 1,
 * with neighbours far apart in value. Its error has no low frequencies, so the
 * composite's blur takes it out, where white noise leaves blotches of a few
 * texels in the dust and a gradient noise leaves stripes. It is made by
 * void and cluster (Ulichney 1993) from a fixed seed, so it is the same on
 * every page and a pose always gives the same pixels.
 */

export const BLUE_NOISE_SIZE = 64;
/** Width (texels) of the Gaussian that finds clusters and voids. */
const SIGMA = 1.5;
/** Share of texels in the first pattern. */
const START_SHARE = 0.1;

let made: Float32Array | null = null;

/** The tile, row by row, `BLUE_NOISE_SIZE` a side. */
export function blueNoise(): Float32Array {
	made ??= voidAndCluster(BLUE_NOISE_SIZE);
	return made;
}

/** A small seeded generator (mulberry32), so the tile does not change. */
function seeded(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

export function voidAndCluster(size: number): Float32Array {
	const n = size * size;
	const kernel = new Float64Array(n);
	for (let y = 0; y < size; y++) {
		for (let x = 0; x < size; x++) {
			const dx = Math.min(x, size - x);
			const dy = Math.min(y, size - y);
			kernel[y * size + x] = Math.exp(-(dx * dx + dy * dy) / (2 * SIGMA * SIGMA));
		}
	}
	const on = new Uint8Array(n);
	const energy = new Float64Array(n);
	const flip = (i: number, sign: number) => {
		on[i] = sign > 0 ? 1 : 0;
		const ix = i % size;
		const iy = (i - ix) / size;
		for (let y = 0; y < size; y++) {
			const row = ((y - iy + size) % size) * size;
			for (let x = 0; x < size; x++)
				energy[y * size + x] += sign * kernel[row + ((x - ix + size) % size)];
		}
	};
	// Tightest cluster: the most energy among set texels; largest void: the least
	// among the rest.
	const extreme = (set: number, most: boolean) => {
		let best = -1;
		for (let i = 0; i < n; i++) {
			if (on[i] !== set) continue;
			if (best < 0 || (most ? energy[i] > energy[best] : energy[i] < energy[best])) best = i;
		}
		return best;
	};
	const random = seeded(0x5eed);
	let count = 0;
	while (count < Math.round(n * START_SHARE)) {
		const i = Math.floor(random() * n);
		if (on[i]) continue;
		flip(i, 1);
		count++;
	}
	// Spread the first pattern until moving a texel no longer helps.
	for (;;) {
		const cluster = extreme(1, true);
		flip(cluster, -1);
		const space = extreme(0, false);
		flip(space, 1);
		if (space === cluster) break;
	}
	const start = on.slice();
	const startEnergy = energy.slice();
	const rank = new Float32Array(n);
	for (let left = count; left > 0; left--) {
		const cluster = extreme(1, true);
		flip(cluster, -1);
		rank[cluster] = left - 1;
	}
	on.set(start);
	energy.set(startEnergy);
	for (let filled = count; filled < n; filled++) {
		const space = extreme(0, false);
		flip(space, 1);
		rank[space] = filled;
	}
	for (let i = 0; i < n; i++) rank[i] = (rank[i] + 0.5) / n;
	return rank;
}
