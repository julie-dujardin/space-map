import { describe, it, expect } from 'vitest';
import { ObjectType, type BodyData, type PositionedBody } from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { AU_SCALE } from '#lib/math/units.ts';
import { BodyIndex } from '#lib/scene/state/bodies.svelte.ts';
import type { SmallBodyFilter } from '#lib/fetch/groups/registry.ts';
import { LayerSet } from '#lib/scene/layers.ts';
import { ALL_PROBES, VisibilityController, type ProbePage } from './controller.svelte';
import { VISIBILITY } from './thresholds';

/**
 * The layer gate over the per-frame visibility decisions.
 *
 * A hidden layer must read as HIDE for every object of its kind and for the
 * point clouds that stand in for them, whatever the camera is doing, while
 * everything else is decided by distance and focus as before. The Sun answers
 * to no layer: the scene is lit by it, so it can never be switched off.
 */

const SUN = 'naif-10';
const EARTH = 'naif-399';
const MOON = 'naif-301';
const PROBE = 'probe-1';

function mkBody(
	data: Partial<BodyData> & Pick<BodyData, 'id'>,
	pos: [number, number, number] = [0, 0, 0]
): PositionedBody {
	return {
		data: {
			name: null,
			objectType: ObjectType.PLANET,
			parentId: 'naif-0',
			a: 0,
			e: 0,
			i: 0,
			om: 0,
			w: 0,
			ma: 0,
			n: 0,
			epoch: 2451545,
			radiusKm: 0,
			hasLocalized: false,
			validityStart: -Infinity,
			validityEnd: Infinity,
			orbitalSource: OrbitalSource.SPICE,
			...data
		},
		position: pos
	};
}

interface GroupFilters {
	satellites?: ReadonlySet<string>;
	smallBody?: SmallBodyFilter;
	types?: ReadonlySet<ObjectType>;
}

function buildScene(layers: LayerSet, filters: GroupFilters = {}, probePage: ProbePage = null) {
	const bodies = new BodyIndex();
	bodies.addBodies([
		mkBody({ id: SUN, name: 'Sun', objectType: ObjectType.STAR }),
		mkBody({ id: EARTH, name: 'Earth', parentId: 'naif-3', a: 1 }),
		mkBody({ id: MOON, name: 'Moon', objectType: ObjectType.MOON, parentId: 'naif-3', a: 0.00257 }),
		mkBody({
			id: PROBE,
			name: 'Voyager 1',
			objectType: ObjectType.SPACECRAFT,
			parentId: 'naif-0',
			a: 20
		})
	]);
	const vis = new VisibilityController(
		bodies,
		() => null,
		() => filters.satellites ?? null,
		() => filters.smallBody ?? null,
		() => layers,
		() => filters.types ?? null,
		() => probePage
	);
	vis.updateViewport(954);
	vis.setFocused(bodies.bodiesById.get(EARTH)!);
	vis.updateCamera(0.002 * AU_SCALE, 2451545);
	return { bodies, vis };
}

const vname = (v: VISIBILITY) => VISIBILITY[v];
const dist = 0.002 * AU_SCALE;

describe('objects under a hidden layer', () => {
	it('are drawn when every layer is on', () => {
		const { bodies, vis } = buildScene(new LayerSet());
		expect(vname(vis.getMoonVisibility(bodies.bodiesById.get(MOON)!))).not.toBe(
			vname(VISIBILITY.HIDE)
		);
		expect(vname(vis.getPlanetVisibility(bodies.bodiesById.get(EARTH)!, dist))).not.toBe(
			vname(VISIBILITY.HIDE)
		);
	});

	it('hide their own kind', () => {
		const { bodies, vis } = buildScene(new LayerSet({ moons: false }));
		expect(vname(vis.getMoonVisibility(bodies.bodiesById.get(MOON)!))).toBe(vname(VISIBILITY.HIDE));
		expect(vname(vis.getPlanetVisibility(bodies.bodiesById.get(EARTH)!, dist))).not.toBe(
			vname(VISIBILITY.HIDE)
		);
	});

	it('hide the planets without touching the Sun', () => {
		const { bodies, vis } = buildScene(new LayerSet({ planets: false }));
		expect(vname(vis.getPlanetVisibility(bodies.bodiesById.get(EARTH)!, dist))).toBe(
			vname(VISIBILITY.HIDE)
		);
		expect(vname(vis.getPlanetVisibility(bodies.bodiesById.get(SUN)!, dist))).not.toBe(
			vname(VISIBILITY.HIDE)
		);
	});

	it('hide a probe under the spacecraft layer, not under the satellite one', () => {
		const probe = () => buildScene(new LayerSet({ spacecraft: false }));
		expect(
			vname(probe().vis.getPlanetVisibility(probe().bodies.bodiesById.get(PROBE)!, dist))
		).toBe(vname(VISIBILITY.HIDE));
		const kept = buildScene(new LayerSet({ satellites: false }));
		expect(vname(kept.vis.getPlanetVisibility(kept.bodies.bodiesById.get(PROBE)!, dist))).not.toBe(
			vname(VISIBILITY.HIDE)
		);
	});
});

describe('point clouds under a hidden layer', () => {
	it('follow the zone their objects came from', () => {
		const { bodies, vis } = buildScene(new LayerSet({ comets: false }));
		// The belts only draw from a solar view, with no planetary system
		// decluttering them away.
		vis.setFocused(bodies.bodiesById.get(SUN)!);
		vis.updateCamera(0.5 * AU_SCALE, 2451545);
		expect(vis.isAsteroidGroupVisible('small_bodies/JFC')).toBe(false);
		expect(vis.isAsteroidGroupVisible('small_bodies/MBA')).toBe(true);
	});

	it('go with the moons', () => {
		const on = buildScene(new LayerSet());
		expect(on.vis.isMoonGroupVisible('naif-3')).toBe(true);
		const off = buildScene(new LayerSet({ moons: false }));
		expect(off.vis.isMoonGroupVisible('naif-3')).toBe(false);
	});

	it('go with the spacecraft', () => {
		const off = buildScene(new LayerSet({ spacecraft: false }));
		expect(off.vis.isSpacecraftGroupVisible('naif-0')).toBe(false);
	});
});

describe('a cleared sky', () => {
	const ZONE_CLASS = 'MBA';
	const ZONE = `small_bodies/${ZONE_CLASS}`;

	it('fades the asteroid and Earth satellite clouds, and no other', () => {
		const { vis } = buildScene(new LayerSet());
		vis.updateCamera(0.5 * AU_SCALE, 2451545);
		vis.stepZones(16);
		const asteroids = vis.asteroidGroupShare(ZONE);
		expect(asteroids).toBeGreaterThan(0);
		vis.clearSky = true;
		vis.stepZones(150);
		expect(vis.fading).toBe(true);
		expect(vis.asteroidGroupShare(ZONE)).toBeGreaterThan(0);
		expect(vis.asteroidGroupShare(ZONE)).toBeLessThan(asteroids);
		vis.stepZones(150);
		expect(vis.asteroidGroupShare(ZONE)).toBe(0);
		expect(vis.spacecraftGroupShare(EARTH)).toBe(0);
		expect(vis.spacecraftGroupShare(SUN)).toBe(0);
	});

	it('keeps the clouds the open group page is about', () => {
		const cleared = (filters: GroupFilters, au = 0.002) => {
			const { vis } = buildScene(new LayerSet(), filters);
			vis.updateCamera(au * AU_SCALE, 2451545);
			vis.clearSky = true;
			vis.stepZones(16);
			vis.stepZones(300);
			vis.stepZones(300);
			return vis;
		};
		const asteroids = { smallBody: { kind: 'class', className: ZONE_CLASS } } as const;
		expect(cleared(asteroids, 0.5).asteroidGroupShare(ZONE)).toBeGreaterThan(0);
		expect(cleared(asteroids).spacecraftGroupShare(EARTH)).toBe(0);
		const satellites = { satellites: new Set(['1']) };
		expect(cleared(satellites).spacecraftGroupShare(EARTH)).toBeGreaterThan(0);
		expect(cleared(satellites, 0.5).asteroidGroupShare(ZONE)).toBe(0);
		const debris = cleared({ types: new Set([ObjectType.DEBRIS]) });
		expect(debris.spacecraftGroupShare(EARTH)).toBeGreaterThan(0);
	});

	describe('over single bodies', () => {
		const EROS = 'eros';
		const COMET = 'halley';
		const CERES = 'ceres';
		const ISS = 'iss';
		const smallBodies = () => [
			mkBody({ id: EROS, objectType: ObjectType.ASTEROID_INNER, a: 1.5 }),
			mkBody({ id: COMET, objectType: ObjectType.COMET, a: 17.8, e: 0.97 }),
			mkBody({ id: CERES, objectType: ObjectType.DWARF_PLANET, a: 2.8 }),
			mkBody({ id: ISS, objectType: ObjectType.SPACECRAFT, parentId: EARTH, a: 4e-5 })
		];
		const scene = (filters: GroupFilters = {}, probePage: ProbePage = null) => {
			const { bodies, vis } = buildScene(new LayerSet(), filters, probePage);
			bodies.addBodies(smallBodies());
			vis.updateCamera(0.5 * AU_SCALE, 2451545);
			vis.clearSky = true;
			vis.stepZones(16);
			vis.stepZones(300);
			vis.stepZones(300);
			return { bodies, vis, get: (id: string) => bodies.bodiesById.get(id)! };
		};
		const hidden = (vis: VisibilityController, body: PositionedBody) =>
			vis.getPlanetVisibility(body, dist) === VISIBILITY.HIDE && vis.fullRenderingShare(body) === 0;

		it('hides probes, asteroids and comets and leaves the rest', () => {
			const { vis, get } = scene();
			for (const id of [PROBE, EROS, COMET]) expect(hidden(vis, get(id))).toBe(true);
			for (const id of [EARTH, CERES, ISS]) expect(hidden(vis, get(id))).toBe(false);
			vis.updateCamera(dist, 2451545);
			expect(vname(vis.getMoonVisibility(get(MOON)))).not.toBe(vname(VISIBILITY.HIDE));
			expect(vis.isMoonGroupVisible('naif-3')).toBe(true);
		});

		it('fades them as it fades the clouds', () => {
			const { bodies, vis } = buildScene(new LayerSet());
			bodies.addBodies(smallBodies());
			vis.updateCamera(0.5 * AU_SCALE, 2451545);
			vis.stepZones(16);
			const eros = bodies.bodiesById.get(EROS)!;
			expect(vis.fullRenderingShare(eros)).toBe(1);
			vis.clearSky = true;
			vis.stepZones(150);
			expect(vis.fullRenderingShare(eros)).toBeGreaterThan(0);
			expect(vis.fullRenderingShare(eros)).toBeLessThan(1);
			expect(vname(vis.getPlanetVisibility(eros, dist))).not.toBe(vname(VISIBILITY.HIDE));
		});

		it('hides a probe that flies by Earth', () => {
			const { vis, bodies } = scene();
			const flyby = mkBody({
				id: 'probe-2',
				objectType: ObjectType.SPACECRAFT,
				parentId: EARTH,
				orbitalSource: OrbitalSource.SPICE_PROBE
			});
			bodies.addBodies([flyby]);
			expect(hidden(vis, flyby)).toBe(true);
		});

		it('keeps the focus, its system and a pin', () => {
			const { vis, get } = scene();
			vis.setFocused(get(EROS));
			expect(hidden(vis, get(EROS))).toBe(false);
			vis.setPinned([COMET]);
			expect(hidden(vis, get(COMET))).toBe(false);
			expect(hidden(vis, get(PROBE))).toBe(true);
			vis.setTripEnds([PROBE]);
			expect(hidden(vis, get(PROBE))).toBe(false);
		});

		it('keeps the small bodies of an active filter, and clears the probes', () => {
			const { vis, get } = scene({ smallBody: { kind: 'category', category: 'asteroid' } });
			expect(vis.fullRenderingShare(get(EROS))).toBe(1);
			expect(hidden(vis, get(PROBE))).toBe(true);
		});

		it('keeps the probes of a mission page, and all of them on the probes page', () => {
			const mission = scene({}, new Set([PROBE]));
			expect(hidden(mission.vis, mission.get(PROBE))).toBe(false);
			expect(hidden(mission.vis, mission.get(EROS))).toBe(true);
			expect(mission.vis.spacecraftGroupShare(SUN)).toBeGreaterThan(0);
			const probes = scene({}, ALL_PROBES);
			expect(hidden(probes.vis, probes.get(PROBE))).toBe(false);
		});

		it('takes nothing from the layers', () => {
			const layers = new LayerSet();
			const { vis } = buildScene(layers);
			vis.clearSky = true;
			vis.stepZones(16);
			vis.stepZones(300);
			expect(layers.isVisible('spacecraft')).toBe(true);
		});
	});

	it('leaves the layers alone and comes back', () => {
		const layers = new LayerSet();
		const { vis } = buildScene(layers);
		vis.clearSky = true;
		vis.stepZones(16);
		vis.stepZones(300);
		expect(layers.isVisible('asteroids')).toBe(true);
		vis.clearSky = false;
		vis.stepZones(300);
		expect(vis.spacecraftGroupShare(EARTH)).toBeGreaterThan(0);
	});
});

describe('a pinned body', () => {
	const far = 500 * AU_SCALE;

	it('stays in sight from where it would have dropped out', () => {
		const { bodies, vis } = buildScene(new LayerSet());
		const earth = bodies.bodiesById.get(EARTH)!;
		expect(vname(vis.getPlanetVisibility(earth, far))).not.toBe(vname(VISIBILITY.FULL));
		vis.setPinned([EARTH]);
		expect(vname(vis.getPlanetVisibility(earth, far))).toBe(vname(VISIBILITY.FULL));
		vis.setPinned([]);
		expect(vname(vis.getPlanetVisibility(earth, far))).not.toBe(vname(VISIBILITY.FULL));
	});

	it('is not taken by a hidden layer', () => {
		const { bodies, vis } = buildScene(new LayerSet({ planets: false }));
		vis.setPinned([EARTH]);
		expect(vname(vis.getPlanetVisibility(bodies.bodiesById.get(EARTH)!, far))).toBe(
			vname(VISIBILITY.FULL)
		);
	});
});
