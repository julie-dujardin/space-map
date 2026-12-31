import { Quaternion, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { GroundFlight, headingOver, type GroundView } from './ground-flight';

const NORTH = new Vector3(0, 1, 0);
const LOW = 1e-4;
/** Unit direction `deg` east of the start along the equator. */
const east = (deg: number) =>
	new Vector3(Math.sin((deg * Math.PI) / 180), 0, Math.cos((deg * Math.PI) / 180));
/** Level over the start, off to the south-west. */
const start = (tilt: number, range = LOW): GroundView => ({
	ground: east(0),
	range,
	tilt,
	back: new Vector3(-1, -1, 0).normalize()
});

function fly(
	deg: number,
	{
		tilt = 0.8,
		limit = () => Math.PI / 2,
		pose = new Quaternion()
	}: { tilt?: number; limit?: (height: number) => number; pose?: Quaternion } = {}
) {
	return new GroundFlight(start(tilt), { ground: east(deg), range: LOW, tilt }, pose, NORTH, limit);
}
const at = (flight: GroundFlight, t: number) => {
	const position = new Vector3();
	const quaternion = new Quaternion();
	flight.pose(t, position, quaternion);
	return { position, quaternion };
};

describe('GroundFlight', () => {
	it('leaves from the camera as it stands', () => {
		const pose = new Quaternion(0.1, 0.5, -0.3, 0.8).normalize();
		const { position, quaternion } = at(fly(90, { pose }), 0);
		const view = start(0.8);
		const want = view.ground
			.multiplyScalar(1 + LOW * Math.cos(0.8))
			.addScaledVector(view.back, LOW * Math.sin(0.8));
		expect(position.distanceTo(want)).toBeLessThan(1e-12);
		expect(quaternion.angleTo(pose)).toBeLessThan(1e-6);
	});

	it('ends looking at its target, at the tilt and heading asked for', () => {
		for (const deg of [1, 90, 179]) {
			const flight = fly(deg);
			const { position, quaternion } = at(flight, 1);
			const sight = east(deg).sub(position);
			expect(sight.length()).toBeCloseTo(LOW, 9);
			const forward = new Vector3(0, 0, -1).applyQuaternion(quaternion);
			expect(forward.angleTo(sight)).toBeLessThan(1e-6);
			expect(headingOver(east(deg), flight.to.back, NORTH)).toBeCloseTo(
				headingOver(east(0), start(0).back, NORTH)!,
				6
			);
		}
	});

	it('climbs with the distance, and passes the ground at an even speed for its height', () => {
		const peak = (deg: number) => {
			const flight = fly(deg, { tilt: 0 });
			let top = 0;
			for (let t = 0; t <= 1; t += 0.01) top = Math.max(top, at(flight, t).position.length() - 1);
			return top;
		};
		expect(peak(1)).toBeGreaterThan(50 * LOW);
		expect(peak(60)).toBeGreaterThan(20 * peak(1));

		const flight = fly(60, { tilt: 0 });
		const frame = 16 / flight.durationMs;
		for (let t = 0; t + frame <= 1; t += frame) {
			const [a, b] = [at(flight, t).position, at(flight, t + frame).position];
			const height = Math.min(a.length(), b.length()) - 1;
			expect(a.angleTo(b) / height).toBeLessThan(0.25);
		}
	});

	it('tilts no more than its height allows', () => {
		const flight = fly(120, { limit: (height) => (height > 0.5 ? 0 : 1) });
		const { position, quaternion } = at(flight, 0.5);
		const forward = new Vector3(0, 0, -1).applyQuaternion(quaternion);
		expect(forward.angleTo(position.negate())).toBeLessThan(1e-6);
	});

	it('ends over its ground as that is known by then', () => {
		let radius = 0.9;
		const to = { ground: east(40), range: LOW, tilt: 0 };
		const flight = new GroundFlight(
			start(0),
			to,
			new Quaternion(),
			NORTH,
			() => 0,
			() => radius
		);
		at(flight, 0.5);
		radius = 1.1;
		expect(at(flight, 1).position.length()).toBeCloseTo(1.1 + LOW, 9);
	});

	it('goes along as the body turns', () => {
		const flight = fly(40);
		const still = at(flight, 0.7).position;
		const turn = new Quaternion().setFromAxisAngle(NORTH, 0.3);
		flight.turn.copy(turn);
		expect(at(flight, 0.7).position.distanceTo(still.applyQuaternion(turn))).toBeLessThan(1e-12);
	});
});
