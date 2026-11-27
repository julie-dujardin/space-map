/**
 * The bytes of an 8-bit RGBA PNG as stored. The maps hold codes in every
 * channel, alpha too, and a canvas premultiplies alpha, so it cannot read them.
 */

export interface Pixels {
	data: Uint8Array;
	width: number;
	height: number;
}

const SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10];

function paeth(a: number, b: number, c: number): number {
	const p = a + b - c;
	const pa = Math.abs(p - a);
	const pb = Math.abs(p - b);
	const pc = Math.abs(p - c);
	return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
}

async function inflate(parts: Uint8Array[]): Promise<Uint8Array> {
	const stream = new Blob(parts as BlobPart[])
		.stream()
		.pipeThrough(new DecompressionStream('deflate'));
	return new Uint8Array(await new Response(stream).arrayBuffer());
}

export async function decodePng(bytes: Uint8Array): Promise<Pixels> {
	if (SIGNATURE.some((v, i) => bytes[i] !== v)) throw new Error('not a PNG');
	const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
	let width = 0;
	let height = 0;
	const parts: Uint8Array[] = [];
	for (let at = 8; at + 8 <= bytes.length; ) {
		const length = view.getUint32(at);
		const type = String.fromCharCode(...bytes.subarray(at + 4, at + 8));
		const body = bytes.subarray(at + 8, at + 8 + length);
		if (type === 'IHDR') {
			width = view.getUint32(at + 8);
			height = view.getUint32(at + 12);
			const [depth, colour, , , interlace] = body.subarray(8, 13);
			if (depth !== 8 || colour !== 6 || interlace !== 0) {
				throw new Error(`PNG of depth ${depth}, colour type ${colour}: not 8-bit RGBA`);
			}
		} else if (type === 'IDAT') parts.push(body);
		else if (type === 'IEND') break;
		at += 12 + length;
	}
	const raw = await inflate(parts);
	const stride = width * 4;
	if (raw.length !== height * (stride + 1)) throw new Error('PNG data of the wrong length');
	const data = new Uint8Array(height * stride);
	const zero = new Uint8Array(stride);
	for (let y = 0; y < height; y++) {
		const filter = raw[y * (stride + 1)];
		const line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
		const row = data.subarray(y * stride, (y + 1) * stride);
		const up = y > 0 ? data.subarray((y - 1) * stride, y * stride) : zero;
		if (filter === 0) row.set(line);
		else if (filter === 1) {
			for (let i = 0; i < stride; i++) row[i] = line[i] + (i >= 4 ? row[i - 4] : 0);
		} else if (filter === 2) {
			for (let i = 0; i < stride; i++) row[i] = line[i] + up[i];
		} else if (filter === 3) {
			for (let i = 0; i < stride; i++)
				row[i] = line[i] + (((i >= 4 ? row[i - 4] : 0) + up[i]) >> 1);
		} else if (filter === 4) {
			for (let i = 0; i < 4; i++) row[i] = line[i] + up[i];
			for (let i = 4; i < stride; i++) row[i] = line[i] + paeth(row[i - 4], up[i], up[i - 4]);
		} else throw new Error(`PNG filter ${filter}`);
	}
	return { data, width, height };
}
