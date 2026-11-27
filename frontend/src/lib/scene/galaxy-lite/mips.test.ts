import { deflateSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import { LINEAR_CODEC, logCodec, mipChain } from './mips';
import { decodePng } from './png';

function chunk(type: string, body: Uint8Array): Uint8Array {
	const out = new Uint8Array(12 + body.length);
	const view = new DataView(out.buffer);
	view.setUint32(0, body.length);
	out.set(
		[...type].map((c) => c.charCodeAt(0)),
		4
	);
	out.set(body, 8);
	return out;
}

/** An RGBA PNG whose rows use every filter, as an encoder may pick them. */
function png(width: number, height: number, data: Uint8Array): Uint8Array {
	const header = new Uint8Array(13);
	const view = new DataView(header.buffer);
	view.setUint32(0, width);
	view.setUint32(4, height);
	header.set([8, 6, 0, 0, 0], 8);
	const stride = width * 4;
	const raw = new Uint8Array(height * (stride + 1));
	for (let y = 0; y < height; y++) {
		const filter = y % 5;
		raw[y * (stride + 1)] = filter;
		for (let i = 0; i < stride; i++) {
			const at = y * stride + i;
			const a = i >= 4 ? data[at - 4] : 0;
			const b = y > 0 ? data[at - stride] : 0;
			const c = i >= 4 && y > 0 ? data[at - stride - 4] : 0;
			const p = a + b - c;
			const [pa, pb, pc] = [Math.abs(p - a), Math.abs(p - b), Math.abs(p - c)];
			const predictor = [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][
				filter
			];
			raw[y * (stride + 1) + 1 + i] = (data[at] - predictor) & 255;
		}
	}
	const parts = [
		new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]),
		chunk('IHDR', header),
		chunk('IDAT', deflateSync(raw)),
		chunk('IEND', new Uint8Array())
	];
	return Uint8Array.from(parts.flatMap((p) => [...p]));
}

describe('decodePng', () => {
	it('reads every channel as stored, alpha too', async () => {
		const data = Uint8Array.from({ length: 6 * 5 * 4 }, (_, i) => (i * 37 + (i >> 3)) & 255);
		const out = await decodePng(png(6, 5, data));
		expect([out.width, out.height]).toEqual([6, 5]);
		expect([...out.data]).toEqual([...data]);
	});
});

describe('mipChain', () => {
	const range: [number, number] = [-5, 0];
	const log = logCodec(range);

	it('keeps the mean light of a block with empty texels', () => {
		const code = log.encode(0.1);
		const data = new Uint8Array(16);
		data.set([code, 128, code, 255], 0);
		const [, level] = mipChain({ data, width: 2, height: 2 }, [
			log,
			LINEAR_CODEC,
			log,
			LINEAR_CODEC
		]);
		expect(log.decode(level.data[0]) / 0.025).toBeCloseTo(1, 1);
		expect(level.data[1]).toBe(32);
		expect(log.decode(level.data[2]) / 0.025).toBeCloseTo(1, 1);
		expect(level.data[3]).toBe(64);
	});

	it('sizes the levels as the GPU does', () => {
		const levels = mipChain({ data: new Uint8Array(8 * 4 * 4), width: 8, height: 4 }, [
			LINEAR_CODEC
		]);
		expect(levels.map((l) => [l.width, l.height])).toEqual([
			[8, 4],
			[4, 2],
			[2, 1],
			[1, 1]
		]);
	});

	it('ramps under the first code as the shader does', () => {
		expect(log.encode(0)).toBe(0);
		expect(log.encode(0.4e-5)).toBe(0);
		expect(log.encode(0.6e-5)).toBe(1);
		expect(log.encode(1)).toBe(255);
		for (const code of [1, 50, 200, 255]) expect(log.encode(log.decode(code))).toBe(code);
	});
});
