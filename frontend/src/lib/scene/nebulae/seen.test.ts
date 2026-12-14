/**
 * When a shape's colour shows in the view: one of its Gaussians in the view's
 * cone, bright enough after the dust, in either colour.
 */

import { describe, expect, it } from 'vitest';
import { Matrix3 } from 'three';
import type { NebulaGlow } from '#lib/scene/glow/milky-way.ts';
import type { Bands } from '#lib/scene/glow/regions.ts';
import { shapeShows, type SeenView } from './seen';
import type { ShapeDraw } from './shapes';

/** One band, red at `flux` at 10 pc per unit of weight. */
const red = (flux: number, observed = false): Bands => ({
	colour: [
		[flux, 0, 0],
		[0, 0, 0],
		[0, 0, 0],
		[0, 0, 0]
	],
	k: [1, 0, 0, 0],
	observed: [observed, false, false, false]
});

/** A shape of one Gaussian, 0.5 pc on each axis, at 100 pc along +z. */
function shape(colours: ShapeDraw['colours'], share = 1): ShapeDraw {
	return {
		key: 'a',
		set: {
			at: new Float32Array(3),
			axes: Float32Array.from([0.5, 0, 0, 0, 0.5, 0, 0, 0, 0.5]),
			weights: Float32Array.from([1, 0, 0, 0])
		},
		bands: colours.narrowband,
		colours,
		frame: new Matrix3(),
		origin: [0, 0, 100],
		share
	};
}

/** From the barycentre, 1000 px per radian, a view of 60 degrees along `axis`. */
function view(axis: [number, number, number], columnTo: NebulaGlow['dust']['columnTo']): SeenView {
	return {
		cam: [0, 0, 0],
		cone: { axis, cosHalf: Math.cos(Math.PI / 6) },
		pxPerRad: 1000,
		glow: { gain: 1, shapes: 1000, dust: { columnTo } }
	};
}

const clear = () => 0;

describe('a shape for the colour pill', () => {
	it('shows in the view, and not behind the camera or at no share', () => {
		const bright = shape({ narrowband: red(100), true: red(100) });
		expect(shapeShows(bright, view([0, 0, 1], clear))).toBe(true);
		expect(shapeShows(bright, view([0, 0, -1], clear))).toBe(false);
		expect(shapeShows(shape(bright.colours, 0), view([0, 0, 1], clear))).toBe(false);
	});

	it('shows when only the other colour is bright enough', () => {
		expect(shapeShows(shape({ narrowband: red(0), true: red(100) }), view([0, 0, 1], clear))).toBe(
			true
		);
	});

	it('is dimmed by the dust from the camera, less what a band seen from the Sun holds', () => {
		const dusty = () => 30;
		expect(
			shapeShows(shape({ narrowband: red(100), true: red(100) }), view([0, 0, 1], dusty))
		).toBe(false);
		const observed = { narrowband: red(100, true), true: red(100, true) };
		expect(shapeShows(shape(observed), view([0, 0, 1], dusty))).toBe(true);
	});
});
