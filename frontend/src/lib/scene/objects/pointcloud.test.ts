import { describe, expect, it } from 'vitest';
import { BufferGeometry, Points } from 'three';
import type { PositionedBody } from '#lib/types/objects.ts';
import { setMoonPositions } from './pointcloud';

const moon = (position: [number, number, number] | null) => ({ position }) as PositionedBody;

describe('moon dots', () => {
	// Saturn's moons found after 1991 have no place on a 1991 page.
	const moons = [moon([1, 2, 3]), moon(null), moon([4, 5, 6])];

	it('keeps one slot per moon, a moon with no place left empty', () => {
		const points = new Points(new BufferGeometry());
		setMoonPositions(points, moons, [1, 1, 1]);
		const a = [...(points.geometry.getAttribute('position').array as Float32Array)];
		expect(a.slice(0, 3)).toEqual([0, 1, 2]);
		expect(a.slice(3, 6).every(Number.isNaN)).toBe(true);
		expect(a.slice(6, 9)).toEqual([3, 4, 5]);
	});

	it('never has three size the cloud over an empty slot', () => {
		const points = new Points(new BufferGeometry());
		setMoonPositions(points, moons, [0, 0, 0]);
		// Set, so the renderer's sort and the raycaster never compute it.
		expect(points.geometry.boundingSphere?.center.toArray()).toEqual([0, 0, 0]);
		expect(points.geometry.boundingSphere?.radius).toBe(Infinity);
	});
});
