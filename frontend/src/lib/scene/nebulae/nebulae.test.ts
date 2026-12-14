/**
 * Which nebula a click takes: a centre near the click before an ellipse that
 * holds it, and none that is far off the view or that holds the camera. And
 * the sprites the glow takes, with the handover of a nebula with a 3D shape,
 * and when the colour pill shows. The rows of `gx/nebula`, in Mpc from their
 * node's origin. Where a label sits.
 */

import { describe, expect, it, vi } from 'vitest';
import { PerspectiveCamera, Scene } from 'three';
import { Container, type NodeInfo } from '#lib/fetch/extrasolar/container.ts';
import { encode } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';
import { PC_SCENE, sceneToTree, type Vec3 } from '#lib/scene/starfield/tree.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { MilkyWayGlow, NebulaGlow } from '#lib/scene/glow/milky-way.ts';
import type { Bands, GaussianSet } from '#lib/scene/glow/regions.ts';
import { labelDrop, NebulaLayer } from './nebulae';
import type { NebulaColour } from './colour';
import type { ShapeLayer, ShapedNebula } from './shapes';
import type { NebulaNode, NebulaTree } from './tree';

const VIEW_PX = 1000;
/** The class code of an H II region in the trees' metadata. */
const H_II = 6;

interface Row {
	towards: [number, number, number];
	pc: number;
	size: number;
	mag?: number;
}

/** The glow as a host with the volume glow draws it, with no dust. */
const GLOW: NebulaGlow = { gain: 1, shapes: 1000, dust: { columnTo: () => 0 } };
/** The sprites' bands: red in true colour, dark in narrowband. */
const spriteBands = (mode: NebulaColour): Bands => ({
	colour: [mode === 'true' ? [1, 0, 0] : [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]],
	k: [1, 1, 1, 1],
	observed: [false, false, false, false]
});

/** Rows by direction from the camera (scene axes), distance and semi-major
 *  axis in pc; IDs from 100. `files` are the shapes' by ID, `ready` those that
 *  draw, and `drawn` how the glow draws nebulae, null for not at all. The node
 *  is in `pcPerUnit`, its offsets from `origin` (pc). */
function layer(
	rows: Row[],
	files: Record<number, string> = {},
	ready: number[] = [],
	drawn: NebulaGlow | null = GLOW,
	{ pcPerUnit = 1, origin = [0, 0, 0] }: { pcPerUnit?: number; origin?: Vec3 } = {}
) {
	const columns: Record<string, number[]> = {};
	for (const name of ['x', 'y', 'z', 'size', 'minor', 'angle', 'mag', 'range']) {
		columns[name] = [];
	}
	for (const { towards, pc, size, mag } of rows) {
		const scale = (pc * PC_SCENE) / Math.hypot(...towards);
		const at = sceneToTree(towards[0] * scale, towards[1] * scale, towards[2] * scale);
		at.forEach((v, axis) => columns['xyz'[axis]].push((v - origin[axis]) / pcPerUnit));
		columns.size.push(size / pcPerUnit);
		columns.minor.push(NaN);
		columns.angle.push(NaN);
		columns.mag.push(mag ?? NaN);
		columns.range.push(1e6 / pcPerUnit);
	}
	const payload = encode(
		3,
		'0123456789abcdef',
		rows.length,
		[
			...Object.entries(columns).map(([name, values]) => ({
				name,
				type: 'float32' as const,
				values
			})),
			{ name: 'class', type: 'uint8' as const, values: rows.map(() => H_II) }
		],
		new Uint8Array(80)
	);
	const tree = {
		name: 'mw/nebula',
		update: vi.fn(),
		loaded: () => ({ epoch: 1, nodes: [node] }),
		classCodes: () => new Set([8, 9]),
		id: vi.fn(async (_name: string, row: number) => 100 + row)
	} as unknown as NebulaTree;
	const node: NebulaNode = {
		tree,
		name: 'r',
		info: {} as NodeInfo,
		container: new Container(payload.buffer as ArrayBuffer),
		origin,
		pcPerUnit,
		ids: { id: Float64Array.from(rows, (_, r) => 100 + r) } as NebulaNode['ids']
	};
	const ctx = {
		layers: { isVisible: () => false },
		nebulaColoursShown: false
	} as unknown as ContextManager;
	const shaped: ShapedNebula[][] = [];
	const shapes = {
		epoch: 0,
		fileOf: (id: number) => files[id],
		setNebulae: (list: ShapedNebula[]) => shaped.push(list),
		ready: (id: number) => ready.includes(id),
		spriteBands,
		update: vi.fn(() => []),
		dispose() {}
	} as unknown as ShapeLayer;
	const sent: ({ set: GaussianSet } | null)[] = [];
	const glow = {
		setNebulae: (s: { set: GaussianSet } | null) => sent.push(s),
		setShapes() {},
		nebulaGlow: () => drawn
	};
	const nebulae = new NebulaLayer(
		ctx,
		new Scene(),
		1,
		{ clientWidth: VIEW_PX, clientHeight: VIEW_PX } as HTMLCanvasElement,
		[tree],
		shapes,
		() => glow as unknown as MilkyWayGlow,
		() => {}
	);
	const camera = new PerspectiveCamera(60, 1, 1e-6, 1e12);
	camera.updateMatrixWorld();
	nebulae.update(camera, [0, 0, 0], undefined, 1, VIEW_PX, true, 0);
	return Object.assign(nebulae, { sent, shaped, context: ctx, shapeLayer: shapes });
}

/** px from the view's centre per unit of tan(angle off the axis). */
const PX = VIEW_PX / 2 / Math.tan(Math.PI / 6);

describe('a click on the nebulae', () => {
	const nebulae = () =>
		layer([
			// 0: a large nebula ahead, its ellipse about 170 px across each way.
			{ towards: [0, 0, -1], pc: 1000, size: 200 },
			// 1: a small one inside its ellipse.
			{ towards: [0.1, 0, -1], pc: 1000, size: 5 },
			// 2: far off the view's axis; its projected ellipse would cover the view.
			{ towards: [5, 0, -1], pc: 1000, size: 2000 },
			// 3: one that holds the camera.
			{ towards: [0, -0.3, -1], pc: 10, size: 100 }
		]);
	const pick = (x: number, y: number) => nebulae().pick(x, y, 10);

	it('takes the centre near the click before the ellipse that holds it', async () => {
		expect(await pick(VIEW_PX / 2 + 0.1 * PX - 2, VIEW_PX / 2)).toBe(101);
		expect(await pick(VIEW_PX / 2 - 50, VIEW_PX / 2)).toBe(100);
	});

	it('takes none far off the view, or one that holds the camera', () => {
		expect(pick(VIEW_PX - 20, VIEW_PX / 2)).toBeNull();
		expect(pick(VIEW_PX / 2, VIEW_PX / 2 + 0.3 * PX)).toBeNull();
	});
});

describe('the sprites of the nebulae', () => {
	it('hand a sprite over to its shape at its semi-major axis, and list each shaped nebula', () => {
		const { sent, shaped } = layer(
			[
				{ towards: [0, 0, -1], pc: 1000, size: 2, mag: 5 },
				{ towards: [1, 0, -1], pc: 2000, size: 3, mag: 6 },
				{ towards: [0, 1, -1], pc: 500, size: 1 }
			],
			{ 100: 'a', 101: 'b', 102: 'c' },
			[100, 102]
		);
		const { set } = sent.at(-1)!;
		// 101's shape does not draw (yet): its sprite stays whole.
		expect([...set.handover!]).toEqual([2, 0]);
		set.weights.subarray(0, 4).forEach((w) => expect(w).toBeCloseTo(10 ** -2, 9));
		expect(shaped.at(-1)!.map(({ id, file, scale, sprite }) => [id, file, scale, sprite])).toEqual([
			[100, 'a', 2, true],
			[101, 'b', 3, true],
			[102, 'c', 1, false]
		]);
	});
});

describe('the colour pill', () => {
	it('shows while a sprite in the view is wide and bright enough to see, in either colour', () => {
		// 1 at 10 pc from 10 pc, tens of pixels wide: far over the threshold.
		const bright = layer([{ towards: [0, 0, -1], pc: 10, size: 1, mag: 0 }]);
		expect(bright.context.nebulaColoursShown).toBe(true);
		const faint = layer([{ towards: [0, 0, -1], pc: 1000, size: 2, mag: 20 }]);
		expect(faint.context.nebulaColoursShown).toBe(false);
	});

	it('stays off for a sprite as small as a star, or behind dust', () => {
		const dot = layer([{ towards: [0, 0, -1], pc: 10, size: 0.001, mag: 0 }]);
		expect(dot.context.nebulaColoursShown).toBe(false);
		const dusty = layer([{ towards: [0, 0, -1], pc: 10, size: 1, mag: 0 }], {}, [], {
			...GLOW,
			dust: { columnTo: () => 30 }
		});
		expect(dusty.context.nebulaColoursShown).toBe(false);
	});

	it('stays off, and no shape loads, where the glow draws no nebulae', () => {
		const lite = layer(
			[{ towards: [0, 0, -1], pc: 10, size: 0.001, mag: 0 }],
			{ 100: 'a' },
			[],
			null
		);
		expect(lite.context.nebulaColoursShown).toBe(false);
		expect(lite.shapeLayer.update).not.toHaveBeenCalled();
	});
});

describe('the nebulae of the Magellanic Clouds', () => {
	it('place, size and range their rows in Mpc from the origin of their node', async () => {
		// The LMC is 50 kpc off; offsets start at a box corner 40 kpc out.
		const lmc = layer(
			[
				{ towards: [0, 0, -1], pc: 50_000, size: 100 },
				{ towards: [0.1, 0, -1], pc: 50_000, size: 5 }
			],
			{ 100: 'tarantula' },
			[],
			GLOW,
			{ pcPerUnit: 1e6, origin: sceneToTree(0, 0, -40_000 * PC_SCENE) }
		);
		expect(await lmc.pick(VIEW_PX / 2 + 0.1 * PX, VIEW_PX / 2, 10)).toBe(101);
		// Its ellipse (2 sigma) reaches 100 pc each way: 0.002 rad, 1.7 px at 50 kpc.
		expect(await lmc.pick(VIEW_PX / 2 - 0.0015 * PX, VIEW_PX / 2, 0.1)).toBe(100);
		expect(lmc.pick(VIEW_PX / 2 - 0.003 * PX, VIEW_PX / 2, 0.1)).toBeNull();
		const [shaped] = lmc.shaped.at(-1)!;
		expect(shaped.scale).toBeCloseTo(100, 3);
		expect(Math.hypot(...shaped.at)).toBeCloseTo(50_000, 0);
	});
});

describe('a nebula’s label', () => {
	it('sits under a lit ellipse once the ellipse is taller than the label, else on its centre', () => {
		// An ellipse 2 sigma: 40 px tall drops the label's centre to 20 + 2 + 7 px.
		expect(labelDrop([100, 0, 100], true)).toBe(29);
		// 12 px tall: under the 14 px label.
		expect(labelDrop([400, 0, 9], true)).toBe(0);
		expect(labelDrop(null, true)).toBe(0);
		// Nothing drawn: the centre marks it.
		expect(labelDrop([100, 0, 100], false)).toBe(0);
	});
});
