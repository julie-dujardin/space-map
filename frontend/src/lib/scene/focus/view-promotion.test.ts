import { describe, expect, it } from 'vitest';
import { PerspectiveCamera, WebGLCoordinateSystem } from 'three';
import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { setReversedDepth } from '#lib/scene/setup/depth-mode.ts';
import { maxHalos, ViewPromotion, type ViewCandidate, type ViewSource } from './view-promotion';

/** A body at `x` scene units right of the view's axis, 100 ahead: 5 px a unit.
 *  A positive `z` is behind the camera. */
function body(id: string, x: number, y = 0, z = -100): PositionedBody {
	return {
		data: { id, name: id, objectType: ObjectType.EXTRASOLAR },
		position: [x, y, z]
	} as unknown as PositionedBody;
}

interface Offer {
	body: PositionedBody;
	score: number;
}

/** `reversed`: the projection of a reversed depth buffer. */
function harness(offers: Offer[], reversed = false) {
	const source: ViewSource = {
		candidates(_cone, count, out: ViewCandidate[]) {
			const sorted = [...offers].sort((a, b) => b.score - a.score).slice(0, count);
			for (const { body, score } of sorted) {
				out.push({ body, scene: body.position as Vec3, score });
			}
		}
	};
	const bodyObjects = new Map<string, BodyObjects>();
	const built = new Set<string>();
	const syncs: string[][] = [];
	const view = new ViewPromotion([source], {
		bodyObjects,
		heldForView: (id) => built.has(id),
		syncViewBodies: (bodies) => {
			built.clear();
			for (const b of bodies) built.add(b.data.id);
			syncs.push(bodies.map((b) => b.data.id));
		}
	});
	const camera = new PerspectiveCamera(90, 1, 0.1, 1e6);
	if (reversed) {
		camera.projectionMatrix.makePerspective(
			-0.1,
			0.1,
			0.1,
			-0.1,
			0.1,
			1e6,
			WebGLCoordinateSystem,
			true
		);
	}
	camera.updateMatrixWorld();
	let nowMs = 0;
	return {
		view,
		bodyObjects,
		built,
		syncs,
		/** A frame a second after the last, or `dtMs` after it. */
		frame(dtMs = 1000, active = true) {
			nowMs += dtMs;
			view.update({
				camera,
				basis: [0, 0, 0],
				widthPx: 1000,
				heightPx: 1000,
				dtMs,
				nowMs,
				active
			});
		}
	};
}

describe('the halos that the view picks', () => {
	it('picks the most prominent, spaced on the screen', () => {
		const h = harness([
			{ body: body('a', 0), score: 3 },
			// 5 px from a.
			{ body: body('b', 1), score: 2 },
			// 250 px from a.
			{ body: body('c', 50), score: 1 }
		]);
		h.frame();
		expect(h.built).toEqual(new Set(['a', 'c']));
	});

	it('budgets 12 halos on a phone, 24 on a 4K screen, linear in area between', () => {
		expect(maxHalos(412, 915)).toBe(12);
		expect(maxHalos(3840, 2160)).toBe(24);
		expect(maxHalos(1920, 1080)).toBe(15);
		expect(maxHalos(360, 640)).toBe(12);
		expect(maxHalos(7680, 4320)).toBe(24);
	});

	it('picks no more than its budget', () => {
		const offers: Offer[] = [];
		for (let i = 0; i < 8; i++) {
			for (let j = 0; j < 8; j++) {
				offers.push({
					body: body(`${i}-${j}`, -80 + 20 * i, -80 + 20 * j),
					score: 1
				});
			}
		}
		const h = harness(offers);
		h.frame();
		expect(h.built.size).toBe(maxHalos(1000, 1000));
	});

	it('leaves out what is off the screen', () => {
		const h = harness([{ body: body('a', 500), score: 1 }]);
		h.frame();
		expect(h.built.size).toBe(0);
	});

	it('leaves out what is behind the camera under reversed depth', () => {
		setReversedDepth(true);
		try {
			const h = harness(
				[
					{ body: body('a', 0, 0, 100), score: 2 },
					{ body: body('b', 50), score: 1 }
				],
				true
			);
			h.frame();
			expect(h.built).toEqual(new Set(['b']));
		} finally {
			setReversedDepth(false);
		}
	});

	it('leaves the room of a halo that another holder drew', () => {
		const h = harness([{ body: body('a', 0), score: 3 }]);
		h.bodyObjects.set('a', {} as BodyObjects);
		h.frame();
		expect(h.built.size).toBe(0);
	});

	it('keeps a picked halo against one a little more prominent', () => {
		const offers: Offer[] = [{ body: body('a', 0), score: 2 }];
		const h = harness(offers);
		h.frame();
		offers.push({ body: body('b', 1), score: 3 });
		h.frame();
		expect(h.built).toEqual(new Set(['a']));
		offers.push({ body: body('c', 2), score: 5 });
		// It stays out its dwell, then fades out.
		for (let i = 0; i < 5; i++) h.frame();
		expect(h.built).toEqual(new Set(['c']));
	});

	it('fades a halo in, and out once let go', () => {
		const offers: Offer[] = [{ body: body('a', 0), score: 1 }];
		const h = harness(offers);
		h.frame(0);
		expect(h.view.shares.get('a')).toBe(0);
		h.frame(150);
		expect(h.view.shares.get('a')).toBeCloseTo(0.5);
		h.frame(1000);
		expect(h.view.shares.get('a')).toBe(1);
		// Out of the sky of stars: it fades out, then is taken down.
		h.frame(150, false);
		expect(h.view.shares.get('a')).toBeCloseTo(0.5);
		expect(h.built).toEqual(new Set(['a']));
		h.frame(1000, false);
		expect(h.view.shares.has('a')).toBe(false);
		expect(h.built.size).toBe(0);
	});
});
