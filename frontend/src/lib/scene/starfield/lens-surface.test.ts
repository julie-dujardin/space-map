import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { shadowAngle } from '#lib/scene/black-hole/geodesic.ts';
import { tableImages } from '#lib/scene/black-hole/image-table.ts';
import {
	disposeStarGrid,
	GRID_FROM,
	GRID_SPOKES,
	gridRings,
	gridVertex,
	setSurfaceLens,
	starGridGeometry,
	surfaceLensUniforms
} from './lens-surface';

/** Gaia BH1 in Schwarzschild radii of its hole: the pair's axis and the star's radius. */
const PAIR = 7.37e6;
const STAR = 24_243;
/** A 60° view 1000 px tall. */
const PIXEL = Math.PI / 3 / 1000;
const AXIS = new Vector3(0, 0, 1);

/** The share of the image table at `r`, as `StarLensing.frame` sets it. */
function tableShare(r: number): number {
	const t = Math.min(Math.max((shadowAngle(r) / PIXEL - 0.25) / 0.75, 0), 1);
	return t * t * (3 - 2 * t);
}

/** The unit direction of an image (0: the primary, 1: the secondary) of the
 *  point `at`, for a camera at the origin and a hole at `r` on +z. */
function image(at: Vector3, r: number, which: 0 | 1): Vector3 {
	const range = at.length();
	const own = at.clone().divideScalar(range);
	const side = new Vector3(own.x, own.y, 0);
	const sin = side.length();
	side.divideScalar(sin);
	const reach = Math.min(Math.max(1 - r / range, 0), 1);
	const theta = tableImages(1 / r, Math.atan2(sin, own.z), {
		table: tableShare(r),
		reach,
		soft: 0
	}).theta[which];
	// The secondary is on the far side of the hole.
	const turn = which === 0 ? theta : -theta;
	return side.multiplyScalar(Math.sin(turn)).add(new Vector3(0, 0, Math.cos(turn)));
}

/** The uniforms of a star whose centre is `off` star radii from the line
 *  through a hole at `r`. */
function behind(r: number, off: number) {
	const uniforms = surfaceLensUniforms();
	setSurfaceLens(uniforms, new Vector3(off * STAR, 0, r + PAIR), AXIS, STAR);
	return uniforms;
}

/**
 * How far (px) the drawn edges of the grid are from an image of the sphere:
 * the largest angle between the image of an edge's middle on the sphere and
 * the middle of the edge's two images.
 */
function facetPx(r: number, off: number, which: 0 | 1): number {
	const uniforms = behind(r, off);
	const centre = uniforms.uStarCentre.value;
	const rings = gridRings();
	const step = (2 * Math.PI) / GRID_SPOKES;
	const lit = (at: Vector3 | null): at is Vector3 =>
		at !== null && image(at.add(centre), r, which).angleTo(AXIS) > shadowAngle(r);
	let worst = 0;
	for (let i = 0; i + 1 < rings.length; i++) {
		// Every third spoke: the measure is slow.
		for (let j = 0; j < GRID_SPOKES; j += 3) {
			const a = gridVertex(uniforms, rings[i], j * step);
			const ends = [
				[gridVertex(uniforms, rings[i + 1], j * step), (rings[i] + rings[i + 1]) / 2, j * step],
				[gridVertex(uniforms, rings[i], (j + 1) * step), rings[i], (j + 0.5) * step]
			] as const;
			if (!lit(a)) continue;
			for (const [b, radius, angle] of ends) {
				const middle = gridVertex(uniforms, radius, angle);
				if (!lit(b) || !lit(middle)) continue;
				const drawn = image(a, r, which)
					.add(image(b, r, which))
					.normalize();
				worst = Math.max(worst, drawn.angleTo(image(middle, r, which)) / PIXEL);
			}
		}
	}
	return worst;
}

describe('starGridGeometry', () => {
	it('is rings of spokes with no centre', () => {
		const geometry = starGridGeometry();
		const rings = gridRings();
		const vertices = rings.length * GRID_SPOKES;
		expect(geometry.getAttribute('grid').count).toBe(vertices);
		expect(geometry.getAttribute('position').count).toBe(vertices);
		expect(vertices).toBeLessThan(65_536);
		expect(geometry.getIndex()!.count).toBe(6 * GRID_SPOKES * (rings.length - 1));
		expect(rings[0]).toBe(GRID_FROM);
		expect(rings.at(-1)).toBe(2);
		expect(starGridGeometry()).toBe(geometry);
	});

	it('is built again after it is freed', () => {
		const geometry = starGridGeometry();
		disposeStarGrid();
		expect(starGridGeometry()).not.toBe(geometry);
	});
});

describe('setSurfaceLens', () => {
	const entry = (centre: Vector3, radius: number) => {
		const uniforms = surfaceLensUniforms();
		setSurfaceLens(uniforms, centre, AXIS, radius);
		return { uniforms, at: gridVertex(uniforms, 0, 0)! };
	};

	it('centres the grid where the line through the hole enters the star', () => {
		expect(entry(new Vector3(0, 0, 100), 5).at.toArray()).toEqual([0, 0, -5]);
		// The line passes 3 from the centre of a star of radius 5: it enters 4 before the foot.
		const { at } = entry(new Vector3(3, 0, 100), 5);
		expect(at.x).toBeCloseTo(-3, 9);
		expect(at.z).toBeCloseTo(-4, 9);
	});

	it('centres it on the limb nearest the line for a star beside it', () => {
		const { uniforms } = entry(new Vector3(20, 0, 100), 5);
		const at = uniforms.uStarEntry.value;
		expect(at.length()).toBeCloseTo(5, 12);
		expect(at.x).toBeLessThan(-4.9);
		expect(at.dot(uniforms.uStarCentre.value)).toBeCloseTo(0, 9);
	});

	it('has no step as the line leaves the star', () => {
		const inside = entry(new Vector3(4.999, 0, 1e6), 5).uniforms.uStarEntry.value;
		const outside = entry(new Vector3(5.001, 0, 1e6), 5).uniforms.uStarEntry.value;
		expect(inside.distanceTo(outside)).toBeLessThan(3e-3);
	});

	it('covers the disc from any centre', () => {
		const { uniforms } = entry(new Vector3(20, 0, 100), 5);
		// The far limb is two radii from the centre of the grid.
		const spokes = Array.from({ length: GRID_SPOKES }, (_, j) => (2 * Math.PI * j) / GRID_SPOKES);
		expect(spokes.some((angle) => gridVertex(uniforms, 1.999, angle))).toBe(true);
	});
});

describe('the grid under the lens', () => {
	const radii = [1e5, 1e3, 30, 3];
	const offsets = [0, 0.5, 0.99, 1.01, 3];

	for (const which of [0, 1] as const) {
		it(`draws the ${which ? 'secondary' : 'primary'} image to a share of a pixel`, () => {
			const rows = radii.map((r) => {
				const px = offsets.map((off) => facetPx(r, off, which));
				px.forEach((value, i) => expect(value, `r ${r}, off ${offsets[i]}`).toBeLessThan(0.5));
				return `r = ${r}: ${px.map((value, i) => `${offsets[i]} R: ${value.toFixed(3)}`).join(', ')} px`;
			});
			console.log(rows.join('\n'));
		}, 60_000);
	}
});
