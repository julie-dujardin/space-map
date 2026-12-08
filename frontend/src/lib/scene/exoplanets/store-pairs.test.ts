import { afterEach, describe, expect, it, vi } from 'vitest';
import type { SystemNode } from '#lib/fetch/extrasolar/systems.ts';
import { systemRow } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import { SYSTEM_SLUG } from '#lib/fetch/extrasolar/lookup.ts';
import { Vector3 } from 'three';
import { orbitalElementsToPositionJD } from '#lib/math/orbit/position.ts';
import { sphericalToCartesian } from '#lib/math/spherical.ts';
import { AU_KM, AU_SCALE } from '#lib/math/units.ts';
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';
import { HOLE_DISK_VIEW_RADII, RS_KM_PER_SOLAR_MASS } from '#lib/scene/black-hole/hole.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import { PlanetCatalogue, type PlanetSystem } from '#lib/fetch/extrasolar/planets.ts';
import type { ExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
import type { ExtrasolarLookupResult } from '#lib/fetch/extrasolar/lookup.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import { ExoplanetStore } from './store';
import { pairElements } from './pair-orbits';
import { FRAME_OUTER_ORBITS, POLE_ELEVATION_DEG, orbitNormal } from './view';
import { elements, host, planet } from './__fixtures__/system';

/** The store frames a node of a star system by its drawn pair. */

const ROOT = 597894079;
const PAIR = 61023167;
const FIRST = 27468735;
const SECOND = 564339647;
const WIDE = 27424668;
const DEG = Math.PI / 180;
const DISK: DiskRecord = {
	state: 'bright',
	innerKm: null,
	outerKm: 0,
	inclination: 27,
	positionAngle: 90,
	nodeSource: null,
	absMag: 0,
	assumed: [],
	references: []
};
const PLACES = new Map<number, [number, number, number]>([
	[FIRST, [100, 0, 0]],
	[SECOND, [300, 0, 0]]
]);

const nodes = vi.hoisted(() => ({ rows: [] as unknown[], loads: 0 }));

vi.mock('#lib/fetch/extrasolar/systems.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/extrasolar/systems.ts')>()),
	loadSystemNodes: async () => {
		nodes.loads++;
		return nodes.rows;
	}
}));
vi.mock('#lib/scene/setup/extrasolar.ts', () => ({
	ensureExtrasolarBody: vi.fn(async () => ({ kind: 'missing' }))
}));

function body(id: number): PositionedBody {
	const row = id === ROOT || id === PAIR ? systemRow(FIRST) : undefined;
	const record = {
		id,
		metadata: { system: id === ROOT ? null : ROOT },
		rows: new Map(row ? [[SYSTEM_SLUG, row]] : [])
	};
	return {
		data: { id: `x-${id}`, objectType: ObjectType.EXTRASOLAR, parentId: '' },
		position: null,
		extrasolar: {
			id,
			record,
			scene: PLACES.get(id) ?? [900, 900, 900],
			tree: [0, 0, 0],
			colour: 1,
			teff: null
		}
	} as unknown as PositionedBody;
}

/** `a`: the pair's semi-major axis, AU; `i`: its inclination, degrees. */
function setup(barycentre: number, a = 5, i = 30) {
	const member = (id: number, kind: string) => ({ id, kind, gMag: null, vMag: null, mass: null });
	const period = 100;
	const kepler = { a, e: 0, i, om: 40, w: 0, ma: 0, n: 360 / period, epoch: 0 };
	const orbit = { first: 0, second: 1, ...kepler, period, barycentre };
	nodes.rows = [
		{
			id: ROOT,
			depth: 0,
			primary: FIRST,
			orbit: null,
			tree: [],
			members: [member(PAIR, 'system'), member(WIDE, 'star')]
		},
		{
			id: PAIR,
			depth: 1,
			primary: FIRST,
			distance: 10,
			orbit,
			members: [member(FIRST, 'star'), member(SECOND, 'star')]
		}
	] as unknown as SystemNode[];
	const bodies = new Map([ROOT, PAIR, FIRST, SECOND, WIDE].map((id) => [`x-${id}`, body(id)]));
	const ctx = {
		getBody: (id: string) => bodies.get(id),
		bodies: { addExtrasolar: () => {} }
	} as unknown as ContextManager;
	return { store: new ExoplanetStore(ctx), bodies };
}

describe('the view of a node', () => {
	it('frames a pair by four of its orbits, at the barycentre', async () => {
		const { store, bodies } = setup(0.25);
		await store.ensureStarSystem(ROOT);
		expect(store.view(`x-${PAIR}`)?.distance).toBeCloseTo(FRAME_OUTER_ORBITS * 5 * AU_SCALE, 6);
		expect(bodies.get(`x-${PAIR}`)?.extrasolar?.scene).toEqual([150, 0, 0]);
	});

	it('frames a root by the pair of its primary, and sits there', async () => {
		const { store, bodies } = setup(0.25);
		await store.ensureStarSystem(ROOT);
		expect(store.view(`x-${ROOT}`)?.distance).toBeCloseTo(FRAME_OUTER_ORBITS * 5 * AU_SCALE, 6);
		expect(bodies.get(`x-${ROOT}`)?.extrasolar?.scene).toEqual(
			bodies.get(`x-${PAIR}`)?.extrasolar?.scene
		);
	});

	it('leaves a star to its own view', async () => {
		const { store } = setup(0.25);
		await store.ensureStarSystem(ROOT);
		expect(store.view(`x-${FIRST}`)).toBeNull();
		expect(store.view(`x-${WIDE}`)).toBeNull();
	});
});

describe('the view of a black hole on a pair', () => {
	// Cyg X-1-like: 21.2 and 40.6 M☉, 5.6 days apart, a donor of 22.2 R☉.
	const [HOLE, DONOR] = [21.2, 40.6];
	const A = Math.cbrt((HOLE + DONOR) * (5.6 / 365.25) ** 2);
	const DONOR_RADIUS = ((22.2 * 695_700) / AU_KM) * AU_SCALE;
	// Eggleton's Roche lobe, the outer edge of a bright disk at 0.9 of it.
	const Q = (HOLE / DONOR) ** (1 / 3);
	const DISK_OUTER = (0.9 * 0.49 * Q * Q * A) / (0.6 * Q * Q + Math.log(1 + Q));

	/** The pair, its hole with a disk of `outer` AU, and the hole's view.
	 *  `drawn`: the pair's row has its orbit. */
	async function framed(outer: number, i = 30, drawn = true) {
		const { store, bodies } = setup(HOLE / (HOLE + DONOR), A, i);
		if (!drawn) (nodes.rows[1] as SystemNode).orbit = null;
		const anchor = bodies.get(`x-${SECOND}`)!.extrasolar!;
		anchor.holeRsKm = HOLE * RS_KM_PER_SOLAR_MASS;
		anchor.holeDisk = { ...DISK, outerKm: outer * AU_KM };
		const before = store.view(`x-${SECOND}`);
		const plan = await store.ensureStarSystem(ROOT);
		return { before, view: store.view(`x-${SECOND}`), pair: plan.pairs[0] };
	}

	it('keeps a donor the size of Cyg X-1’s clear of the camera that frames the disk', async () => {
		const { view, pair } = await framed(DISK_OUTER);
		expect(view!.distance / AU_SCALE / (HOLE_DISK_VIEW_RADII * DISK_OUTER)).toBeCloseTo(1, 9);
		// In the pair's plane the donor would sweep over that place.
		expect(Math.abs(view!.distance - A * AU_SCALE)).toBeLessThan(DONOR_RADIUS);
		// The members on the orbits that draw them, the camera on the hole.
		const [ofDonor, ofHole] = pairElements(pair.orbit);
		const from = sphericalToCartesian([0, 0, 0], view!.latitude!, view!.longitude!, view!.distance);
		for (let k = 0; k < 360; k++) {
			const jd = (k / 360) * pair.orbit.period;
			const donor = new Vector3(...orbitalElementsToPositionJD(ofDonor, jd)!);
			const hole = new Vector3(...orbitalElementsToPositionJD(ofHole, jd)!);
			expect(donor.distanceTo(hole) / AU_SCALE).toBeCloseTo(A, 6);
			const camera = hole.clone().add(new Vector3(...from));
			expect(donor.distanceTo(camera)).toBeGreaterThan(2 * DONOR_RADIUS);
		}
	});

	it('is framed by its disk from the way the camera comes in on a pair that does not draw', async () => {
		const { before, view, pair } = await framed(DISK_OUTER, 30, false);
		expect(pair).toBeUndefined();
		expect(Object.keys(view!)).toEqual(['distance']);
		expect(view!.distance / AU_SCALE / (HOLE_DISK_VIEW_RADII * DISK_OUTER)).toBeCloseTo(1, 9);
		// Until the plan is in, a drawn companion could be there.
		expect(before).toBeNull();
	});

	it('is framed from the way the camera comes in where its shadow frames it', async () => {
		// A disk 10 r_s across fits the view from 50 r_s.
		const { view } = await framed((10 * HOLE * RS_KM_PER_SOLAR_MASS) / AU_KM);
		expect(view).toBeNull();
	});

	it('of a pair near face-on is off the scene’s up, so the camera has a roll', async () => {
		for (const i of [0, 5, 10, 170, 175, 180]) {
			const { view, pair } = await framed(DISK_OUTER, i);
			const from = new Vector3(
				...sphericalToCartesian([0, 0, 0], view!.latitude!, view!.longitude!, 1)
			);
			const normal = new Vector3(...orbitNormal(pair.orbit.i, pair.orbit.om));
			expect(Math.abs(from.dot(normal))).toBeCloseTo(Math.sin(POLE_ELEVATION_DEG * DEG), 9);
			expect(Math.abs(from.y)).toBeLessThanOrEqual(Math.sin(POLE_ELEVATION_DEG * DEG) + 1e-9);
		}
	});
});

describe('the view of a point that a held host took over', () => {
	afterEach(() => vi.mocked(ensureExtrasolarBody).mockReset());

	const POINT = 23025959;
	const HOST = 593451303;
	const OTHER = 593451304;
	const AT: [number, number, number] = [100, 0, 0];
	const TOKEN = '0000000000000000';

	/** With `ownPlanet`, the point keeps a planet of its own, on a wider orbit. */
	function setupPoint(ownPlanet = false) {
		const member = (id: number) => ({ id, kind: 'held star', gMag: null, vMag: null, mass: null });
		nodes.rows = [
			{
				id: POINT,
				point: true,
				depth: 0,
				primary: POINT,
				orbit: null,
				tree: [],
				members: [member(HOST), member(OTHER)]
			},
			{ id: HOST, depth: 1, parent: POINT, orbit: null, members: [], star: { teff: 6300 } },
			{ id: OTHER, depth: 1, parent: POINT, orbit: null, members: [], star: { teff: null } }
		] as unknown as SystemNode[];
		const star = (id: number, at: [number, number, number] | null) => {
			const b = body(id);
			b.extrasolar!.scene = at;
			b.extrasolar!.tree = at;
			b.extrasolar!.record = {
				id,
				metadata: { system: id === POINT ? null : POINT },
				rows: new Map(id === POINT ? [[SYSTEM_SLUG, systemRow(POINT)]] : [])
			} as never;
			return b;
		};
		const bodies = new Map(
			[POINT, HOST, OTHER].map((id) => [`x-${id}`, star(id, id === POINT ? AT : null)])
		);
		const own = ownPlanet ? [POINT] : [];
		const files: Record<string, unknown> = {
			'planets/index.json.gz': {
				token: TOKEN,
				hosts: [...own, HOST].map((id) => ({
					id,
					system: POINT,
					planets: [1],
					position: null,
					outer_orbit: id === HOST ? 0.5 : 2
				})),
				aliases: {}
			},
			[`planets/${POINT}.json.gz`]: {
				token: TOKEN,
				system: POINT,
				hosts: [...own, HOST].map((id) => host(id, [1])),
				planets: [
					...own.map((id) => planet(id, 1, elements(2, { i: 70 }))),
					planet(HOST, 1, elements(0.5))
				]
			} satisfies PlanetSystem
		};
		const catalogue = new PlanetCatalogue({
			metadata: async () =>
				({
					planets: { token: TOKEN, index: 'planets/index.json.gz', system: 'planets/{key}.json.gz' }
				}) as ExtrasolarMetadata,
			json: async <T>(path: string) => files[path] as T,
			allowed: () => true
		});
		const ctx = {
			getBody: (id: string) => bodies.get(id),
			bodies: { addExtrasolar: () => {}, addExoplanets: () => {} }
		} as unknown as ContextManager;
		return { store: new ExoplanetStore(ctx, catalogue), bodies };
	}

	it('frames the planets of the host, at the point', async () => {
		const { store, bodies } = setupPoint();
		const found = { kind: 'live', record: bodies.get(`x-${POINT}`)!.extrasolar!.record };
		await store.ensureStarSystemOf(found as ExtrasolarLookupResult);
		const view = store.view(`x-${POINT}`);
		expect(view).not.toBeNull();
		expect(view).toEqual(store.view(`x-${HOST}`));
		expect(bodies.get(`x-${HOST}`)?.extrasolar?.scene).toEqual(AT);
	});

	it('frames the planets of the point where it has its own', async () => {
		const { store, bodies } = setupPoint(true);
		const found = { kind: 'live', record: bodies.get(`x-${POINT}`)!.extrasolar!.record };
		await store.ensureStarSystemOf(found as ExtrasolarLookupResult);
		expect(store.heldHostOf(POINT)).toBe(HOST);
		expect(store.view(`x-${POINT}`)).not.toEqual(store.view(`x-${HOST}`));
		expect(store.planeNormal(`x-${POINT}`)).toEqual(store.planeNormal(`x-${POINT}-b-1`));
	});

	it('loads the system once for a link to the point', async () => {
		const { store, bodies } = setupPoint();
		vi.mocked(ensureExtrasolarBody).mockImplementation(async (_ctx, id) => ({
			kind: 'live',
			record: bodies.get(id)!.extrasolar!.record
		}));
		nodes.loads = 0;
		const found = { kind: 'live', record: bodies.get(`x-${POINT}`)!.extrasolar!.record };
		await store.ensureStarSystemOf(found as ExtrasolarLookupResult);
		expect(nodes.loads).toBe(1);
		expect(store.held(HOST)).not.toBeNull();
	});
});
