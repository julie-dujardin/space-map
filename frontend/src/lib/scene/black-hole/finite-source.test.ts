import { describe, expect, it } from 'vitest';
import { finiteImage, sourceRange } from './finite-source';
import { shadowAngle } from './geodesic';
import { starImages, tableImages } from './image-table';
import { pointLens } from './point-lens';

/** Gaia BH1's companion at periastron and apastron, and a ten times tighter
 *  pair, in Schwarzschild radii of the 9.62 M☉ hole. */
const SOURCES = [4.05e6, 1.07e7, 4.05e5];

const IMAGES = ['primary', 'secondary'] as const;

/** The lens as the vertex shaders run it: the far-source lens with its ring
 *  scaled by `1 − D_l / D_s`. */
function shaderImage(r: number, R: number, beta: number, table: number, image: 0 | 1): number {
	const reach = Math.min(Math.max(1 - r / sourceRange(r, R, beta), 0), 1);
	return tableImages(1 / r, beta, { table, reach, soft: 0 }).theta[image];
}

describe('finiteImage', () => {
	it('is the image of a far source where the source is far', () => {
		for (const r of [1.01, 1.5, 3, 30, 1e3]) {
			for (const beta of [1e-3, 0.02, 0.4, 1.5, 3]) {
				const far = starImages(r, beta).theta;
				expect(Math.abs(finiteImage(r, 1e14, beta) - far[0])).toBeLessThan(1e-9);
				expect(Math.abs(finiteImage(r, 1e14, beta, 'secondary') - far[1])).toBeLessThan(1e-9);
			}
		}
	});

	it('is the point lens with D_ls / (D_l · D_s) in the weak field', () => {
		const r = 2e5;
		for (const R of [1e5 * 3, 2e6, 4e7]) {
			for (const beta of [1e-5, 1e-3, 3e-3, 0.02]) {
				const ds = sourceRange(r, R, beta);
				const ring = Math.sqrt((2 * (ds - r)) / (r * ds));
				const expected = pointLens(beta, ring).theta;
				// The point lens leaves out terms of the ring angle squared.
				expect(Math.abs(finiteImage(r, R, beta) / expected[0] - 1)).toBeLessThan(2 * ring);
			}
		}
	});

	it('leaves a source in line with no bend where it is', () => {
		// At 1e9 Schwarzschild radii the ring is 4.5e-5 rad.
		expect(finiteImage(1e9, 2e9, 1)).toBeCloseTo(1, 8);
	});
});

describe('the shader lens on a source at a finite distance', () => {
	const betas: number[] = [];
	for (let k = -7; k <= 0; k += 0.25) betas.push(Math.PI * 10 ** k * 0.999);

	/** Largest error (rad) of the angle of an image that shows: a secondary
	 *  the shader puts in the shadow is not drawn. */
	function worst(r: number, R: number, image: 0 | 1): number {
		const table = r <= 2600 ? 1 : 0;
		let rad = 0;
		for (const beta of betas) {
			const drawn = shaderImage(r, R, beta, table, image);
			if (image === 1 && drawn < shadowAngle(r)) continue;
			rad = Math.max(rad, Math.abs(drawn - finiteImage(r, R, beta, IMAGES[image])));
		}
		return rad;
	}

	/** Camera distance, then the bound (rad) on the primary and on the
	 *  secondary: 0.1 px and 0.3 px of a 1 mrad pixel at the worst. */
	const BOUNDS = [
		[1.01, 4e-5, 3e-4],
		[1.2, 6e-5, 3e-4],
		[1.5, 5e-5, 3e-4],
		[3, 4e-5, 1.2e-4],
		[10, 3e-5, 1.5e-4],
		[30, 1e-5, 1.2e-4],
		[100, 4e-6, 4e-5],
		[1e3, 4e-6, 3e-5],
		[2600, 4e-6, 2e-4],
		// The point lens alone from here.
		[1.04e4, 1e-4, 2e-4],
		[1e5, 1e-5, 3e-5],
		[1e6, 1e-6, 3e-6]
	];

	it('puts both images within a share of a pixel', () => {
		for (const R of SOURCES) {
			for (const [r, ...bounds] of BOUNDS) {
				if (r > R / 3) continue;
				for (const image of [0, 1] as const) {
					expect(worst(r, R, image), `${IMAGES[image]}, r ${r}, R ${R}`).toBeLessThan(
						bounds[image]
					);
				}
			}
		}
	});
});
