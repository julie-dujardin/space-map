import { describe, expect, it } from 'vitest';
import { Matrix4, Vector3 } from 'three';
import {
	PC_SCENE,
	boxDistance,
	boxMagnitude,
	childCentre,
	icrsToTree,
	knownOffsets,
	nodeOrigin,
	sceneToTree,
	treeMatrixElements,
	treeScale,
	treeToScene
} from './tree';

describe('render tree geometry', () => {
	it('places child k on the + side of each axis whose bit is set', () => {
		expect(childCentre([0, 0, 0], 8, 0)).toEqual([-4, -4, -4]);
		expect(childCentre([0, 0, 0], 8, 1)).toEqual([4, -4, -4]);
		expect(childCentre([0, 0, 0], 8, 6)).toEqual([-4, 4, 4]);
		expect(childCentre([10, 0, 0], 8, 7)).toEqual([14, 4, 4]);
	});

	it('measures the distance to a box, 0 inside it', () => {
		expect(boxDistance([1, 1, 1], [0, 0, 0], 2)).toBe(0);
		expect(boxDistance([5, 0, 0], [0, 0, 0], 2)).toBe(3);
		expect(boxDistance([5, 6, 0], [0, 0, 0], 2)).toBe(5);
	});

	it('gives the magnitude of a box from its range', () => {
		expect(boxMagnitude(0, 10, 6.5)).toBe(-Infinity);
		expect(boxMagnitude(10, 10, 6.5)).toBeCloseTo(6.5, 12);
		expect(boxMagnitude(100, 10, 6.5)).toBeCloseTo(11.5, 12);
		expect(boxMagnitude(1, 0, 6.5)).toBe(Infinity);
	});
});

describe('tree frame', () => {
	it('has a parsec of 206,265 AU', () => {
		expect(PC_SCENE / 10).toBeCloseTo(206264.806, 3);
	});

	it('round-trips a scene position', () => {
		const p = treeToScene(1.5, -2.25, 3, { x: 0, y: 0, z: 0 });
		const back = sceneToTree(p.x, p.y, p.z);
		expect(back[0]).toBeCloseTo(1.5, 12);
		expect(back[1]).toBeCloseTo(-2.25, 12);
		expect(back[2]).toBeCloseTo(3, 12);
	});

	it('keeps the vernal equinox on scene +x and sends the celestial pole up', () => {
		const x = treeToScene(1, 0, 0, { x: 0, y: 0, z: 0 });
		expect([x.x, x.y, x.z]).toEqual([PC_SCENE, 0, -0]);
		const pole = treeToScene(0, 0, 1, { x: 0, y: 0, z: 0 });
		expect(pole.y / PC_SCENE).toBeCloseTo(Math.cos((23.4392911 * Math.PI) / 180), 12);
	});

	it('takes a record position to the tree', () => {
		const p = icrsToTree(90, 0, 2);
		expect(p[0]).toBeCloseTo(0, 12);
		expect(p[1]).toBeCloseTo(2, 12);
		expect(p[2]).toBeCloseTo(0, 12);
		expect(icrsToTree(0, 90, 1)[2]).toBeCloseTo(1, 12);
	});

	it('builds the matrix that shifts the tree by the focus', () => {
		const focus: [number, number, number] = [3, -4, 5];
		const m = new Matrix4().fromArray(treeMatrixElements(focus, []));
		const v = new Vector3(0.25, -1, 2).applyMatrix4(m);
		const want = treeToScene(0.25, -1, 2, { x: 0, y: 0, z: 0 });
		expect(v.x).toBeCloseTo(want.x - 3, 6);
		expect(v.y).toBeCloseTo(want.y + 4, 6);
		expect(v.z).toBeCloseTo(want.z - 5, 6);
	});
});

describe('a tree in another unit', () => {
	it('takes parsecs and megaparsecs, and no unit it does not know', () => {
		expect(treeScale('pc')).toBe(1);
		expect(treeScale('Mpc')).toBe(1e6);
		expect(treeScale('kpc')).toBeNull();
	});

	it('scales the frame by its unit', () => {
		const pc = treeToScene(2e6, 0, -1e6, { x: 0, y: 0, z: 0 });
		const mpc = treeToScene(2, 0, -1, { x: 0, y: 0, z: 0 }, 1e6);
		expect(mpc.x).toBeCloseTo(pc.x, 0);
		expect(mpc.z).toBeCloseTo(pc.z, 0);
		const back = sceneToTree(mpc.x, mpc.y, mpc.z, 1e6);
		expect(back[0]).toBeCloseTo(2, 12);
		expect(back[2]).toBeCloseTo(-1, 12);
		const m = new Matrix4().fromArray(treeMatrixElements([0, 0, 0], [], 1e6));
		const v = new Vector3(2, 0, -1).applyMatrix4(m);
		expect(v.x / mpc.x).toBeCloseTo(1, 12);
	});
});

describe("where a node's offsets start", () => {
	it('is the centre by default', () => {
		expect(nodeOrigin([5, -5, 1], 2, undefined)).toEqual([5, -5, 1]);
		expect(nodeOrigin([5, -5, 1], 2, 'centre')).toEqual([5, -5, 1]);
	});

	it('is the point of the box nearest the barycentre, which is the barycentre inside it', () => {
		expect(nodeOrigin([5, -5, 1], 2, 'nearest-to-origin')).toEqual([3, -3, 0]);
		expect(nodeOrigin([1, 1, 1], 8, 'nearest-to-origin')).toEqual([0, 0, 0]);
	});

	it('refuses a rule it does not know', () => {
		expect(() => nodeOrigin([0, 0, 0], 1, 'corner')).toThrow();
		expect(knownOffsets('corner')).toBe(false);
		expect([undefined, 'centre', 'nearest-to-origin'].every(knownOffsets)).toBe(true);
	});
});
