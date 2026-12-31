import { PerspectiveCamera, Quaternion, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { LookOrbitControls, MAX_TILT } from './look-controls';

type Listener = (event: unknown) => void;

/** Just enough of a canvas for OrbitControls, with its listeners kept so a
 *  test can press buttons on it. */
function fakeCanvas() {
	const listeners = new Map<string, Listener[]>();
	const add = (type: string, fn: Listener) =>
		listeners.set(type, [...(listeners.get(type) ?? []), fn]);
	const remove = (type: string, fn: Listener) =>
		listeners.set(
			type,
			(listeners.get(type) ?? []).filter((f) => f !== fn)
		);
	const ownerDocument = { addEventListener: add, removeEventListener: remove };
	const canvas = {
		style: {},
		clientWidth: 1000,
		clientHeight: 1000,
		ownerDocument,
		addEventListener: add,
		removeEventListener: remove,
		getRootNode: () => ({ addEventListener() {}, removeEventListener() {} }),
		setPointerCapture() {},
		releasePointerCapture() {},
		getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 1000 })
	};
	const fire = (type: string, event: object) => {
		for (const fn of listeners.get(type) ?? []) fn({ preventDefault() {}, ...event });
	};
	return { canvas: canvas as unknown as HTMLElement, fire };
}

const RADIUS = 1;
/** Orbit radius of the camera: 0.4 radii up, where the view tilts freely. */
const ORBIT = 1.4;

function setup(
	radius: number | null = RADIUS,
	orbit = ORBIT,
	relief: (direction: Vector3) => number = () => 0,
	horizon = false
) {
	const camera = new PerspectiveCamera(50, 1, 0.001, 100);
	camera.position.set(0, 0, orbit);
	const { canvas, fire } = fakeCanvas();
	/** The drawn ground, which a test can refine under the view. */
	const ground = { radius };
	/** Times the controls reported a turn that settled. */
	const reports = { settled: 0 };
	const controls = new LookOrbitControls(
		camera,
		canvas,
		{
			radius: (n) => (ground.radius === null ? null : ground.radius + relief(n)),
			horizon: () => horizon
		},
		() => reports.settled++
	);
	controls.update();
	const middleDrag = (dx: number, dy: number) => {
		const base = { pointerId: 1, pointerType: 'mouse', button: 1, clientX: 500, clientY: 500 };
		fire('pointerdown', base);
		fire('pointermove', { ...base, clientX: 500 + dx, clientY: 500 + dy });
		fire('pointerup', { ...base, clientX: 500 + dx, clientY: 500 + dy });
	};
	/** Two fingers come down at `from`, go to `to` in `steps` even moves each,
	 *  one finger and then the other, and lift. */
	const twoFingers = (
		from: [[number, number], [number, number]],
		to: [[number, number], [number, number]],
		steps = 20
	) => {
		const at = (id: number, [x, y]: [number, number]) => ({
			pointerId: id,
			pointerType: 'touch',
			button: 0,
			pageX: x,
			pageY: y,
			clientX: x,
			clientY: y
		});
		const lerp = (i: number, t: number): [number, number] => [
			from[i][0] + (to[i][0] - from[i][0]) * t,
			from[i][1] + (to[i][1] - from[i][1]) * t
		];
		fire('pointerdown', at(1, from[0]));
		fire('pointerdown', at(2, from[1]));
		for (let step = 1; step <= steps; step++) {
			fire('pointermove', at(1, lerp(0, step / steps)));
			fire('pointermove', at(2, lerp(1, step / steps)));
		}
		fire('pointerup', at(1, to[0]));
		fire('pointerup', at(2, to[1]));
		controls.update();
	};
	/** A touch event for finger `id` at (x, y), `t` ms in. */
	const touch = (type: string, id: number, x: number, y: number, t: number) =>
		fire(type, {
			pointerId: id,
			pointerType: 'touch',
			button: 0,
			pageX: x,
			pageY: y,
			clientX: x,
			clientY: y,
			timeStamp: t
		});
	return { camera, controls, ground, reports, middleDrag, twoFingers, touch };
}

/** The ground point the untilted camera looks straight down on. */
function groundUnder(position: Vector3): Vector3 {
	return position.clone().normalize().multiplyScalar(RADIUS);
}

function viewCentreOffset(camera: PerspectiveCamera, point: Vector3): number {
	camera.updateMatrixWorld();
	const ndc = point.clone().project(camera);
	return Math.hypot(ndc.x, ndc.y);
}

describe('LookOrbitControls', () => {
	describe('over a horizon', () => {
		const overHole = (orbit: number) => setup(RADIUS, orbit, undefined, true);
		const away = (camera: PerspectiveCamera) =>
			camera.getWorldDirection(new Vector3()).angleTo(camera.position.clone().normalize());

		it('turns about the camera', () => {
			const { camera, middleDrag } = overHole(5);
			const before = camera.position.clone();
			middleDrag(0, -200);
			expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
			expect(away(camera)).toBeLessThan(Math.PI - 0.1);
		});

		it('stops short of looking back from out past the photon sphere', () => {
			const { camera, middleDrag } = overHole(5);
			middleDrag(0, -5000);
			expect(Math.PI - away(camera)).toBeCloseTo(MAX_TILT, 9);
		});

		it('looks straight back near it', () => {
			const { camera, controls, middleDrag } = overHole(1.1);
			middleDrag(0, -5000);
			expect(away(camera)).toBeLessThan(1e-6);
			expect(controls.look.tilt).toBeCloseTo(Math.PI, 9);
		});

		it('gives the turn back up as the camera leaves it', () => {
			const { camera, controls, middleDrag } = overHole(1.1);
			middleDrag(0, -5000);
			controls.moveOrbit((orbit) => orbit.multiplyScalar(2));
			controls.update();
			expect(controls.look.tilt).toBeCloseTo(MAX_TILT, 9);
			expect(Math.PI - away(camera)).toBeCloseTo(MAX_TILT, 9);
		});

		it('does not tilt far from it', () => {
			const { controls, middleDrag } = overHole(25);
			middleDrag(0, -200);
			expect(controls.turned).toBe(false);
		});

		it('has no ground to land on', () => {
			const { controls } = overHole(5);
			const from = new Vector3(0, 0, 5);
			expect(controls.groundAlong(from, new Vector3(0, 0, -1), new Vector3())).toBe(false);
			expect(controls.looksOver(from, new Vector3(0, 0, RADIUS))).toBe(false);
		});
	});

	describe('the view of the ground', () => {
		const from = new Vector3(0, 0, RADIUS + 0.01);

		it('is what the camera looks at', () => {
			const dir = new Vector3(1, 0, -1).normalize();
			const { ground, range, tilt, back } = setup().controls.groundView(from, dir, RADIUS);
			expect(ground.clone().addScaledVector(dir, -range).distanceTo(from)).toBeLessThan(1e-9);
			expect(ground.length()).toBeCloseTo(RADIUS, 9);
			expect(tilt).toBeCloseTo(Math.PI / 4 + Math.atan2(ground.x, ground.z), 6);
			expect(back.x).toBeLessThan(-0.99);
		});

		it('is the ground under a camera that looks at none', () => {
			const { ground, range, tilt, back } = setup().controls.groundView(
				from,
				new Vector3(1, 0, 0),
				RADIUS
			);
			expect(ground.distanceTo(new Vector3(0, 0, RADIUS))).toBeLessThan(1e-9);
			expect(range).toBeCloseTo(0.01, 9);
			expect(tilt).toBeCloseTo(0, 6);
			expect(Math.abs(back.dot(ground))).toBeLessThan(1e-9);
		});
	});

	describe('standing over ground', () => {
		const GROUND = new Vector3(0, 0, RADIUS);
		/** A camera `range` from the ground, `elevation` degrees over its level. */
		const seenFrom = (range: number, elevation: number) => {
			const e = (elevation * Math.PI) / 180;
			return new Vector3(range * Math.cos(e), 0, RADIUS + range * Math.sin(e));
		};
		const stand = (from: Vector3) => {
			const out = new Vector3();
			return setup().controls.standOver(from, GROUND, out) ? out : null;
		};

		it('stays where the tilt is allowed', () => {
			const from = seenFrom(0.01, 30);
			expect(stand(from)).toEqual(from);
		});

		it('rises to the steepest tilt, at the same range and heading', () => {
			for (const elevation of [5, -5]) {
				const out = stand(seenFrom(0.01, elevation))!;
				expect(out.distanceTo(seenFrom(0.01, 90 - (MAX_TILT * 180) / Math.PI))).toBeLessThan(1e-12);
			}
		});

		it('gives up on ground past the horizon', () => {
			expect(stand(seenFrom(0.2, -5))).toBeNull();
		});
	});

	it('tilts about the ground at the centre of the view', () => {
		const { camera, middleDrag } = setup();
		const ground = groundUnder(camera.position);
		const range = camera.position.distanceTo(ground);
		middleDrag(0, -200);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
		expect(camera.position.distanceTo(ground)).toBeCloseTo(range, 9);
		expect(camera.position.length()).toBeLessThan(ORBIT);
		expect(camera.position.y).toBeLessThan(0);
	});

	it('turns the heading about the ground without moving it', () => {
		const { camera, middleDrag } = setup();
		const ground = groundUnder(camera.position);
		middleDrag(0, -200);
		const tilted = camera.position.clone();
		middleDrag(300, 0);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
		expect(camera.position.distanceTo(tilted)).toBeGreaterThan(0.1);
		expect(camera.position.length()).toBeCloseTo(tilted.length(), 9);
	});

	it('stops short of the horizon', () => {
		const { camera, middleDrag } = setup();
		const ground = groundUnder(camera.position);
		middleDrag(0, -5000);
		const view = camera.getWorldDirection(new Vector3());
		const down = ground.clone().normalize().negate();
		expect(view.angleTo(down)).toBeCloseTo(MAX_TILT, 9);
	});

	it('keeps the tilt while the orbit moves under it', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		const tiltedDistance = camera.position.length();
		controls.rotateLeft(0.5);
		controls.update();
		expect(controls.orbitPosition.length()).toBeCloseTo(ORBIT, 9);
		expect(viewCentreOffset(camera, groundUnder(controls.orbitPosition))).toBeLessThan(1e-9);
		expect(camera.position.length()).toBeCloseTo(tiltedDistance, 9);
	});

	it('carries the tilted view round with a spin, tilt and all', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		const spin = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), 0.3);
		const ground = groundUnder(controls.orbitPosition).applyQuaternion(spin);
		const expected = camera.position.clone().applyQuaternion(spin);
		controls.carry(spin);
		controls.update();
		expect(camera.position.distanceTo(expected)).toBeLessThan(1e-9);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
	});

	it('ends the turn where the view stands when something else takes the camera', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		const before = camera.position.clone();
		controls.endLook();
		controls.update();
		expect(controls.turned).toBe(false);
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
	});

	it('takes a clamp push into an orbit that moved into the ground', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		controls.rotateLeft(0.01);
		controls.update();
		const ground = groundUnder(controls.orbitPosition);
		camera.position.multiplyScalar(1.02);
		const pushed = camera.position.clone();
		controls.adoptPlacement();
		controls.update();
		expect(controls.turned).toBe(true);
		expect(camera.position.distanceTo(pushed)).toBeLessThan(1e-9);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
	});

	it('lets a push from ground rising under a still view last only as long', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		controls.update();
		const before = camera.position.clone();
		camera.position.multiplyScalar(1.02);
		controls.adoptPlacement();
		controls.update();
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
	});

	it('moves the orbit for a limit, the turn going along', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		controls.moveOrbit((orbit) => orbit.multiplyScalar(1.1));
		expect(controls.orbitPosition.length()).toBeCloseTo(ORBIT * 1.1, 9);
		expect(viewCentreOffset(camera, groundUnder(controls.orbitPosition))).toBeLessThan(1e-9);
		expect(controls.turned).toBe(true);
	});

	it('lets go of the tilt where another writer put the camera', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		camera.position.set(2, 0, 0);
		controls.update();
		expect(controls.orbitPosition).toBe(camera.position);
		expect(viewCentreOffset(camera, new Vector3())).toBeLessThan(1e-9);
	});

	it('takes a clamp push as its own placement', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(0, -200);
		camera.position.multiplyScalar(1.01);
		controls.adoptPlacement();
		controls.update();
		expect(controls.orbitPosition).not.toBe(camera.position);
	});

	it('eases the angles out from half a radius up, and does not give them back', () => {
		const { controls, middleDrag } = setup();
		middleDrag(0, -5000);
		// 0.75 radii up allows half of each angle.
		controls.dollyIn(1.75 / ORBIT);
		controls.update();
		const eased = controls['tilt'];
		expect(eased).toBeCloseTo(MAX_TILT / 2, 9);
		controls.dollyIn(ORBIT / 1.75);
		controls.update();
		expect(controls['tilt']).toBeCloseTo(eased, 9);
	});

	it('is back on the plain orbit a radius up', () => {
		const { camera, controls, middleDrag } = setup();
		middleDrag(150, -200);
		controls.dollyIn(2.2 / ORBIT);
		controls.update();
		expect(controls.orbitPosition).toBe(camera.position);
		expect(viewCentreOffset(camera, new Vector3())).toBeLessThan(1e-9);
	});

	it('does not tilt out in space', () => {
		const { camera, middleDrag } = setup(RADIUS, 3);
		const before = camera.position.clone();
		middleDrag(0, -200);
		expect(camera.position.toArray()).toEqual(before.toArray());
	});

	it('does nothing where there is no surface to tilt over', () => {
		const { camera, middleDrag } = setup(null);
		const before = camera.position.clone();
		middleDrag(0, -200);
		expect(camera.position.toArray()).toEqual(before.toArray());
	});

	it('moves the ground the way a drag goes after a turn', () => {
		const { camera, controls, middleDrag } = setup();
		// Half a viewport height left is a quarter turn.
		middleDrag(-500, 0);
		camera.updateMatrixWorld();
		const right = new Vector3(1, 0, 0).applyQuaternion(camera.quaternion);
		const before = camera.position.clone();
		controls.rotateLeft(0.1);
		controls.update();
		const moved = camera.position.clone().sub(before);
		expect(moved.dot(right)).toBeLessThan(-0.1);
		expect(moved.length()).toBeCloseTo(-moved.dot(right), 2);
	});
});

describe('LookOrbitControls heading', () => {
	/** A camera far enough out that the view does not tilt. */
	const FAR = 3;

	it('goes over the pole without spinning, south up past it and left there', () => {
		const { camera, controls } = setup(RADIUS, FAR);
		const step = 0.02;
		let last = camera.quaternion.clone();
		for (let i = 0; i < Math.PI / 2 / step + 20; i++) {
			controls.rotateUp(step);
			controls.update();
			expect(camera.quaternion.angleTo(last)).toBeLessThan(step * 1.01);
			last = camera.quaternion.clone();
		}
		expect(camera.position.y).toBeGreaterThan(0);
		expect(camera.position.z).toBeLessThan(0);
		expect(Math.abs(controls.look.heading)).toBeCloseTo(Math.PI, 9);
		// Well off north, a drag leaves it be.
		for (let i = 0; i < 20; i++) {
			controls.rotateLeft(step);
			controls.update();
		}
		expect(Math.abs(controls.look.heading)).toBeGreaterThan(Math.PI / 2);
	});

	it('pulls the drift of a sideways drag back to north', () => {
		const { camera, controls } = setup(RADIUS, FAR);
		controls.rotateUp(0.7);
		controls.update();
		for (let i = 0; i < 100; i++) {
			controls.rotateLeft(0.02);
			controls.update();
		}
		expect(camera.position.y).toBeGreaterThan(1.5);
		expect(controls.look.heading).toBeCloseTo(0, 6);
	});

	it('lets a drag near the pole drift off north', () => {
		const { controls } = setup(RADIUS, FAR);
		controls.rotateUp(1.45);
		controls.update();
		for (let i = 0; i < 20; i++) {
			controls.rotateLeft(0.02);
			controls.update();
		}
		expect(Math.abs(controls.look.heading)).toBeGreaterThan(0.1);
	});

	it('pulls a heading turned near north back to it on a drag', () => {
		const { controls, middleDrag } = setup(RADIUS, FAR);
		controls.rotateUp(0.7);
		controls.update();
		middleDrag(-50, 0);
		expect(controls.look.heading).toBeGreaterThan(0.1);
		for (let i = 0; i < 50; i++) {
			controls.rotateLeft(0.02);
			controls.update();
		}
		expect(controls.look.heading).toBeCloseTo(0, 6);
	});

	it('leaves a heading turned well off north to a drag', () => {
		const { controls, middleDrag } = setup(RADIUS, FAR);
		controls.rotateUp(0.7);
		controls.update();
		middleDrag(-500, 0);
		expect(controls.look.heading).toBeCloseTo(Math.PI / 2, 9);
		// Sideways along the latitude: the screen's up now points along it.
		for (let i = 0; i < 50; i++) {
			controls.rotateUp(0.02);
			controls.update();
		}
		expect(controls.look.heading).toBeGreaterThan(Math.PI / 2 + 0.3);
	});

	it('turns back to north on a reset, keeping the tilt', () => {
		const { controls, middleDrag } = setup();
		controls.enableDamping = true;
		middleDrag(300, -200);
		for (let i = 0; i < 300; i++) controls.update();
		const { tilt, heading } = controls.look;
		expect(Math.abs(heading)).toBeGreaterThan(0.5);
		controls.resetNorth();
		controls.update();
		expect(Math.abs(controls.look.heading)).toBeLessThan(Math.abs(heading));
		for (let i = 0; i < 300; i++) controls.update();
		expect(controls.look.heading).toBeCloseTo(0, 9);
		expect(controls.look.tilt).toBeCloseTo(tilt, 9);
	});

	it('points north up when placed level', () => {
		const { camera, controls, middleDrag } = setup(RADIUS, FAR);
		middleDrag(-300, 0);
		camera.position.set(1, 2, 2);
		controls.update();
		controls.setLook({ tilt: 0, heading: 0 });
		expect(controls.look.heading).toBeCloseTo(0, 12);
		const up = new Vector3(0, 1, 0).applyQuaternion(camera.quaternion);
		expect(up.dot(new Vector3(1, 2, 2).normalize())).toBeCloseTo(0, 12);
	});

	it('keeps the roll when placed again straight over a pole', () => {
		const { camera, controls } = setup(RADIUS, FAR);
		camera.position.set(0, FAR, 0);
		controls.update();
		controls.setLook({ tilt: 0, heading: 0.5 });
		const once = camera.quaternion.clone();
		controls.setLook({ tilt: 0, heading: 0.5 });
		expect(camera.quaternion.angleTo(once)).toBeLessThan(1e-6);
	});

	it('turns on with a reset while north still turns to a new reference', () => {
		const { camera, controls } = setup(RADIUS, FAR);
		controls.setLook({ tilt: 0, heading: 0 });
		controls.resetNorth();
		controls.northSettled = false;
		const swing = new Vector3(0, 0, 1);
		// The switch starts slowly: no turn of north to see on its first frame.
		controls.update();
		for (let i = 1; i <= 30; i++) {
			camera.up.set(0, 1, 0).applyAxisAngle(swing, (0.4 * i) / 30);
			controls.update();
		}
		controls.northSettled = true;
		for (let i = 0; i < 300; i++) controls.update();
		expect(controls.look.heading).toBeCloseTo(0, 6);
	});

	it('lets go of a placed heading once the reader moves', () => {
		const { camera, controls } = setup(RADIUS, FAR);
		controls.setLook({ tilt: 0, heading: 0.7 });
		controls.dispatchEvent({ type: 'start' });
		let last = camera.quaternion.clone();
		for (let i = 0; i < 200; i++) {
			controls.rotateUp(0.02);
			controls.update();
			expect(camera.quaternion.angleTo(last)).toBeLessThan(0.02 * 1.01);
			last = camera.quaternion.clone();
		}
	});
});

describe('LookOrbitControls refining ground', () => {
	/** Coarse ground, 0.1% low, as before the detailed terrain loads. */
	const COARSE = RADIUS * 0.999;
	const LOOK = { tilt: 0.6, heading: 0.4 };

	it('puts a placed view where its angles stand over the finer ground', () => {
		const { camera, controls, ground } = setup(COARSE);
		controls.setLook(LOOK);
		ground.radius = RADIUS;
		controls.update();
		const fine = setup(RADIUS);
		fine.controls.setLook(LOOK);
		expect(camera.position.distanceTo(fine.camera.position)).toBeLessThan(1e-12);
		expect(viewCentreOffset(camera, groundUnder(controls.orbitPosition))).toBeLessThan(1e-9);
	});

	it('keeps the camera where the reader left it, turned onto the finer ground', () => {
		const { camera, controls, ground, reports, middleDrag } = setup(COARSE);
		middleDrag(0, -200);
		const before = camera.position.clone();
		const { settled } = reports;
		ground.radius = RADIUS;
		controls.update();
		expect(reports.settled).toBe(settled + 1);
		expect(controls.turned).toBe(true);
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
		expect(viewCentreOffset(camera, groundUnder(controls.orbitPosition))).toBeLessThan(1e-9);
	});

	it('stops following once the reader takes the placed view', () => {
		const { camera, controls, ground, middleDrag } = setup(COARSE);
		controls.setLook(LOOK);
		middleDrag(0, 0);
		const before = camera.position.clone();
		ground.radius = RADIUS;
		controls.update();
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
	});
});

describe('LookOrbitControls over relief', () => {
	/** Ridges across the way of a sideways drag, 8 km on an Earth. */
	const relief = (n: Vector3) => 0.0013 * Math.sin(Math.atan2(n.x, n.z) * 300) ** 2;
	const NEAR = 1.01;

	function tilted() {
		const view = setup(RADIUS, NEAR, relief);
		view.middleDrag(0, -350);
		expect(view.controls.look.tilt).toBeGreaterThan(1);
		return view;
	}

	it('holds its height through a drag', () => {
		const { camera, controls } = tilted();
		const height = camera.position.length();
		for (let i = 0; i < 60; i++) {
			controls.rotateLeft(0.0007);
			controls.update();
			controls.adoptPlacement();
			expect(camera.position.length()).toBeCloseTo(height, 9);
		}
	});

	it('turns about the ground at its centre again once at rest, without moving', () => {
		const { camera, controls, middleDrag } = tilted();
		for (let i = 0; i < 7; i++) {
			controls.rotateLeft(0.0007);
			controls.update();
		}
		const before = camera.position.clone();
		const facing = camera.quaternion.clone();
		controls.update();
		controls.update();
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-9);
		expect(camera.quaternion.angleTo(facing)).toBeLessThan(1e-6);
		const n = controls.orbitPosition.clone().normalize();
		const ground = n.clone().multiplyScalar(RADIUS + relief(n));
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-4);
		middleDrag(0, 60);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-4);
	});

	it('reports nothing as the body turns under an orbit high over it', () => {
		const { camera, controls, reports, middleDrag } = setup(RADIUS, 1.7, relief);
		middleDrag(0, -200);
		controls.update();
		const { settled } = reports;
		const height = camera.position.length();
		const slide = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), 1e-4);
		for (let i = 0; i < 60; i++) {
			controls.carry(slide);
			controls.update();
		}
		expect(reports.settled).toBe(settled);
		expect(controls.turned).toBe(true);
		expect(camera.position.length()).toBeCloseTo(height, 9);
	});

	it('finds the ridge in front, not the ground past it', () => {
		// 70° slopes up to 2.5 km on an Earth, seen from 3 km up.
		const km = 1 / 6371;
		const halfWidth = 2.5 / Math.tan((70 * Math.PI) / 180);
		for (let away = 3; away < 8; away += 0.5) {
			const ridge = (n: Vector3) =>
				2.5 * km * Math.max(0, 1 - Math.abs(Math.atan2(n.x, n.z) / km - away) / halfWidth);
			const { controls } = setup(RADIUS, ORBIT, ridge);
			const from = new Vector3(0, 0, RADIUS + 3 * km);
			const slant = (78 * Math.PI) / 180;
			const hit = new Vector3();
			expect(
				controls.groundAlong(from, new Vector3(Math.sin(slant), 0, -Math.cos(slant)), hit)
			).toBe(true);
			expect(Math.abs(hit.x / km - away)).toBeLessThan(halfWidth);
		}
	});

	it('holds its height through a drag along the floor a clamp keeps', () => {
		const { camera, controls } = tilted();
		const floor = camera.position.length() * 1.0005;
		for (let i = 0; i < 60; i++) {
			controls.rotateLeft(0.0007);
			controls.update();
			if (camera.position.length() < floor) camera.position.setLength(floor);
			controls.adoptPlacement();
			expect(camera.position.length()).toBeCloseTo(floor, 9);
		}
		const before = camera.position.clone();
		for (let i = 0; i < 3; i++) controls.update();
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-9);
	});
});

describe('LookOrbitControls two fingers', () => {
	it('tilts the view as both fingers slide up side by side', () => {
		const { camera, controls, twoFingers } = setup();
		const ground = groundUnder(camera.position);
		twoFingers(
			[
				[400, 600],
				[600, 600]
			],
			[
				[400, 400],
				[600, 400]
			]
		);
		expect(controls.look.tilt).toBeGreaterThan(0.5);
		expect(controls.look.heading).toBeCloseTo(0, 9);
		expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
		// As far as a middle drag the same way.
		const twoFingerTilt = controls.look.tilt;
		controls.endLook();
		const fresh = setup();
		fresh.middleDrag(0, -200);
		expect(fresh.controls.look.tilt).toBeCloseTo(twoFingerTilt, 9);
	});

	it('turns the map with the fingers as they twist', () => {
		const { camera, controls, twoFingers } = setup();
		const c = [500, 500] as const;
		const at = (angle: number, r: number): [number, number] => [
			c[0] + r * Math.cos(angle),
			c[1] + r * Math.sin(angle)
		];
		// A ground point just right of the centre of the view.
		const point = new Vector3(0.05, 0, 1).normalize().multiplyScalar(RADIUS);
		camera.updateMatrixWorld();
		const before = point.clone().project(camera);
		expect(before.x).toBeGreaterThan(0);
		expect(before.y).toBeCloseTo(0, 9);
		// 60° clockwise on screen.
		const twist = Math.PI / 3;
		twoFingers([at(Math.PI, 100), at(0, 100)], [at(Math.PI + twist, 100), at(twist, 100)], 60);
		camera.updateMatrixWorld();
		const after = point.clone().project(camera);
		// Clockwise with y down is down the screen from the right: ndc y < 0.
		const turnedBy = -Math.atan2(after.y, after.x);
		expect(turnedBy).toBeGreaterThan(twist - 0.25);
		expect(turnedBy).toBeLessThan(twist);
		expect(controls.look.tilt).toBeCloseTo(0, 9);
	});

	it('turns the view with a twist out in space', () => {
		const { controls, twoFingers } = setup(RADIUS, 3);
		twoFingers(
			[
				[400, 500],
				[600, 500]
			],
			[
				[500, 400],
				[500, 600]
			]
		);
		expect(controls.look.heading).toBeGreaterThan(1);
		expect(controls.look.tilt).toBe(0);
	});

	it('still pinches to zoom', () => {
		const { camera, twoFingers } = setup();
		const range = camera.position.length();
		twoFingers(
			[
				[450, 500],
				[550, 500]
			],
			[
				[350, 500],
				[650, 500]
			]
		);
		expect(camera.position.length()).toBeLessThan(range);
	});
});

describe('LookOrbitControls glide', () => {
	it('carries a tilt on after the drag, to the whole of it', () => {
		const { controls, middleDrag } = setup();
		controls.enableDamping = true;
		controls.dampingFactor = 0.1;
		middleDrag(0, -200);
		controls.update();
		const full = (200 * Math.PI) / 1000;
		const soon = controls.look.tilt;
		expect(soon).toBeGreaterThan(0);
		expect(soon).toBeLessThan(full / 2);
		for (let i = 0; i < 300; i++) controls.update();
		expect(controls.look.tilt).toBeCloseTo(full, 4);
	});

	it('reports a change while the glide moves the camera, and none once it ends', () => {
		const { controls, middleDrag } = setup();
		controls.enableDamping = true;
		controls.dampingFactor = 0.1;
		middleDrag(0, -200);
		for (let i = 0; i < 5; i++) expect(controls.update()).toBe(true);
		for (let i = 0; i < 300; i++) controls.update();
		expect(controls.update()).toBe(false);
	});

	it('stops gliding when a finger comes down', () => {
		const { controls, middleDrag, touch } = setup();
		controls.enableDamping = true;
		controls.dampingFactor = 0.1;
		middleDrag(0, -200);
		for (let i = 0; i < 3; i++) controls.update();
		touch('pointerdown', 5, 500, 500, 0);
		const caught = controls.look.tilt;
		for (let i = 0; i < 50; i++) controls.update();
		expect(controls.look.tilt).toBeCloseTo(caught, 12);
	});

	it('stops gliding when something else takes the camera', () => {
		const { controls, middleDrag } = setup();
		controls.enableDamping = true;
		middleDrag(0, -200);
		controls.update();
		controls.endLook();
		controls.update();
		expect(controls.turned).toBe(false);
		for (let i = 0; i < 20; i++) controls.update();
		expect(controls.turned).toBe(false);
	});
});

describe('LookOrbitControls looking on at ground', () => {
	/** Camera 0.3 radii up, off the vertical of the ground it looks at. */
	const cases: [number, number, number][] = [
		[0.05, 0.02, 1],
		[0.3, 0.1, 0.95],
		[-0.2, 0.25, 0.95]
	];

	it('turns the view where the camera stands, onto the ground', () => {
		for (const g of cases) {
			const { camera, controls } = setup();
			camera.position.set(0.1, 0.05, 1.3);
			controls.update();
			const ground = new Vector3(...g).normalize();
			const before = camera.position.clone();
			const pose = controls.lookPose(before.clone(), ground, new Quaternion());
			controls.lookToward(ground);
			expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
			expect(viewCentreOffset(camera, ground)).toBeLessThan(1e-9);
			expect(camera.quaternion.angleTo(pose)).toBeLessThan(1e-6);
			controls.update();
			expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
		}
	});

	it('holds the view in space while north turns under a turn of its own', () => {
		const { camera, controls } = setup();
		camera.position.set(0.1, 0.05, 1.3);
		controls.update();
		const ground = new Vector3(0.3, 0.1, 0.95).normalize();
		controls.lookToward(ground);
		const before = camera.position.clone();
		const quat = camera.quaternion.clone();
		camera.up.set(0.3, 1, 0).normalize();
		controls.update();
		expect(camera.position.distanceTo(before)).toBeLessThan(1e-12);
		expect(camera.quaternion.angleTo(quat)).toBeLessThan(1e-6);
	});

	it('keeps a placed bearing off north while north turns', () => {
		const { camera, controls } = setup();
		controls.setLook({ tilt: 0.6, heading: 0.4 });
		camera.up.set(0.3, 1, 0).normalize();
		controls.update();
		expect(controls.look.heading).toBeCloseTo(0.4, 12);
	});
});

describe('LookOrbitControls wheel', () => {
	/** The ground under pixel (x, y) of the 1000 px fake canvas, or null. */
	function groundAt(camera: PerspectiveCamera, x: number, y: number): Vector3 | null {
		camera.updateMatrixWorld();
		const dir = new Vector3(x / 500 - 1, 1 - y / 500, 0.5)
			.unproject(camera)
			.sub(camera.position)
			.normalize();
		const b = camera.position.dot(dir);
		const disc = b * b - (camera.position.lengthSq() - RADIUS * RADIUS);
		return disc < 0 ? null : camera.position.clone().addScaledVector(dir, -b - Math.sqrt(disc));
	}

	function pixelOf(camera: PerspectiveCamera, point: Vector3): [number, number] {
		camera.updateMatrixWorld();
		const ndc = point.clone().project(camera);
		return [(ndc.x + 1) * 500, (1 - ndc.y) * 500];
	}

	function wheelSetup(tilted: boolean, orbit = ORBIT) {
		const camera = new PerspectiveCamera(50, 1, 0.001, 100);
		camera.position.set(0, 0, orbit);
		const { canvas, fire } = fakeCanvas();
		const controls = new LookOrbitControls(camera, canvas, { radius: () => RADIUS });
		controls.enableDamping = false;
		controls.update();
		if (tilted) {
			const base = { pointerId: 1, pointerType: 'mouse', button: 1, clientX: 500, clientY: 500 };
			fire('pointerdown', base);
			fire('pointermove', { ...base, clientY: 400, clientX: 560 });
			fire('pointerup', { ...base, clientY: 400, clientX: 560 });
		}
		const wheel = (x: number, y: number, deltaY: number) =>
			fire('wheel', { clientX: x, clientY: y, deltaY, deltaMode: 0, ctrlKey: false });
		return { camera, controls, wheel };
	}

	for (const tilted of [false, true]) {
		it(`keeps the ground under the pointer${tilted ? ' in a tilted view' : ''}`, () => {
			const { camera, controls, wheel } = wheelSetup(tilted);
			const ground = groundAt(camera, 700, 650)!;
			const range = controls.orbitPosition.length();
			wheel(700, 650, -100);
			expect(controls.orbitPosition.length()).toBeLessThan(range);
			const [x, y] = pixelOf(camera, ground);
			expect(x).toBeCloseTo(700, 1);
			expect(y).toBeCloseTo(650, 1);
		});
	}

	it('leaves the orbit alone where the host barred turning it', () => {
		const { camera, controls, wheel } = wheelSetup(false);
		controls.enableRotate = false;
		const before = camera.position.clone().normalize();
		wheel(700, 650, -100);
		expect(controls.orbitPosition.length()).toBeLessThan(ORBIT);
		expect(camera.position.clone().normalize().angleTo(before)).toBeLessThan(1e-12);
	});

	it('zooms on the centre off the ground', () => {
		const { camera, controls, wheel } = wheelSetup(false, 3);
		const before = camera.position.clone().normalize();
		wheel(990, 10, -100);
		expect(controls.orbitPosition.length()).toBeLessThan(3);
		expect(camera.position.clone().normalize().angleTo(before)).toBeLessThan(1e-12);
	});
});
