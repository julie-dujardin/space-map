import { describe, expect, it } from 'vitest';
import { Matrix3, Vector3, Vector4 } from 'three';
import {
	LEAST_TEXELS,
	SMALL_BLUR,
	WHOLE_SCREEN,
	boxTexels,
	kernelFor,
	screenBox
} from './lite-galaxy';

type Vec3 = [number, number, number];

/** A camera at `z` on the z axis looking down it, 90° across. */
const camera = new Vector3(0, 0, 1_000);
const axes = new Matrix3();
const lens = new Vector4(1, 1, 0, 0);

const square = (half: number, z = 0): Vec3[] => [
	[-half, -half, z],
	[half, half, z],
	[-half, half, z],
	[half, -half, z]
];

describe('the box of the screen that holds the Galaxy', () => {
	it('is the part its corners project to', () => {
		const box = screenBox(square(100), camera, axes, lens, true)!;
		expect(box[0]).toBeCloseTo(0, 12);
		expect(box[1]).toBeCloseTo(0, 12);
		expect(box[2]).toBeCloseTo(0.1, 12);
		expect(box[3]).toBeCloseTo(0.1, 12);
	});

	it('follows the lens: a narrower view, an offset centre', () => {
		const box = screenBox(square(100), camera, axes, new Vector4(0.5, 0.5, 0.2, 0), true)!;
		expect(box[0]).toBeCloseTo(-0.2, 12);
		expect(box[2]).toBeCloseTo(0.2, 12);
	});

	it('is the whole screen with a corner behind the camera, none with all', () => {
		expect(screenBox([...square(100), [0, 0, 2_000]], camera, axes, lens, true)).toBe(WHOLE_SCREEN);
		expect(screenBox(square(100, 2_000), camera, axes, lens, true)).toBeNull();
		expect(screenBox(square(100, 2_000), camera, axes, lens, false)).toBeNull();
	});

	it('is cut at the screen, unless asked whole', () => {
		const wide = square(3_000);
		expect(screenBox(wide, camera, axes, lens, true)).toEqual([0, 0, 1, 1]);
		expect(screenBox(wide, camera, axes, lens, false)![2]).toBeCloseTo(3, 12);
	});

	it('is none off the screen, cut or whole', () => {
		const aside = square(100).map(([x, y, z]): Vec3 => [x + 5_000, y, z]);
		expect(screenBox(aside, camera, axes, lens, true)).toBeNull();
		expect(screenBox(aside, camera, axes, lens, false)).toBeNull();
	});
});

describe('the target of a box', () => {
	it('takes at least its least texels, as a power of two', () => {
		expect(boxTexels(10, 2, 960)).toBe(LEAST_TEXELS);
		expect(boxTexels(300, 2, 960)).toBe(256);
		expect(boxTexels(1000, 4, 480)).toBe(256);
	});

	it('takes no more than the whole screen', () => {
		expect(boxTexels(1920, 2, 960)).toBe(960);
	});

	it('keeps its size while the box shrinks to half of it, and grows at once', () => {
		expect(boxTexels(300, 2, 960, 256)).toBe(256);
		expect(boxTexels(200, 2, 960, 256)).toBe(256);
		expect(boxTexels(120, 2, 960, 256)).toBe(64);
		expect(boxTexels(600, 2, 960, 256)).toBe(512);
		expect(boxTexels(300, 2, 100, 256)).toBe(100);
	});
});

describe("the composite's blur", () => {
	it('is the 3 × 3 kernel for a small blur, and reads the own level with no mips', () => {
		expect(kernelFor(1, true)[0]).toBe(-1);
		expect(kernelFor(1, false)[0]).toBe(-1);
		expect(kernelFor(20, false)).toEqual([0, 0.5 / SMALL_BLUR ** 2]);
	});

	it('reads the level where the blur is SMALL_BLUR texels, between levels as it grows', () => {
		for (const sigma of [1.6, 3, 8, 40]) {
			const [lod, k] = kernelFor(sigma, true);
			expect(sigma / 2 ** lod).toBeCloseTo(SMALL_BLUR, 12);
			expect(k).toBeCloseTo(0.5 / SMALL_BLUR ** 2, 12);
		}
		expect(kernelFor(3, true)[0]).toBeLessThan(kernelFor(3.1, true)[0]);
	});
});
