import { DataUtils, Object3D } from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	CARD_FADE_MS,
	CARD_FROM_PX,
	CARD_FULL_PX,
	GALAXY_CARD_SHADERS,
	GalaxyCards,
	MAP_FROM_TEXEL_PX,
	cardAxes,
	cardImage,
	cardShare,
	cardSlot,
	CardFormatError,
	decodeCard,
	type CardMeta,
	type CardRow
} from './galaxy-card';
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

	it('refuses an image whose size is not its metadata’s', async () => {
		const m = meta();
		await expect(decodeCard(file(m, new Uint8Array(16)))).resolves.toBeTruthy();
		await expect(decodeCard(file(m, new Uint8Array(16), [1, 4]))).rejects.toThrow();
	});

	it('decodes as WebP with no colour conversion and no premultiplied alpha', async () => {
		await decodeCard(file(meta(), new Uint8Array(16)));
		expect(decodeOptions).toEqual([{ premultiplyAlpha: 'none', colorSpaceConversion: 'none' }]);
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
		const image = cardImage({ meta: meta({ size: [3, 3] }), light, colour });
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

	it('keeps the light and the centre of an odd side through the mips', () => {
		// 7 × 1: one bright texel in the middle, one at each end.
		const light = new Float32Array([1, 0, 0, 2, 0, 0, 1]);
		const image = cardImage({
			meta: meta({ size: [7, 1] }),
			light,
			colour: new Float32Array(7)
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

	it('faces an edge-on card, or an elliptical’s, to Earth', () => {
		const axes = cardAxes(meta({ frame: 'sky', half_arcsec: [100, 20] }), at, [0, 0, 1], false);
		expect(dot(axes.normal, sight)).toBeCloseTo(-1, 12);
		expect(Math.hypot(...axes.y) / Math.hypot(...axes.x)).toBeCloseTo(0.2, 9);
		// An elliptical's vector is its major axis, never a normal.
		const round = cardAxes(meta(), at, unit(onSky([1, 0, 0])), true);
		expect(dot(round.normal, sight)).toBeCloseTo(-1, 12);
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

describe('shaders', () => {
	it('draw the sprite’s light, each texel its share by texels per pixel', () => {
		expect(GALAXY_CARD_SHADERS.vertex).toContain('galaxySpriteGrowth(px)');
		expect(GALAXY_CARD_SHADERS.vertex).toContain('uShapeShare * uCardShare');
		expect(GALAXY_CARD_SHADERS.fragment).toContain('s.r / uSum * texels');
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
	const IMAGES = { tree: 'gximg', card: 'card/{id}.webp', map: 'map/{id}.webp', token: 'x' };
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

	it('takes an image of another bake as a failed card, not a stale tree', async () => {
		serve({ 'gximg/card/7.webp': file(meta({ token: 'old' }), data) });
		const h = host();
		const cards = new GalaxyCards(IMAGES, h, starUniforms(true));
		const slot = cardSlot();
		expect(await frames(cards, slot, CARD_FULL_PX)).toBe(0);
		expect(h.stale).toBe(false);
		expect(slot.mesh).toBeNull();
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
