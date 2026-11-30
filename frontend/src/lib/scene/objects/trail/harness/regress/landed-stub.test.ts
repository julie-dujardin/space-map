/**
 * A landed craft's trail ends at touchdown, a gap at the head. While its
 * window holds, the line writes only the head, and moves with it the hidden
 * copy of the head that the gap lays next, so no segment is drawn out of the
 * craft.
 *
 * Invariant I9: a gated drawing is within 0.3 px of an ungated rewrite (the
 * harness reads a hidden vertex off its neighbour as drawn); and the trail
 * never draws a segment the probe did not fly.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, LANDING, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { getTrailWorkingArrays } from '#lib/scene/objects/trail/geometry.ts';
import type { ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import { cameraOffset, projector, sceneToKm } from '../oracle';
import type { Vec3 } from '../synthetic';
import type { TrailWorld } from '../world';
import { DIR, fixedBodies, init, nameOf, openFor } from '../data-kit';
import { kmScene } from '../scenarios';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'landed+6h')!;
const SEC = 1 / 86400;

/** I9 through the adapter: px between what the line draws and a rewrite,
 *  vertex by vertex (the head stands alone past its gap, which a distance to
 *  the other line's segments cannot measure). Infinity where they differ in
 *  shape: a stale hidden vertex reads as one more drawn. */
function i9Px(world: TrailWorld, id: string): number {
	const trail = readProbeTrail(world, id);
	const fresh = redrawUngated(world, id);
	if (!trail || !fresh) return 0;
	if (trail.verts.length !== fresh.verts.length || trail.breaks.join() !== fresh.breaks.join()) {
		return Infinity;
	}
	const body = world.bodyObjects.get(id)!.body;
	const proj = projector(world.camera, cameraOffset(world, body.data.parentId));
	let worst = 0;
	for (let k = 0; k < trail.verts.length; k++) {
		const a = proj(trail.verts[k].pos);
		const b = proj(fresh.verts[k].pos);
		if (a && b) worst = Math.max(worst, Math.hypot(a[0] - b[0], a[1] - b[1]));
	}
	return worst;
}

/** The segments the line draws with a hidden end and a length: each is
 *  `[index, km, px]`. A gap is drawn as zero-length segments into hidden
 *  vertices, so a rewrite has none. */
function stubs(
	world: TrailWorld,
	id: string
): { k: number; km: number; px: number; alpha: number }[] {
	const line = world.bodyObjects.get(id)!.trail!;
	const body = world.bodyObjects.get(id)!.body;
	const st = line.userData.probeLine as ProbeLineState;
	const { posArr } = getTrailWorkingArrays(line);
	// The full-trail alpha the material gives each vertex.
	const ramp = readProbeTrail(world, id)?.ramp ?? [];
	const proj = projector(world.camera, cameraOffset(world, body.data.parentId));
	const out: { k: number; km: number; px: number; alpha: number }[] = [];
	const at = (k: number): Vec3 => [posArr[k * 3], posArr[k * 3 + 1], posArr[k * 3 + 2]];
	for (let k = 0; k + 1 < st.count; k++) {
		// A segment with exactly one hidden end fades from its shown end.
		if ((st.hidden[k] === 1) === (st.hidden[k + 1] === 1)) continue;
		const a = at(k);
		const b = at(k + 1);
		const d = Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
		if (d === 0) continue;
		const oc = body.orbitCenter!;
		const basis = world.focus.focusTruePos;
		// Vertex relative to the frame body, as drawn (vertex + drift).
		const rel: Vec3 = [
			a[0] + st.drift.x - (oc[0] - basis[0]),
			a[1] + st.drift.y - (oc[1] - basis[1]),
			a[2] + st.drift.z - (oc[2] - basis[2])
		];
		out.push({
			k,
			km: sceneToKm(d),
			px: proj.angPx(d, rel),
			alpha: Math.max(ramp[k]?.alpha ?? 0, ramp[k + 1]?.alpha ?? 0)
		});
	}
	return out;
}

describe('landed craft, trail ending at touchdown', () => {
	it.each([
		['1 s per frame', SEC],
		['1 min per frame', 60 * SEC]
	])('draws no stub out of the craft while its window holds (%s)', async (_n, per) => {
		let jd = utc(LANDING) + 600 * SEC;
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const fresh = stubs(world, s.probeId);
		let worst = { k: -1, km: 0, px: 0, alpha: 0 };
		let frames = 0;
		let at = jd;
		let i9 = 0;
		for (let f = 0; f < 600; f++) {
			jd += per;
			await world.frame(jd);
			for (const x of stubs(world, s.probeId)) {
				frames++;
				if (x.px > worst.px) {
					worst = x;
					at = jd;
				}
			}
			i9 = Math.max(i9, i9Px(world, s.probeId));
		}
		const line = world.bodyObjects.get(s.probeId)!.trail!;
		const st = line.userData.probeLine as ProbeLineState;
		process.stdout.write(
			`[landed-stub ${_n}] ${st.count} vertices drawn; stub segments on a fresh frame: ${fresh.length}; ` +
				`frames with a stub: ${frames} of 600; worst ${worst.km.toFixed(1)} km = ${worst.px.toFixed(1)} px ` +
				`(vertex ${worst.k}, alpha ${worst.alpha.toFixed(2)} to 0) ${((at - utc(LANDING)) * 24).toFixed(2)} h after touchdown; ` +
				`I9 worst ${i9.toFixed(2)} px\n`
		);
		expect(st.count, 'vertices drawn').toBeGreaterThan(2);
		expect.soft(fresh, 'stub segments on a fresh frame').toEqual([]);
		expect.soft(worst.px, 'px of the longest stub drawn out of the craft').toBeLessThan(0.3);
		expect.soft(i9, 'I9 px from an ungated rewrite').toBeLessThan(0.3);
	});
});

const ROVER = 'probe-113246208';

/** The served data has one craft whose flying fit runs up to a landed
 *  record: a rover whose days on the surface ship as flying sub-chunks, with
 *  a landed record from a chunk start on. */
describe.skipIf(!DIR)('real data: a landed record that follows flying data', () => {
	beforeAll(() => {
		init(gm, new Set([ROVER]));
	}, 300_000);

	it.each([
		['1 s per frame', SEC],
		['1 min per frame', 60 * SEC]
	])('draws no stub out of the craft (%s)', { timeout: 300_000 }, async (_n, per) => {
		// TDB JD 2460732.5: a landed record starts, flying data up to it.
		let jd = 2460732.5 + 600 * SEC;
		const camera = {
			around: 'naif-499',
			eye: kmScene([0, -4000, 12000]),
			target: [0, 0, 0] as Vec3,
			fovDeg: 50,
			heightPx: 1080
		};
		const { world } = await openFor(fixedBodies(), ROVER, jd, 'naif-4', { camera });
		await world.settledFrame(jd);
		const line = world.bodyObjects.get(ROVER)!.trail!;
		const st = line.userData.probeLine as ProbeLineState;
		const body = world.bodyObjects.get(ROVER)!.body;
		let worst = { k: -1, km: 0, px: 0, alpha: 0 };
		let frames = 0;
		let at = jd;
		for (let f = 0; f < 600; f++) {
			jd += per;
			await world.frame(jd);
			let any = false;
			for (const x of stubs(world, ROVER)) {
				any = true;
				if (x.px > worst.px) {
					worst = x;
					at = jd;
				}
			}
			if (any) frames++;
		}
		process.stdout.write(
			`[landed-stub real ${_n}] ${nameOf(ROVER)}: landed ${body.landedFromEt !== undefined}, ${st.count} vertices; ` +
				`frames with a stub: ${frames} of 600; worst ${worst.km.toFixed(1)} km = ${worst.px.toFixed(1)} px ` +
				`(alpha ${worst.alpha.toFixed(2)} to 0) ${((at - 2460732.5) * 24).toFixed(2)} h after the landed record starts\n`
		);
		expect.soft(worst.px, 'px of the longest stub drawn out of the craft').toBeLessThan(0.3);
	});
});
