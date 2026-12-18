import { DataUtils, Object3D, RGBAFormat, RGFormat } from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	CARD_FADE_MS,
	CARD_FROM_PX,
	CARD_FULL_PX,
	GALAXY_CARD_SHADERS,
	GalaxyCards,
	MAP_FROM_TEXEL_PX,
	WARP_SPOKES,
	cardAxes,
	cardGeometry,
	cardImage,
	cardShare,
	cardSlot,
	CardFormatError,
	decodeCard,
	dustNodes,
	ringSheet,
	type CardAxes,
	type CardDust,
	type CardMeta,
	type CardRow
} from './galaxy-card';
import { DUST_RATIO, DUST_TRANSMISSION } from './__fixtures__/dust-ratio';
import { RING_MAP } from './__fixtures__/ring-map';
import { configureHost } from '#lib/host.ts';
import type { GalaxyImages } from '#lib/fetch/extrasolar/files.ts';
import { GALAXY_SPRITE_SHADERS, noRows } from './galaxy-sprite';
import { starUniforms } from './material';
import type { Vec3 } from './tree';

function meta(over: Partial<CardMeta> = {}): CardMeta {
	return {
		format: 1,
		token: 't',
		id: 7,
		kind: 'card',
		frame: 'disc',
		size: [2, 2],
		map_size: null,
		half_arcsec: [60, 60],
		position_angle: 30,
		inclination: 60,
		light: { log_range: [-2, 2] },
		colour: { range: [-0.2, 1.1] },
		distribution: 'non-commercial',
		source: 'Survey',
		credit: 'c',
		license: 'CC BY 4.0',
		credit_url: 'https://survey.test/terms',
		...over
	};
}

const DUST: CardDust = {
	height_ratio: 0.5,
	range: [0, 2],
	credits: [{ credit: 'd', license: 'l', credit_url: 'u' }]
};

const PIXELS = 'TEST-PIXELS:';

/** A stand-in for a WebP file: the metadata envelope as the EXIF chunk holds
 *  it, then the RGBA texels for the stub decoder of `stubDecoder`. */
function file(m: CardMeta, data: Uint8Array, size = m.size): Uint8Array {
	const body = JSON.stringify(m);
	const pixels = JSON.stringify({ size, data: [...data] });
	return new TextEncoder().encode(
		`RIFF\0\0\0\0WEBPEXIF SPACEMAP-META:v1:${body.length}:${body}${PIXELS}${pixels}`
	);
}

/** The options of each `createImageBitmap` call. */
let decodeOptions: (ImageBitmapOptions | undefined)[] = [];

/** A canvas whose 2D context reads back the texels of the stub bitmap drawn on it. */
class StubCanvas {
	width = 0;
	height = 0;
	getContext() {
		let drawn: { data: number[] } | null = null;
		return {
			globalCompositeOperation: 'source-over',
			drawImage: (bitmap: { data: number[] }) => (drawn = bitmap),
			getImageData: () => ({ data: Uint8ClampedArray.from(drawn!.data) })
		};
	}
}

/** `createImageBitmap` and `OffscreenCanvas` as a browser has them, reading `file`'s texels. */
function stubDecoder() {
	decodeOptions = [];
	vi.stubGlobal('createImageBitmap', async (blob: Blob, options?: ImageBitmapOptions) => {
		decodeOptions.push(options);
		if (blob.type !== 'image/webp') throw new Error(`type ${blob.type}`);
		const text = await blob.text();
		const at = text.indexOf(PIXELS);
		if (at < 0) throw new Error('cannot decode');
		const { size, data } = JSON.parse(text.slice(at + PIXELS.length));
		return { width: size[0], height: size[1], data, close: vi.fn() };
	});
	vi.stubGlobal('OffscreenCanvas', StubCanvas);
}

beforeEach(stubDecoder);

const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const unit = (a: Vec3): Vec3 => a.map((v) => v / Math.hypot(...a)) as Vec3;
const crossed = (a: Vec3, b: Vec3): Vec3 => [
	a[1] * b[2] - a[2] * b[1],
	a[2] * b[0] - a[0] * b[2],
	a[0] * b[1] - a[1] * b[0]
];

describe('decodeCard', () => {
	it('decodes the light codes on their log range and the colour on its range', async () => {
		const m = meta();
		// Codes 0 (none), 1 (the range's low end), 255 (its high end) and 128.
		const data = new Uint8Array([0, 0, 0, 255, 1, 255, 0, 255, 255, 51, 0, 255, 128, 102, 0, 255]);
		const out = await decodeCard(file(m, data));
		expect(out.meta.id).toBe(7);
		expect(out.light[0]).toBe(0);
		expect(out.light[1]).toBeCloseTo(1e-2, 6);
		expect(out.light[2]).toBeCloseTo(1e2, 3);
		expect(Math.log10(out.light[3])).toBeCloseTo(-2 + (127 / 254) * 4, 6);
		expect(out.colour[1]).toBeCloseTo(1.1, 6);
		expect(out.colour[3]).toBeCloseTo(-0.2 + 0.4 * 1.3, 6);
	});

	it('decodes a disc’s face-on A_V from blue as hi (blue / 255)², and none without dust', async () => {
		const data = new Uint8Array([1, 0, 0, 255, 1, 0, 255, 255, 1, 0, 128, 255, 1, 0, 51, 255]);
		const out = await decodeCard(file(meta({ dust: DUST }), data));
		expect(out.dust![0]).toBe(0);
		expect(out.dust![1]).toBeCloseTo(2, 6);
		expect(out.dust![2]).toBeCloseTo(2 * (128 / 255) ** 2, 6);
		expect(out.dust![3]).toBeCloseTo(2 * 0.04, 6);
		expect((await decodeCard(file(meta(), data))).dust).toBeNull();
	});

	it('refuses an image whose size is not its metadata’s', async () => {
		const m = meta();
		await expect(decodeCard(file(m, new Uint8Array(16)))).resolves.toBeTruthy();
		await expect(decodeCard(file(m, new Uint8Array(16), [1, 4]))).rejects.toThrow();
	});

	it('decodes as WebP with no colour conversion and no premultiplied alpha', async () => {
		await decodeCard(file(meta(), new Uint8Array(16)));
		expect(decodeOptions).toEqual([{ premultiplyAlpha: 'none', colorSpaceConversion: 'none' }]);
	});

	it('reads formats 1 and 2, a warped disc’s, and refuses any other', async () => {
		const rings: CardMeta['rings'] = [
			[0, 30, 60],
			[60, 30, 60]
		];
		const two = await decodeCard(file(meta({ format: 2, rings }), new Uint8Array(16)));
		expect(two.meta.rings).toEqual(rings);
		await expect(decodeCard(file(meta({ format: 3 }), new Uint8Array(16)))).rejects.toBeInstanceOf(
			CardFormatError
		);
	});

	it('takes a file the browser cannot decode as a format error', async () => {
		const bytes = file(meta(), new Uint8Array(16));
		const cut = bytes.subarray(0, new TextDecoder().decode(bytes).indexOf(PIXELS));
		await expect(decodeCard(cut)).rejects.toBeInstanceOf(CardFormatError);
	});

	describe('with no 2D OffscreenCanvas (Safari before 16.4)', () => {
		afterEach(() => vi.unstubAllGlobals());

		it('reads the texels back through a canvas of the page', async () => {
			const made: StubCanvas[] = [];
			vi.stubGlobal('OffscreenCanvas', undefined);
			vi.stubGlobal('document', {
				createElement: (tag: string) => {
					expect(tag).toBe('canvas');
					made.push(new StubCanvas());
					return made.at(-1);
				}
			});
			const data = new Uint8Array([0, 0, 0, 255, 255, 255, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255]);
			const out = await decodeCard(file(meta(), data));
			expect(made.map((c) => [c.width, c.height])).toEqual([[2, 2]]);
			expect(out.light[1]).toBeCloseTo(1e2, 3);
		});
	});
});

describe('cardImage', () => {
	const half = (v: number) => DataUtils.fromHalfFloat(v);
	type Mip = { data: Uint16Array; width: number; height: number };

	it('keeps the light in every mip and weights the colour by light', () => {
		const light = new Float32Array([4, 0, 0, 1, 2, 2, 0, 0, 0]);
		const colour = new Float32Array([1, 0.5, 0.5, 0, 0.2, 0.2, 0, 0, 0]);
		const image = cardImage({ meta: meta({ size: [3, 3] }), light, colour, dust: null });
		expect(image.sum).toBeCloseTo(9 / 4, 6);
		const mips = image.texture.mipmaps as Mip[];
		expect(mips.map((m) => [m.width, m.height])).toEqual([
			[3, 3],
			[1, 1]
		]);
		// The 1 × 1 mip is the mean of all nine texels, none dropped.
		const top = mips[1].data;
		expect(half(top[0])).toBeCloseTo(9 / 4 / 9, 3);
		const weighted = 1 * 1 + 0.25 * 0 + 0.5 * 0.2 + 0.5 * 0.2;
		expect(half(top[1]) / half(top[0])).toBeCloseTo(weighted / (9 / 4), 2);
	});

	it('weights a disc’s dust by light in its own channel, and keeps RG without dust', () => {
		const light = new Float32Array([4, 0, 0, 1, 2, 2, 0, 0, 0]);
		const colour = new Float32Array(9);
		const dust = new Float32Array([1, 9, 9, 3, 0.5, 0.5, 9, 9, 9]);
		const m = meta({ size: [3, 3] });
		const image = cardImage({ meta: m, light, colour, dust });
		expect(image.texture.format).toBe(RGBAFormat);
		const [base, top] = image.texture.mipmaps as Mip[];
		expect(half(base.data[4 * 3 + 2]) / half(base.data[4 * 3])).toBeCloseTo(3, 2);
		// The 1 × 1 mip: the light-weighted mean, the dark texels' none.
		const weighted = (4 * 1 + 1 * 3 + 2 * 0.5 + 2 * 0.5) / 9;
		expect(half(top.data[2]) / half(top.data[0])).toBeCloseTo(weighted, 2);
		const plain = cardImage({ meta: m, light, colour, dust: null });
		expect(plain.texture.format).toBe(RGFormat);
		expect(plain.bytes).toBe(image.bytes / 2);
	});

	it('keeps the light and the centre of an odd side through the mips', () => {
		// 7 × 1: one bright texel in the middle, one at each end.
		const light = new Float32Array([1, 0, 0, 2, 0, 0, 1]);
		const image = cardImage({
			meta: meta({ size: [7, 1] }),
			light,
			colour: new Float32Array(7),
			dust: null
		});
		const mips = image.texture.mipmaps as Mip[];
		expect(mips.map((m) => m.width)).toEqual([7, 3, 1]);
		for (const mip of mips) {
			const values = [...mip.data].filter((_, k) => k % 2 === 0).map(half);
			// Each texel the mean of 7 / width base texels: the sum over the base holds.
			const sum = values.reduce((a, b) => a + b, 0) * (7 / mip.width);
			expect(sum).toBeCloseTo(image.sum, 2);
			// Symmetric about the middle.
			values.forEach((v, k) => expect(v).toBeCloseTo(values[values.length - 1 - k], 3));
		}
	});
});

describe('cardAxes', () => {
	const at: Vec3 = [3, -4, 5];
	const sight = unit(at);
	const north = unit([0, 1, 2].map((k) => [0, 0, 1][k] - sight[2] * sight[k]) as Vec3);
	const east: Vec3 = [
		north[1] * sight[2] - north[2] * sight[1],
		north[2] * sight[0] - north[0] * sight[2],
		north[0] * sight[1] - north[1] * sight[0]
	];
	/** A shape row's normal as `structure.py` builds it. */
	const rowNormal = (pa: number, i: number, near: number): Vec3 => {
		const [p, t] = [(pa * Math.PI) / 180, (i * Math.PI) / 180];
		return [0, 1, 2].map(
			(k) =>
				-Math.cos(t) * sight[k] -
				near * Math.sin(t) * (-Math.sin(p) * north[k] + Math.cos(p) * east[k])
		) as Vec3;
	};
	const onSky = (y: Vec3) => y.map((v, k) => v - dot(y, sight) * sight[k]) as Vec3;

	it('puts a disc in its row’s plane: x on the major axis, y foreshortened by cos i on the sky', () => {
		const m = meta({ position_angle: 30, inclination: 60, half_arcsec: [100, 100] });
		const normal = rowNormal(30, 60, 1);
		const axes = cardAxes(m, at, normal, false);
		const half = 100 * (Math.PI / 648_000) * Math.hypot(...at);
		expect(Math.hypot(...axes.x)).toBeCloseTo(half, 9);
		expect(Math.hypot(...axes.y)).toBeCloseTo(half, 9);
		expect(dot(axes.x, axes.y)).toBeCloseTo(0, 12);
		expect(dot(axes.x, sight)).toBeCloseTo(0, 12);
		expect(dot(axes.normal, normal)).toBeCloseTo(1, 12);
		// Its vertices' normals (0, 0, 1) take the row's.
		expect(dot(axes.z, normal)).toBeCloseTo(1, 12);
		// y seen from Earth: cos i of its length, across the major axis.
		expect(Math.hypot(...onSky(axes.y))).toBeCloseTo(half * 0.5, 9);
	});

	it('takes the plane of the row whichever its near side, the image seen from Earth the same', () => {
		const m = meta();
		const a = cardAxes(m, at, rowNormal(30, 60, 1), false);
		const b = cardAxes(m, at, rowNormal(30, 60, -1), false);
		expect(dot(b.normal, rowNormal(30, 60, -1))).toBeCloseTo(1, 12);
		onSky(b.y).forEach((v, k) => expect(v).toBeCloseTo(onSky(a.y)[k], 9));
		expect(dot(b.y, sight)).toBeCloseTo(-dot(a.y, sight), 9);
	});

	it('brings a position angle a little off the row’s into its plane', () => {
		const normal = rowNormal(30, 60, 1);
		const axes = cardAxes(meta({ position_angle: 31 }), at, normal, false);
		expect(dot(axes.x, normal)).toBeCloseTo(0, 12);
		expect(dot(axes.y, normal)).toBeCloseTo(0, 12);
	});

	it('puts a warped disc’s vertices on the sky’s axes, its near side the row’s', () => {
		const rings: CardMeta['rings'] = [
			[0, 30, 60],
			[50, 30, 60],
			[100, 40, 70]
		];
		const k = (Math.PI / 648_000) * Math.hypot(...at);
		for (const near of [1, -1]) {
			const axes = cardAxes(meta({ rings }), at, rowNormal(30, 60, near), false);
			east.forEach((v, j) => expect(axes.x[j]).toBeCloseTo(v * k, 9));
			north.forEach((v, j) => expect(axes.y[j]).toBeCloseTo(v * k, 9));
			sight.forEach((v, j) => expect(axes.z[j]).toBeCloseTo(v * k, 9));
			expect(axes.near).toBe(near);
			expect(dot(axes.normal, rowNormal(30, 60, near))).toBeCloseTo(1, 12);
		}
		// A sky card takes no rings.
		const sky = cardAxes(meta({ rings, frame: 'sky' }), at, [0, 0, 1], false);
		expect(Math.hypot(...sky.z)).toBe(0);
	});

	it('lays a warped disc flat in its row’s plane inside the reference radius', () => {
		const rings: CardMeta['rings'] = [
			[0, 30, 60],
			[50, 30, 60],
			[100, 40, 70]
		];
		for (const near of [1, -1]) {
			const flat = cardAxes(meta({ half_arcsec: [100, 100] }), at, rowNormal(30, 60, near), false);
			const m = meta({ rings, half_arcsec: [100, 100] });
			const axes = cardAxes(m, at, rowNormal(30, 60, near), false);
			const geometry = cardGeometry(m, axes, false);
			const position = geometry.getAttribute('position');
			const uv = geometry.getAttribute('uv');
			let inside = 0;
			for (let v = 0; v < uv.count; v++) {
				const [x, y] = [2 * uv.getX(v) - 1, 2 * uv.getY(v) - 1];
				if (Math.hypot(x, y) * 100 > 50 * (1 + 1e-6)) continue;
				inside++;
				// Arcsec at the galaxy, float32 vertices of a disc 100″ across.
				const k = (Math.PI / 648_000) * Math.hypot(...at);
				const want = flat.x.map((a, j) => (x * a + y * flat.y[j]) / k);
				const got = axes.x.map(
					(a, j) =>
						(position.getX(v) * a + position.getY(v) * axes.y[j] + position.getZ(v) * axes.z[j]) / k
				);
				want.forEach((w, j) => expect(got[j]).toBeCloseTo(w, 3));
			}
			expect(inside).toBeGreaterThan(WARP_SPOKES);
		}
	});

	it('faces an edge-on card, or an elliptical’s, to Earth', () => {
		const axes = cardAxes(meta({ frame: 'sky', half_arcsec: [100, 20] }), at, [0, 0, 1], false);
		expect(dot(axes.normal, sight)).toBeCloseTo(-1, 12);
		expect(Math.hypot(...axes.y) / Math.hypot(...axes.x)).toBeCloseTo(0.2, 9);
		// An elliptical's vector is its major axis, never a normal.
		const round = cardAxes(meta(), at, unit(onSky([1, 0, 0])), true);
		expect(dot(round.normal, sight)).toBeCloseTo(-1, 12);
	});
});

describe('ringSheet', () => {
	const ringPoint = (rings: CardMeta['rings'] & {}, x: number, y: number, near: number) =>
		ringSheet(rings, near)(x, y).point;

	it('places each disc point where the bake’s ring_map took its light', () => {
		for (const { rings, points } of RING_MAP) {
			for (const [x, y, east, north] of points) {
				const [e, n] = ringPoint(rings, x, y, 1);
				expect(e).toBeCloseTo(east, 4);
				expect(n).toBeCloseTo(north, 4);
			}
		}
	});

	it('keeps the sky area of a unit of disc the bake weighted its texels by', () => {
		const h = 1e-3;
		for (const { rings, points } of RING_MAP) {
			for (const [x, y, , , area] of points) {
				const d = (dx: number, dy: number) => {
					const [a, b] = [ringPoint(rings, x + dx, y + dy, 1), ringPoint(rings, x - dx, y - dy, 1)];
					return [(a[0] - b[0]) / (2 * h), (a[1] - b[1]) / (2 * h)];
				};
				const [dX, dY] = [d(h, 0), d(0, h)];
				expect(dX[1] * dY[0] - dX[0] * dY[1]).toBeCloseTo(area, 4);
			}
		}
	});

	it('gives the sheet’s normal, whose sight component is the bake’s sky area', () => {
		for (const { rings, points } of RING_MAP) {
			for (const [x, y, , , area] of points) {
				const n = ringSheet(rings, 1)(x, y).normal;
				expect(Math.abs(n[2])).toBeCloseTo(area, 5);
				// Square to the sheet: along both of its directions near the point.
				for (const [dx, dy] of [
					[0.1, 0],
					[0, 0.1]
				]) {
					const [a, b] = [ringPoint(rings, x + dx, y + dy, 1), ringPoint(rings, x - dx, y - dy, 1)];
					const along = unit([0, 1, 2].map((k) => a[k] - b[k]) as Vec3);
					expect(dot(along, unit(n))).toBeCloseTo(0, 2);
				}
			}
		}
	});

	it('keeps each point at its radius in its ring’s plane, the near side toward Earth', () => {
		const { rings } = RING_MAP[0];
		for (const [x, y] of RING_MAP[0].points) {
			const near = ringPoint(rings, x, y, 1);
			const far = ringPoint(rings, x, y, -1);
			expect(Math.hypot(...near)).toBeCloseTo(Math.hypot(x, y), 6);
			expect(far[2]).toBeCloseTo(-near[2], 9);
			// +y is the side of the sky's minor axis: nearer (toward Earth) with near +1.
			if (y > 0) expect(near[2]).toBeLessThan(0);
		}
	});
});

describe('cardGeometry', () => {
	const at: Vec3 = [3, -4, 5];
	const flat = (m: CardMeta): CardAxes => cardAxes(m, at, unit([3, -4, -5]), false);

	it('keeps a card with no rings on its quad, with its normal only where dust dims it', () => {
		const geometry = cardGeometry(meta(), flat(meta()), false);
		expect([...geometry.getAttribute('position').array]).toEqual([
			-1, -1, 0, 1, -1, 0, -1, 1, 0, 1, 1, 0
		]);
		expect([...geometry.getAttribute('uv').array]).toEqual([0, 0, 1, 0, 0, 1, 1, 1]);
		expect([...geometry.getIndex()!.array]).toEqual([0, 1, 2, 2, 1, 3]);
		expect(geometry.getAttribute('normal')).toBeUndefined();
		const dusty = meta({ dust: DUST });
		expect([...cardGeometry(dusty, flat(dusty), false).getAttribute('normal').array]).toEqual([
			0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1
		]);
		expect(cardGeometry(dusty, flat(dusty), true).getAttribute('normal')).toBeUndefined();
	});

	it('gives a warped card with dust the normal of its sheet at each vertex', () => {
		const { rings } = RING_MAP[1];
		const m = meta({ rings, half_arcsec: [2450.278, 2450.278], dust: DUST });
		const geometry = cardGeometry(m, { ...flat(m), near: -1 }, false);
		const [p, uv, n] = ['position', 'uv', 'normal'].map((name) => geometry.getAttribute(name));
		const sheet = ringSheet(rings, -1);
		for (let v = 0; v < p.count; v += 7) {
			const [x, y] = [uv.getX(v), uv.getY(v)].map((c) => (2 * c - 1) * 2450.278);
			// A vertex on a ring has the normal of either side.
			if (rings.some(([r]) => Math.abs(Math.hypot(x, y) - r) < 0.01)) continue;
			const { point, normal } = sheet(x, y);
			[p.getX(v), p.getY(v), p.getZ(v)].forEach((c, k) => expect(c).toBeCloseTo(point[k], 2));
			[n.getX(v), n.getY(v), n.getZ(v)].forEach((c, k) => expect(c).toBeCloseTo(normal[k], 5));
		}
		expect(cardGeometry(meta({ rings }), flat(m), false).getAttribute('normal')).toBeUndefined();
	});

	it('covers a warped map to its edge, each triangle the sky area of its texels', () => {
		for (const { name, rings, points } of RING_MAP) {
			const half = name === 'M31' ? 7921.684 : 2450.278;
			const m = meta({ rings, half_arcsec: [half, half], position_angle: rings[0][1] });
			const geometry = cardGeometry(m, { ...flat(m), near: 1 }, false);
			const p = geometry.getAttribute('position');
			const uv = geometry.getAttribute('uv');
			const index = geometry.getIndex()!;
			const disc = (v: number) => [(2 * uv.getX(v) - 1) * half, (2 * uv.getY(v) - 1) * half];
			let covered = 0;
			const found = new Map<number, number>();
			for (let t = 0; t < index.count; t += 3) {
				const [a, b, c] = [index.getX(t), index.getX(t + 1), index.getX(t + 2)];
				const [da, db, dc] = [disc(a), disc(b), disc(c)];
				const cross = (u: number[], v: number[], w: number[]) =>
					(v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0]);
				const area = cross(da, db, dc);
				covered += Math.abs(area) / 2;
				if (Math.abs(area) < 1e-3) continue;
				const sky = (v: number) => [p.getX(v), p.getY(v)];
				const skyArea = cross(sky(a), sky(b), sky(c));
				points.forEach(([x, y], k) => {
					const q = [x, y];
					const sides = [cross(da, db, q), cross(db, dc, q), cross(dc, da, q)];
					if (sides.every((s) => s * area >= 0)) found.set(k, -skyArea / area);
				});
			}
			expect(covered / (4 * half * half)).toBeCloseTo(1, 6);
			for (let v = 0; v < uv.count; v++) {
				expect(uv.getX(v)).toBeGreaterThanOrEqual(-1e-6);
				expect(uv.getX(v)).toBeLessThanOrEqual(1 + 1e-6);
			}
			// Every point in the map lies in a triangle whose sky area per disc
			// area is the bake's, to the change of the map across a triangle.
			points.forEach(([x, y, , , area], k) => {
				if (Math.max(Math.abs(x), Math.abs(y)) > half * 0.999) return;
				expect(found.get(k)! / area).toBeCloseTo(1, 1);
			});
		}
	});
});

describe('cardShare', () => {
	const at: Vec3 = [0, 0, 1];
	const axes = cardAxes(meta({ inclination: 0 }), at, [0, 0, -1], false);
	const facing: Vec3 = [0, 0, 1];

	it('takes the light from CARD_FROM_PX to CARD_FULL_PX, after the fade-in', () => {
		expect(cardShare('disc', CARD_FROM_PX, facing, axes, facing, 1e9)).toBe(0);
		expect(cardShare('disc', CARD_FULL_PX, facing, axes, facing, 1e9)).toBe(1);
		expect(cardShare('disc', CARD_FULL_PX, facing, axes, facing, 0)).toBe(0);
		expect(cardShare('disc', CARD_FULL_PX, facing, axes, facing, CARD_FADE_MS)).toBe(1);
	});

	it('hands a disc back to the sprite near edge-on, an edge-on card off Earth’s sight', () => {
		const tilted = (deg: number): Vec3 => [
			Math.sin((deg * Math.PI) / 180),
			0,
			Math.cos((deg * Math.PI) / 180)
		];
		expect(cardShare('disc', 100, tilted(60), axes, facing, 1e9)).toBe(1);
		expect(cardShare('disc', 100, tilted(85), axes, facing, 1e9)).toBe(0);
		expect(cardShare('sky', 100, tilted(5), axes, facing, 1e9)).toBe(1);
		expect(cardShare('sky', 100, tilted(30), axes, facing, 1e9)).toBe(0);
	});
});

describe('dust', () => {
	interface ShaderDust {
		dustTransmission(depth: number): number;
		dustRatio(tau: number, sheet: Vec3, toCamera: Vec3, toEarth: Vec3): number;
	}

	/** The fragment shader's dust code as it ships, run as JavaScript on the
	 *  nodes of `heightRatio`. */
	function shaderDust(heightRatio: number): ShaderDust {
		const fragment = GALAXY_CARD_SHADERS.fragment;
		const from = fragment.indexOf('uniform float uDustNodes[8];');
		const code = fragment
			.slice(fragment.indexOf('\n', from), fragment.indexOf('#endif', from))
			.replace(/\b(?:float|vec3)\s+(\w+)\s*\(/g, 'function $1(')
			.replace(/\b(?:float|vec3)\s+(\w+)\s*=/g, 'const $1 =')
			.replace(/\b(?:float|vec3)\s+/g, '');
		const run = new Function(
			'uDustNodes',
			'exp',
			'max',
			'abs',
			'dot',
			'normalize',
			`${code}\nreturn { dustTransmission, dustRatio };`
		);
		return run(dustNodes(heightRatio), Math.exp, Math.max, Math.abs, dot, unit) as ShaderDust;
	}

	const TAU_PER_MAG = Math.LN10 / 2.5;

	/** A unit line at |cos| `c` to the unit `axis`, turned `turn` (rad) about it. */
	function line(axis: Vec3, c: number, turn: number): Vec3 {
		const p = unit(crossed(axis, Math.abs(axis[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0]));
		const q = crossed(axis, p);
		const s = Math.sqrt(1 - c * c);
		return [0, 1, 2].map(
			(k) => c * axis[k] + s * (Math.cos(turn) * p[k] + Math.sin(turn) * q[k])
		) as Vec3;
	}

	it('takes the data code’s transmission of the layer', () => {
		for (const [depth, zeta, want] of DUST_TRANSMISSION) {
			expect(shaderDust(zeta).dustTransmission(depth) / want).toBeCloseTo(1, 6);
		}
	});

	it('dims a texel by its transmission toward the camera over Earth’s, as the data code', () => {
		// A flat card's sheet has a unit normal.
		const normal = unit([1, -2, 2]);
		for (const [av, toCamera, toEarth, zeta, want] of DUST_RATIO) {
			const [camera, earth] = [line(normal, toCamera, 1), line(normal, toEarth, 4)];
			const ratio = shaderDust(zeta).dustRatio(av * TAU_PER_MAG, normal, camera, earth);
			expect(ratio / want).toBeCloseTo(1, 6);
		}
	});

	it('takes the depth on a warped sheet per unit of disc, as the bake stored it', () => {
		// The bake multiplied the line-of-sight A_V by the sky area per unit of
		// disc, the normal's part along Earth's line: |n| times the unit
		// normal's on a sheet of area |n| per unit of disc.
		const area = 1.2;
		const direction = unit([1, -2, 2]);
		const sheet = direction.map((v) => v * area) as Vec3;
		for (const [av, toCamera, toEarth, zeta, want] of DUST_RATIO) {
			const [camera, earth] = [line(direction, toCamera, 1), line(direction, toEarth, 4)];
			const ratio = shaderDust(zeta).dustRatio(av * area * TAU_PER_MAG, sheet, camera, earth);
			expect(ratio / want).toBeCloseTo(1, 6);
		}
		// On M 33's sheet, against the bake's own sky area: toward the camera
		// the depth is the measured one × Earth's |cos| over the camera's.
		const { rings, points } = RING_MAP[1];
		const dust = shaderDust(160 / 190);
		const toEarth: Vec3 = [0, 0, -1];
		const camera = unit([0.3, -0.5, -0.8]);
		const measured = 1.5 * TAU_PER_MAG;
		let warped = 0;
		for (const [x, y, , , skyArea] of points) {
			const { normal } = ringSheet(rings, 1)(x, y);
			const [c, e] = [camera, toEarth].map((d) => Math.abs(dot(unit(normal), d)));
			const want = dust.dustTransmission((measured * e) / c) / dust.dustTransmission(measured);
			const ratio = dust.dustRatio(measured * Math.abs(skyArea), normal, camera, toEarth);
			expect(ratio / want).toBeCloseTo(1, 4);
			expect(dust.dustRatio(measured * Math.abs(skyArea), normal, toEarth, toEarth)).toBe(1);
			if (Math.hypot(...normal) > 1.1) warped++;
		}
		expect(warped).toBeGreaterThan(0);
	});

	it('runs both lines through one sheet normal in the shader, unrolled at 8 points', () => {
		const fragment = GALAXY_CARD_SHADERS.fragment;
		expect(fragment).toContain('dustRatio(tau, normalize(vNormal) * vArea, vView, vEarth)');
		expect(GALAXY_CARD_SHADERS.vertex).toContain('vArea = length(normal);');
		expect(fragment).not.toMatch(/\bfor\s*\(/);
		expect(fragment.match(/exp\(/g)).toHaveLength(16);
	});
});

describe('shaders', () => {
	it('draw the sprite’s light, each texel its share by texels per pixel', () => {
		expect(GALAXY_CARD_SHADERS.vertex).toContain('galaxyEnergy(above, px)');
		expect(GALAXY_CARD_SHADERS.vertex).toContain('uShapeShare * uCardShare');
		expect(GALAXY_CARD_SHADERS.fragment).toContain('s.r / uSum * texels');
	});

	it('sample the mip whose texel is the footprint’s area', () => {
		const fragment = GALAXY_CARD_SHADERS.fragment;
		expect(fragment).toContain('textureLod(uMap, vUv, max(0.5 * log2(texels), 0.0))');
		expect(fragment).not.toMatch(/texture2D\(uMap|texture\(uMap/);
	});

	it('bring the clip w near 1, and take the derivatives before any discard', () => {
		expect(GALAXY_CARD_SHADERS.vertex).toContain('gl_Position /= d;');
		const fragment = GALAXY_CARD_SHADERS.fragment;
		expect(fragment.indexOf('dFdy')).toBeLessThan(fragment.indexOf('discard;'));
	});

	it('let a sprite leave a card row’s share', () => {
		expect(GALAXY_SPRITE_SHADERS.vertex).toContain('share *= 1.0 - uCardShares[k]');
		const rows = noRows();
		expect([...rows.uCardRows.value].every((r) => r === -1)).toBe(true);
	});
});

describe('GalaxyCards', () => {
	const IMAGES: GalaxyImages = {
		tree: 'gximg',
		card: 'card/{id}.webp',
		map: 'map/{id}.webp',
		token: 'x',
		distribution: 'open',
		tiers: {},
		texels: {}
	};
	const KAM = {
		credit: 'Kam et al. 2017',
		license: 'None stated',
		credit_url: 'http://arxiv.org/licenses/nonexclusive-distrib/1.0/'
	};
	// A galaxy 10 Mpc out (tree units of 1 pc), half-light radius 5 kpc.
	const row: CardRow = {
		origin: [0, 0, 0],
		centre: [0, 0, 1e7],
		mag: -21,
		restColour: 0.6,
		tilt: [0, 0, -1, -1],
		elliptical: false,
		radiusPc: 5000
	};
	const PIXEL_RAD = 1e-4;
	/** A camera on the galaxy's sight, `px` of half-light diameter from it. */
	const camAt = (px: number): Vec3 => [0, 0, 1e7 - (2 * row.radiusPc) / (px * PIXEL_RAD)];

	function host() {
		return { stale: false, markDirty: vi.fn(), addBytes: vi.fn() };
	}

	/** `fetch` serving the files of `files` by path, counting the paths asked. */
	function serve(files: Record<string, Uint8Array>) {
		const asked: string[] = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string) => {
				const path = Object.keys(files).find((p) => String(url).includes(p));
				asked.push(path ?? String(url));
				return path
					? new Response(files[path] as BodyInit, { status: 200 })
					: new Response(null, { status: 404 });
			})
		);
		return asked;
	}

	const settle = () => new Promise((r) => setTimeout(r, 0));
	const data = new Uint8Array(16).fill(255);

	afterEach(() => vi.unstubAllGlobals());

	const frame = (
		cards: GalaxyCards,
		slot: ReturnType<typeof cardSlot>,
		px: number,
		nowMs: number
	) =>
		cards.update(
			slot,
			row,
			async () => 7,
			new Object3D(),
			{ uFade: { value: 1 }, uShapeShare: { value: 1 }, uFloor: { value: 0 } },
			camAt(px),
			1,
			PIXEL_RAD,
			nowMs
		);

	/** The last frame of `frames`. */
	const LAST_MS = 1e6 + 5000;

	async function frames(cards: GalaxyCards, slot: ReturnType<typeof cardSlot>, px: number) {
		let share = 0;
		for (let k = 0; k < 6; k++) {
			share = frame(cards, slot, px, 1e6 + 1000 * k);
			await settle();
			await settle();
		}
		return share;
	}

	it('draws the card, and its map only once a card texel would be magnified', async () => {
		// A 2 × 2 card of a 4 × 4 map, 4″ across: a card texel of 2″.
		const card = meta({ token: 'x', map_size: [4, 4], half_arcsec: [2, 2] });
		const map = meta({ token: 'x', kind: 'map', size: [4, 4], half_arcsec: [2, 2] });
		const asked = serve({
			'gximg/card/7.webp': file(card, data),
			'gximg/map/7.webp': file(map, new Uint8Array(64).fill(255))
		});
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(1);
		expect(asked).toEqual(['gximg/card/7.webp']);
		expect(slot.shown?.image?.meta.kind).toBe('card');
		// 2″ spans MAP_FROM_TEXEL_PX at a half-light diameter of this many px.
		const texelRad = 2 * (Math.PI / 648_000);
		const px = (MAP_FROM_TEXEL_PX * PIXEL_RAD * 2 * row.radiusPc) / (texelRad * 1e7 * PIXEL_RAD);
		await frames(cards, slot, px * 1.1);
		expect(asked).toEqual(['gximg/card/7.webp', 'gximg/map/7.webp']);
		expect(slot.shown?.image?.meta.kind).toBe('map');
		expect(slot.mesh!.material.uniforms.uSize.value.x).toBe(4);
	});

	it('shows each galaxy’s images by its own tier, a refused one never fetched', async () => {
		// The open host refuses galaxy 7's, and still draws galaxy 8's.
		const asked = serve({
			'gximg/card/7.webp': file(meta({ token: 'x', distribution: 'non-commercial' }), data),
			'gximg/card/8.webp': file(meta({ token: 'x', id: 8, distribution: 'open' }), data)
		});
		const images = { ...IMAGES, distribution: 'non-commercial', tiers: { 7: 'non-commercial' } };
		const cards = new GalaxyCards(images, host(), starUniforms(true));
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(0);
		expect(slot.mesh).toBeNull();
		const other = cardSlot();
		let share = 0;
		for (let k = 0; k < 6; k++) {
			share = cards.update(
				other,
				row,
				async () => 8,
				new Object3D(),
				{ uFade: { value: 1 }, uShapeShare: { value: 1 }, uFloor: { value: 0 } },
				camAt(CARD_FULL_PX),
				1,
				PIXEL_RAD,
				1e6 + 1000 * k
			);
			await settle();
			await settle();
		}
		expect(share).toBe(1);
		expect(asked).toEqual(['gximg/card/8.webp']);
		// Where the host allows the tier, it draws.
		configureHost({ textures: 'non-commercial' });
		try {
			const allowed = new GalaxyCards(images, host(), starUniforms(true));
			expect(await frames(allowed, cardSlot(), CARD_FULL_PX)).toBe(1);
		} finally {
			configureHost({});
		}
	});

	it('gates every card on the tree’s tier in an export without per-galaxy tiers', async () => {
		const asked = serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const { tree, card, map, token } = IMAGES;
		const older = { tree, card, map, token, distribution: 'non-commercial' };
		const cards = new GalaxyCards(older, host(), starUniforms(true));
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(0);
		expect(asked).toEqual([]);
		// A host that may show no card loads no row ID.
		expect(slot.id).toBeNull();
	});

	it('knows the finest texel before any image loads, and keeps it once one is in', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const images = { ...IMAGES, texels: { 7: 7.736 } };
		const cards = new GalaxyCards(images, host(), starUniforms(true));
		expect(cards.texelArcsec(7)).toBe(7.736);
		expect(cards.texelArcsec(8)).toBeNull();
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(1);
		expect(cards.texelArcsec(7)).toBe(7.736);
		// A refused galaxy draws its sprite, whose floor is the default.
		const refused = { ...images, tiers: { 7: 'site-only' } };
		expect(new GalaxyCards(refused, host(), starUniforms(true)).texelArcsec(7)).toBeNull();
	});

	it('takes an image of another bake as a failed card, not a stale tree', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'old' }), data) });
		const h = host();
		const cards = new GalaxyCards(IMAGES, h, starUniforms(true));
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(0);
		expect(h.stale).toBe(false);
		expect(slot.mesh).toBeNull();
	});

	it('unbinds its view tables when disposed, and only its own', async () => {
		const shared = starUniforms(true);
		const cards = new GalaxyCards({ ...IMAGES, dust: { 7: [[0]] } }, host(), shared);
		const views = shared.uGalaxyViews.value;
		expect(views).not.toBeNull();
		const later = new GalaxyCards({ ...IMAGES, dust: { 8: [[0]] } }, host(), shared);
		cards.dispose();
		expect(shared.uGalaxyViews.value).not.toBe(views);
		expect(shared.uGalaxyViews.value).not.toBeNull();
		later.dispose();
		expect(shared.uGalaxyViews.value).toBeNull();
	});

	it('never sweeps an image that a card draws', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slot = cardSlot();
		await frames(cards, slot, CARD_FULL_PX);
		const texture = slot.shown!.image!.texture;
		const disposed = vi.fn();
		texture.addEventListener('dispose', disposed);
		// Seven more images, none wanted for long: the sweep keeps six.
		for (let id = 8; id < 15; id++) {
			(cards as unknown as { entries: Map<string, unknown> }).entries.set(`card:${id}`, {
				image: null,
				state: 'failed',
				wantedMs: 0,
				abort: null,
				users: 0
			});
		}
		cards.sweep(1e9);
		expect(disposed).not.toHaveBeenCalled();
		cards.drop(slot);
		expect(slot.shown).toBeNull();
	});
	it('credits the survey of each card that draws, and none once it is hidden', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slot = cardSlot();
		await frames(cards, slot, CARD_FULL_PX);
		const credits = cards.credits(LAST_MS);
		expect(credits).toEqual([
			{
				name: 'Survey',
				kind: 'catalogue',
				organisation: 'c',
				source: 'https://survey.test/terms',
				license: 'CC BY 4.0'
			}
		]);
		expect(cards.credits(LAST_MS)).toBe(credits);
		cards.hide(slot);
		expect(cards.credits(LAST_MS)).toEqual([]);
		// A frame that drew no card credits none.
		expect(cards.credits(LAST_MS + 1)).toEqual([]);
	});

	it('credits the work of a warped card’s rings with its licence and page', async () => {
		const rings: CardMeta['rings'] = [
			[0, 30, 60],
			[60, 35, 62]
		];
		serve({
			'gximg/card/7.webp': file(meta({ token: 'x', format: 2, rings, rings_credit: KAM }), data)
		});
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slot = cardSlot();
		await frames(cards, slot, CARD_FULL_PX);
		expect(cards.credits(LAST_MS)).toEqual([
			{
				name: 'Survey',
				kind: 'catalogue',
				organisation: 'c',
				source: 'https://survey.test/terms',
				license: 'CC BY 4.0'
			},
			{
				name: 'Kam et al. 2017',
				kind: 'catalogue',
				organisation: 'Kam et al. 2017',
				source: KAM.credit_url,
				license: 'None stated'
			}
		]);
		// Its mesh follows the rings: more than a quad.
		expect(slot.mesh!.geometry.getIndex()!.count).toBeGreaterThan(6);
	});

	it('dims a card with dust by its texels’ own, in place of the row’s tilt', async () => {
		const dust: CardDust = {
			height_ratio: 238 / 538,
			range: [0, 1.874],
			credits: [
				{ credit: 'Sun et al. 2026', license: 'None stated', credit_url: 'https://sun.test/' },
				{ credit: 'Draine et al. 2014', license: 'Credit only', credit_url: 'https://draine.test/' }
			]
		};
		serve({
			'gximg/card/7.webp': file(meta({ token: 'x', dust }), data),
			'gximg/card/8.webp': file(meta({ token: 'x', id: 8 }), data)
		});
		const dusty = { ...row, tilt: [0, 0, -1, 0.3] as CardRow['tilt'] };
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slots = [cardSlot(), cardSlot()];
		for (let k = 0; k < 6; k++) {
			slots.forEach((slot, j) =>
				cards.update(
					slot,
					dusty,
					async () => 7 + j,
					new Object3D(),
					{ uFade: { value: 1 }, uShapeShare: { value: 1 }, uFloor: { value: 0 } },
					camAt(CARD_FULL_PX),
					1,
					PIXEL_RAD,
					1e6 + 1000 * k
				)
			);
			await settle();
			await settle();
		}
		const [withDust, without] = slots.map((slot) => slot.mesh!.material);
		expect(withDust.defines).toHaveProperty('DUST');
		expect(withDust.uniforms.uTilt.value.w).toBe(-1);
		const nodes = withDust.uniforms.uDustNodes.value as number[];
		expect(nodes[7]).toBeCloseTo(0.980144928 ** (538 / 238), 9);
		expect(without.defines).not.toHaveProperty('DUST');
		expect(without.uniforms.uTilt.value.w).toBe(0.3);
		// Each work of the dust map with its own page.
		for (const work of dust.credits) {
			expect(cards.credits(LAST_MS)).toContainEqual({
				name: work.credit,
				kind: 'catalogue',
				organisation: work.credit,
				source: work.credit_url,
				license: work.license
			});
		}
	});

	it('makes an image’s mesh once, however often a card shows it', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
		const slot = cardSlot();
		await frames(cards, slot, CARD_FULL_PX);
		const geometry = slot.mesh!.geometry;
		cards.drop(slot);
		await frames(cards, slot, CARD_FULL_PX);
		expect(slot.mesh!.geometry).toBe(geometry);
	});

	it('loads a card again after a failure that can pass, never after a lasting one', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		try {
			for (const [status, tries] of [
				[503, 2],
				[404, 1]
			]) {
				let failed = false;
				const asked = vi.fn(async () => {
					if (failed) return new Response(file(meta({ token: 'x' }), data) as BodyInit);
					failed = true;
					return new Response(null, { status });
				});
				vi.stubGlobal('fetch', asked);
				const cards = new GalaxyCards(IMAGES, host(), starUniforms(true));
				const slot = cardSlot();
				expect(await frames(cards, slot, CARD_FULL_PX)).toBe(0);
				// Past the first wait of the backoff.
				vi.advanceTimersByTime(3000);
				expect(await frames(cards, slot, CARD_FULL_PX)).toBe(tries === 2 ? 1 : 0);
				expect(asked).toHaveBeenCalledTimes(tries);
			}
		} finally {
			vi.useRealTimers();
		}
	});

	it('drops an image that a dispose let go while it loaded', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'x' }), data) });
		const h = host();
		const cards = new GalaxyCards(IMAGES, h, starUniforms(true));
		const slot = cardSlot();
		frame(cards, slot, CARD_FULL_PX, 1e6);
		await settle();
		// The ID is in: this frame starts the load, and the dispose comes before its body.
		frame(cards, slot, CARD_FULL_PX, 1e6 + 1000);
		cards.dispose();
		for (let k = 0; k < 4; k++) await settle();
		expect(h.addBytes).not.toHaveBeenCalled();
	});
});
