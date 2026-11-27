/**
 * Mips of the face-on maps, the mean of decoded values. The GPU's would be the
 * mean of log codes, where one empty texel drags a block down by decades: the
 * H II regions would fade as the camera backs off.
 */

import type { Pixels } from './png';

export interface Codec {
	decode(code: number): number;
	encode(value: number): number;
}

/** A channel stored as `faceon.py`'s `encode_log`: 0 is empty, then log10
 *  over `[lo, hi]`. Under the first code the shader ramps to 0, so does this. */
export function logCodec([lo, hi]: [number, number]): Codec {
	const least = 10 ** lo;
	const log2Of10 = Math.LN10 / Math.LN2;
	const lo2 = lo * log2Of10;
	const scale = 254 / ((hi - lo) * log2Of10);
	return {
		decode: (code) => (code === 0 ? 0 : 10 ** (lo + ((code - 1) / 254) * (hi - lo))),
		encode: (value) => {
			if (value < least) return Math.round(Math.max(value, 0) / least);
			return Math.min(1 + Math.round((Math.log2(value) - lo2) * scale), 255);
		}
	};
}

export const LINEAR_CODEC: Codec = {
	decode: (code) => code,
	encode: (value) => Math.round(value)
};

/** Every level of an RGBA map, fine first, as the GPU sizes them. */
export function mipChain(base: Pixels, codecs: Codec[]): Pixels[] {
	const levels = [base];
	for (let w = base.width, h = base.height; w > 1 || h > 1; ) {
		w = Math.max(w >> 1, 1);
		h = Math.max(h >> 1, 1);
		levels.push({ data: new Uint8Array(w * h * 4), width: w, height: h });
	}
	codecs.forEach((codec, channel) => {
		const lut = new Float32Array(256);
		for (let code = 0; code < 256; code++) lut[code] = codec.decode(code);
		let values: Float32Array | null = null;
		let sw = base.width;
		let sh = base.height;
		for (const level of levels.slice(1)) {
			const { width: w, height: h, data } = level;
			const next = new Float32Array(w * h);
			for (let y = 0; y < h; y++) {
				const y0 = Math.min(2 * y, sh - 1) * sw;
				const y1 = Math.min(2 * y + 1, sh - 1) * sw;
				for (let x = 0; x < w; x++) {
					const x0 = Math.min(2 * x, sw - 1);
					const x1 = Math.min(2 * x + 1, sw - 1);
					const a = y0 + x0;
					const b = y0 + x1;
					const c = y1 + x0;
					const d = y1 + x1;
					const sum = values
						? values[a] + values[b] + values[c] + values[d]
						: lut[base.data[a * 4 + channel]] +
							lut[base.data[b * 4 + channel]] +
							lut[base.data[c * 4 + channel]] +
							lut[base.data[d * 4 + channel]];
					next[y * w + x] = 0.25 * sum;
					data[(y * w + x) * 4 + channel] = codec.encode(0.25 * sum);
				}
			}
			values = next;
			sw = w;
			sh = h;
		}
	});
	return levels;
}
