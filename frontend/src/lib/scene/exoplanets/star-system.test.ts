import { describe, expect, it, vi } from 'vitest';
import type { HeldStarValues, PairOrbit, SystemNode } from '#lib/fetch/extrasolar/systems.ts';
import {
	SYSTEM_SLUG,
	type ExtrasolarRecord,
	type StarRadius
} from '#lib/fetch/extrasolar/lookup.ts';
import { tableOf } from '#lib/fetch/extrasolar/ids.ts';
import { systemRow, tableRow, valueColumns } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import {
	ANDROMEDA,
	ANDROMEDA_MEMBERS,
	TUCANAE,
	TUCANAE_MEMBERS,
	VIRGO,
	VIRGO_COLUMNS,
	VIRGO_MEMBERS,
	andromedaRecord,
	tucanaeRecord,
	virgoRecord
} from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import { SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { lensRsKm, neutronStar } from '#lib/scene/black-hole/compact.ts';
import { RS_KM_PER_SOLAR_MASS } from '#lib/scene/black-hole/hole.ts';
import { bpRpFromTeff } from '#lib/scene/starfield/colour.ts';
import { dwarfOfMass } from '#lib/scene/starfield/dwarf.ts';
import type { PromotionRegistry } from '#lib/scene/focus/promotion.ts';
import { BodyIndex, EXTRASOLAR_KEPT } from '#lib/scene/state/bodies.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { ObjectType, type PositionedBody, type StarAnchor } from '#lib/types/objects.ts';
import { drawnPairs } from './pair-orbits';
import {
	FocusedStarSystem,
	holdStarSystem,
	loadStarSystem,
	type StarSystemPlan
} from './star-system';
import { ExoplanetStore } from './store';
import { ExoplanetSystems, type SystemsFrame } from './systems';

vi.mock('#lib/scene/setup/extrasolar.ts', () => ({
	ensureExtrasolarBody: vi.fn(async () => ({ kind: 'missing' }))
}));

const rows = vi.hoisted(() => ({ nodes: [] as unknown[] }));
const records = vi.hoisted(() => new Map<number, unknown>());
const home = vi.hoisted(() => ({ galaxy: null as number | null, ulx: null as number | null }));
vi.mock('#lib/fetch/extrasolar/lookup.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/extrasolar/lookup.ts')>()),
	extrasolarLookup: {
		lookup: vi.fn(async (id: number) => {
			const record = records.get(Number(id));
			return record ? { kind: 'live', record } : { kind: 'missing', reason: 'id' };
		}),
		homeGalaxy: vi.fn(async () => home.galaxy),
		tableNumber: vi.fn(async () => home.ulx)
	}
}));
vi.mock('#lib/fetch/extrasolar/systems.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/extrasolar/systems.ts')>()),
	loadSystemNodes: vi.fn(async () => rows.nodes)
}));

const ROOT = 1;
const POINT = 1;
const HELD_A = 11;
const HELD_B = 12;

function body(id: number, scene: [number, number, number] | null, root = ROOT): PositionedBody {
	const record = {
		id,
		home: 'point-source',
		metadata: { system: id === root ? null : root, parent: null, radius: null },
		rows: new Map(id === root ? [[SYSTEM_SLUG, systemRow(id)]] : [])
	} as unknown as ExtrasolarRecord;
	return {
		data: { id: `x-${id}`, objectType: ObjectType.EXTRASOLAR, parentId: '', radiusKm: NaN },
		position: scene,
		extrasolar: {
			id,
			record,
			scene,
			tree: scene,
			absMag: 5,
			colour: 1,
			radiusKm: null,
			teff: null
		}
	} as unknown as PositionedBody;
}

function orbit(fields: Partial<PairOrbit> = {}): PairOrbit {
	const elements = { a: 2, e: 0, i: 0, om: 0, w: 0, ma: 0, n: 1, epoch: 0 };
	return {
		first: 0,
		second: 1,
		...elements,
		period: 360,
		barycentre: 0.25,
		assumed: [],
		...fields
	} as PairOrbit;
}

function held(id: number, values: Partial<HeldStarValues> = {}): SystemNode {
	const star = { mass: 1, teff: null, ...values };
	return { id, orbit: null, members: [], star } as unknown as SystemNode;
}

function pointPair(fields: Partial<PairOrbit> = {}): Map<number, SystemNode> {
	const members = [
		{ id: HELD_A, kind: 'held star', gMag: null, vMag: null, mass: null },
		{ id: HELD_B, kind: 'held star', gMag: null, vMag: null, mass: null }
	];
	const node = {
		id: POINT,
		point: true,
		depth: 0,
		primary: POINT,
		distance: 10,
		orbit: orbit(fields),
		members
	} as unknown as SystemNode;
	return new Map([
		[POINT, node],
		[HELD_A, held(HELD_A, { mass: 2, teff: 4450 })],
		[HELD_B, held(HELD_B, { mass: 1 })]
	]);
}

const HELD_C = 13;

/** A point of three held stars that draws its pair of A and B, as HD 286955
 *  draws Aa1 and Ab. C stays with the point. */
function pointOfThree(): Map<number, SystemNode> {
	const nodes = pointPair();
	const point = nodes.get(POINT)!;
	const third = { id: HELD_C, kind: 'held star', gMag: null, vMag: null, mass: null };
	const members = [point.members[0], third, point.members[1]] as SystemNode['members'];
	nodes.set(POINT, { ...point, orbit: orbit({ second: 2 }), members });
	nodes.set(HELD_C, held(HELD_C, { mass: 1 }));
	return nodes;
}

/** With masses 2, 1 and 1, C has 1 of 2^3.5 + 2 of the light. */
const THIRD_SHARE = 1 / (2 ** 3.5 + 2);

function planOf(nodes: Map<number, SystemNode>, points: number[]): StarSystemPlan {
	const pairs = drawnPairs(nodes);
	const members = pairs.flatMap((p) => [p.node.id, p.first, p.second]);
	const ids = [...new Set([...points, ...members])];
	return { root: ROOT, nodes, points, pairs, heldHosts: new Map(), keptLight: new Map(), ids };
}

/** A scene that holds `bodies`. A body stays at its `position`. */
function scene(bodies: PositionedBody[], plan: StarSystemPlan) {
	const byId = new Map(bodies.map((b) => [b.data.id, b]));
	const notify = vi.fn();
	const ctx = {
		getBody: (id: string) => byId.get(id),
		place: (b: PositionedBody) => b.position,
		exoplanets: {
			index: null,
			loadIndex: async () => {},
			ensureStarSystem: async () => plan,
			heldHostOf: (id: number) => plan.heldHosts.get(id),
			planetHostOf: ExoplanetStore.prototype.planetHostOf
		},
		bodies: { notifyBodiesAdded: notify, pinExtrasolar: () => {} },
		visibility: {}
	} as unknown as ContextManager;
	return { ctx, notify };
}

/** A held star whose Metadata row has `radius`, which its body has none of. */
function sized(star: PositionedBody, radius: StarRadius): void {
	Object.assign(star.extrasolar!.record.metadata, { radius });
}

const frame = (focused: PositionedBody | undefined, cameraX: number, dtMs = 50): SystemsFrame => ({
	jd: 0,
	camera: [cameraX, 0, 0],
	viewportPx: 1000,
	fovDeg: 60,
	dtMs,
	outside: 1,
	lensPixel: 1e-3,
	focused
});

const landed = () => new Promise((resolve) => setTimeout(resolve));

/** A system with its pair at `apart` scene units, seen from `cameraX`. */
async function focusedSystem(apart: number) {
	const point = body(POINT, [0, 0, 0]);
	const a = body(HELD_A, [0, 0, 0]);
	const b = body(HELD_B, [0, apart, 0]);
	a.extrasolar!.tree = null;
	b.extrasolar!.tree = null;
	const plan = planOf(pointPair(), [POINT]);
	const { ctx, notify } = scene([point, a, b], plan);
	await holdStarSystem(ctx, plan);
	const system = new FocusedStarSystem(ctx, () => {});
	system.update(frame(point, 1e6));
	await landed();
	return { point, a, b, ctx, notify, system };
}

describe('loadStarSystem', () => {
	it('holds the root, which carries the halo of the system with no point or pair', async () => {
		const star = { id: 5, kind: 'star', orbit: null };
		rows.nodes = [{ id: ROOT, tree: [], orbit: null, depth: 0, members: [star] }];
		const plan = await loadStarSystem(ROOT);
		expect(plan.pairs).toEqual([]);
		expect(plan.ids).toEqual([ROOT, 5]);
	});
});

describe('the system of a place', () => {
	it('is the members that a group lists, about a centre with no point', async () => {
		records.set(VIRGO, virgoRecord());
		const plan = await loadStarSystem(VIRGO);
		expect(plan.pairs).toEqual([]);
		expect(plan.ids).toEqual([VIRGO, ...VIRGO_MEMBERS]);
		expect(plan.points).toEqual(VIRGO_MEMBERS);
	});

	it('holds no more members than the body LRU keeps beside the place, so the place stays', async () => {
		const many = Array.from({ length: 2 * EXTRASOLAR_KEPT }, (_, k) => VIRGO + 1 + k);
		records.set(
			VIRGO,
			virgoRecord([
				...VIRGO_COLUMNS.filter((c) => !c.name.startsWith('members')),
				{ name: 'members', type: 'list', values: [many.length] },
				{ name: 'members.item', type: 'id', values: many }
			])
		);
		const plan = await loadStarSystem(VIRGO);
		const bodies = new BodyIndex();
		for (const id of plan.ids) bodies.addExtrasolar(body(id, [0, 0, 0]));
		expect(plan.points.length).toBeLessThan(many.length);
		expect(plan.ids.filter((id) => !bodies.getBody(`x-${id}`))).toEqual([]);
	});

	it('draws a galaxy with its satellites and clusters, in the order of its row', async () => {
		records.set(ANDROMEDA, andromedaRecord());
		const plan = await loadStarSystem(ANDROMEDA);
		expect(plan.points).toEqual([ANDROMEDA, ...ANDROMEDA_MEMBERS]);
	});

	it('draws no ULX candidate of a galaxy, which has no light', async () => {
		const [first, second, ulx] = ANDROMEDA_MEMBERS;
		records.set(ANDROMEDA, andromedaRecord());
		home.ulx = tableOf(ulx);
		try {
			const plan = await loadStarSystem(ANDROMEDA);
			expect([plan.points, plan.ids]).toEqual([
				[ANDROMEDA, first, second],
				[ANDROMEDA, first, second]
			]);
		} finally {
			home.ulx = null;
		}
	});

	it('draws no members with the galaxy of the Sun, which the view is inside', async () => {
		records.set(ANDROMEDA, andromedaRecord());
		home.galaxy = ANDROMEDA;
		try {
			const plan = await loadStarSystem(ANDROMEDA);
			expect([plan.points, plan.ids]).toEqual([[ANDROMEDA], [ANDROMEDA]]);
		} finally {
			home.galaxy = null;
		}
	});

	it('draws the point of a cluster with its member stars', async () => {
		records.set(TUCANAE, tucanaeRecord());
		const plan = await loadStarSystem(TUCANAE);
		expect(plan.points).toEqual([TUCANAE, ...TUCANAE_MEMBERS]);
	});

	it('gives a focused cluster the halo of a centre, and its stars the tiers of wide stars', async () => {
		records.set(TUCANAE, tucanaeRecord());
		const plan = await loadStarSystem(TUCANAE);
		const place = (id: number, at: [number, number, number], record: ExtrasolarRecord) => {
			const made = body(id, at);
			made.extrasolar!.record = record;
			return made;
		};
		const cluster = place(TUCANAE, [0, 0, 0], tucanaeRecord());
		const [first, second] = TUCANAE_MEMBERS.map((id, k) =>
			place(id, [100 * (k + 1), 0, 0], {
				...tucanaeRecord(),
				id,
				home: 'point-source',
				metadata: { ...tucanaeRecord().metadata, id, parent: TUCANAE }
			})
		);
		const { ctx } = scene([cluster, first, second], plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(cluster, 1e6));
		await landed();
		system.update(frame(cluster, 1e6));
		// The focus is the centre: its halo is the focused one.
		expect(system.centres.get(`x-${TUCANAE}`)).toBe(1);
		expect(system.shares.get(`x-${TUCANAE_MEMBERS[1]}`)).toBe(1);
		expect(second.extrasolar!.pairAxis).toBeGreaterThan(first.extrasolar!.pairAxis!);
		// A member star climbs to its cluster: the system stays, its centre apart.
		system.update(frame(first, 1e6));
		expect(system.centres.get(`x-${TUCANAE}`)).toBe(1);
	});
});

describe('holdStarSystem', () => {
	it('gives a held star on a drawn orbit its light, colour and the size of its record', async () => {
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		sized(a, { solar: 0.65, source: 'literature' });
		const b = body(HELD_B, [0, 0, 0]);
		const plan = planOf(pointPair(), [POINT]);
		await holdStarSystem(scene([point, a, b], plan).ctx, plan);
		expect(a.extrasolar!.radiusKm).toBe(0.65 * SOLAR_RADIUS_KM);
		expect(a.data.radiusKm).toBe(0.65 * SOLAR_RADIUS_KM);
		expect(a.extrasolar!.teff).toBe(4450);
		expect(a.extrasolar!.colour).not.toBe(1);
		expect(b.extrasolar!.radiusKm).toBeNull();
		expect(b.data.radiusKm).toBeNaN();
		expect(b.extrasolar!.colour).toBe(1);
		// Masses 2 and 1: the first star takes 2^3.5 of 2^3.5 + 1 of the light.
		const light = (mag: number) => 10 ** (-0.4 * mag);
		expect(light(a.extrasolar!.absMag!) + light(b.extrasolar!.absMag!)).toBeCloseTo(light(5), 9);
		expect(b.extrasolar!.absMag! - a.extrasolar!.absMag!).toBeCloseTo(8.75 * Math.log10(2), 9);
		expect(a.data.starColor).toMatch(/^rgb/);
	});

	it('splits the light of a point of three stars over all three, and keeps that of the third', async () => {
		const bodies = [POINT, HELD_A, HELD_B, HELD_C].map((id) => body(id, [0, 0, 0]));
		const plan = planOf(pointOfThree(), [POINT]);
		expect(plan.pairs.map((p) => [p.first, p.second])).toEqual([[HELD_A, HELD_B]]);
		const held = await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b, c] = bodies.map((star) => star.extrasolar!);
		const light = (mag: number) => 10 ** (-0.4 * mag);
		expect(light(a.absMag!) + light(b.absMag!)).toBeCloseTo((1 - THIRD_SHARE) * light(5), 9);
		expect(b.absMag! - a.absMag!).toBeCloseTo(8.75 * Math.log10(2), 9);
		expect(held.keptLight.get(POINT)).toBeCloseTo(THIRD_SHARE, 12);
		expect(c.absMag).toBe(5);
	});

	it('gives a dark companion its share of the light by its mass', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		const nodes = pointPair();
		nodes.set(HELD_B, held(HELD_B, { mass: 0.5, dark: true, classBasis: null }));
		const plan = planOf(nodes, [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b] = bodies.map((star) => star.extrasolar!);
		const light = (mag: number) => 10 ** (-0.4 * mag);
		expect(light(a.absMag!) + light(b.absMag!)).toBeCloseTo(light(5), 9);
		expect(b.absMag! - a.absMag!).toBeCloseTo(dwarfOfMass(0.5).absG - dwarfOfMass(2).absG, 9);
		expect(b.teff).toBe(dwarfOfMass(0.5).teff);
	});

	it('gives a dark companion too bright to be a faint star none of the light', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		const nodes = pointPair();
		nodes.set(HELD_B, held(HELD_B, { mass: 1.6, dark: true, classBasis: null }));
		const plan = planOf(nodes, [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b] = bodies.map((star) => star.extrasolar!);
		expect(a.absMag).toBeCloseTo(5, 12);
		expect(b.absMag).toBeNull();
	});

	it('gives a dark black hole none of the light', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		Object.assign(bodies[2].extrasolar!.record.metadata, { class: 'black hole' });
		const nodes = pointPair();
		nodes.set(HELD_B, held(HELD_B, { mass: 1, dark: true, classBasis: 'candidate' }));
		const plan = planOf(nodes, [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b] = bodies.map((star) => star.extrasolar!);
		expect(a.absMag).toBeCloseTo(5, 12);
		expect(b.absMag).toBeNull();
	});

	it.each(['white dwarf', 'neutron star', 'compact object'])(
		'gives a dark %s none of the light, however light its mass',
		async (cls) => {
			const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
			Object.assign(bodies[2].extrasolar!.record.metadata, { class: cls });
			const nodes = pointPair();
			nodes.set(HELD_B, held(HELD_B, { mass: 0.5, dark: true, classBasis: null }));
			const plan = planOf(nodes, [POINT]);
			await holdStarSystem(scene(bodies, plan).ctx, plan);
			const [, a, b] = bodies.map((star) => star.extrasolar!);
			expect(a.absMag).toBeCloseTo(5, 12);
			expect(b.absMag).toBeNull();
		}
	);

	/** Body B as the neutron star that its own record makes. */
	function neutron(bodies: PositionedBody[]): StarAnchor {
		const star = bodies[2].extrasolar!;
		Object.assign(star.record.metadata, { class: 'pulsar' });
		star.neutronStar = neutronStar(star.record);
		star.lensRsKm = lensRsKm(star.record, star.neutronStar);
		return star;
	}

	it('gives a neutron star none of the light and no sphere, dark or not', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		neutron(bodies);
		sized(bodies[2], { solar: 1 } as StarRadius);
		const plan = planOf(pointPair(), [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b] = bodies.map((star) => star.extrasolar!);
		expect(a.absMag).toBeCloseTo(5, 12);
		expect(b.absMag).toBeNull();
		expect(b.radiusKm).toBeNull();
	});

	it("gives a held neutron star the values of its point's Pulsar timing row", async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		const star = neutron(bodies);
		expect(star.neutronStar?.massRow).toBeNull();
		const nodes = pointPair();
		const timing = tableRow(
			'pulsar-timing',
			7,
			valueColumns({ mass: 2, surface_temperature: 3e5 })
		);
		nodes.set(POINT, { ...nodes.get(POINT)!, timing });
		nodes.set(HELD_B, { ...held(HELD_B, { dark: true }), parent: POINT });
		const plan = planOf(nodes, [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		expect(star.neutronStar).toMatchObject({ mass: 2, kelvin: 3e5, massRow: 'timing' });
		expect(star.lensRsKm).toBeCloseTo(2 * RS_KM_PER_SOLAR_MASS, 9);
	});

	it('gives a member classed a black hole no light and no sphere, whatever its row', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		const hole = bodies[2].extrasolar!;
		hole.lensRsKm = 26.6;
		sized(bodies[2], { solar: 1 } as StarRadius);
		const nodes = pointPair();
		nodes.set(HELD_B, held(HELD_B, { mass: 9 }));
		const plan = planOf(nodes, [POINT]);
		await holdStarSystem(scene(bodies, plan).ctx, plan);
		const [, a, b] = bodies.map((star) => star.extrasolar!);
		expect(a.absMag).toBeCloseTo(5, 12);
		expect(b.absMag).toBeNull();
		expect(b.radiusKm).toBeNull();
		expect(bodies[2].data.radiusKm).toBeNaN();
	});

	it('keeps no light in a point of two', async () => {
		const bodies = [POINT, HELD_A, HELD_B].map((id) => body(id, [0, 0, 0]));
		const plan = planOf(pointPair(), [POINT]);
		const held = await holdStarSystem(scene(bodies, plan).ctx, plan);
		expect(held.keptLight.size).toBe(0);
	});

	it('puts a resolved pair at the weighted places of its members', async () => {
		const root = body(ROOT, [9, 9, 9]);
		const a = body(21, [10, 0, 0]);
		const b = body(22, [0, 10, 0]);
		const node = {
			id: ROOT,
			point: false,
			depth: 0,
			primary: 21,
			distance: 10,
			orbit: orbit({ barycentre: 0.25 }),
			members: [
				{ id: 21, kind: 'star', gMag: null, vMag: null, mass: null },
				{ id: 22, kind: 'star', gMag: null, vMag: null, mass: null }
			]
		} as unknown as SystemNode;
		const plan = planOf(new Map([[ROOT, node]]), [21, 22]);
		await holdStarSystem(scene([root, a, b], plan).ctx, plan);
		expect(root.extrasolar!.scene).toEqual([7.5, 2.5, 0]);
		expect(a.extrasolar!.absMag).toBe(5);
	});

	it('drops a pair with a member that has no body', async () => {
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const plan = planOf(pointPair(), [POINT]);
		const held = await holdStarSystem(scene([point, a], plan).ctx, plan);
		expect(held.pairs).toEqual([]);
	});
});

describe('a held host on no drawn orbit', () => {
	/** A point of two held stars with no orbit, as WASP-12 holds A and B–C,
	 *  and A hosts planets. */
	async function wasp12() {
		const nodes = pointPair();
		nodes.get(POINT)!.orbit = null;
		const point = body(POINT, [3, 4, 5]);
		point.extrasolar!.point = POINT;
		const a = heldBody(HELD_A);
		sized(a, { solar: 1.69, source: 'nasa-exoplanet-archive' });
		const b = heldBody(HELD_B);
		const plan = planOf(nodes, [POINT]);
		const { ctx } = scene([point, a, b], plan);
		const held = await holdStarSystem(ctx, plan, HOSTS_A);
		useHeld(ctx, held);
		// As the placer puts it at its new place.
		Object.assign(a, { position: a.extrasolar!.scene });
		return { point, a, b, ctx, plan, held };
	}

	/** The body of a held star as its record makes it: no row, no light, no size. */
	function heldBody(id: number): PositionedBody {
		const star = body(id, null);
		Object.assign(star.extrasolar!, { tree: null, absMag: null, colour: null, point: POINT });
		return star;
	}

	/** An index in which A hosts planets. */
	const HOSTS_A = { host: (id: number) => (id === HELD_A ? {} : undefined) } as never;

	/** The store holds `plan` for the system. */
	function useHeld(ctx: ContextManager, plan: StarSystemPlan): void {
		Object.assign(ctx.exoplanets, {
			ensureStarSystem: async () => plan,
			heldHostOf: (id: number) => plan.heldHosts.get(id),
			planetHostOf: ExoplanetStore.prototype.planetHostOf
		});
	}

	it('takes over the point: its place, row and light, with its own colour and size', async () => {
		const { point, a, b, held } = await wasp12();
		expect([...held.heldHosts]).toEqual([[POINT, HELD_A]]);
		expect(held.ids).toContain(HELD_A);
		const host = a.extrasolar!;
		expect(host.scene).toEqual(point.extrasolar!.scene);
		expect(host.tree).toEqual(point.extrasolar!.tree);
		expect(host.absMag).toBe(5);
		expect(host.teff).toBe(4450);
		expect(host.colour).toBe(bpRpFromTeff(4450));
		expect(host.radiusKm).toBe(1.69 * SOLAR_RADIUS_KM);
		expect(a.data.radiusKm).toBe(1.69 * SOLAR_RADIUS_KM);
		// The point's anchor stays as its record has it.
		expect([host.point, point.extrasolar!.point]).toEqual([POINT, POINT]);
		expect(b.extrasolar!.tree).toBeNull();
		expect(b.extrasolar!.radiusKm).toBeNull();
	});

	it('keeps no host whose point has no row, or that has no body', async () => {
		const nodes = pointPair();
		nodes.get(POINT)!.orbit = null;
		const plan = planOf(nodes, [POINT]);
		const rowless = body(POINT, [3, 4, 5]);
		rowless.extrasolar!.tree = null;
		const a = heldBody(HELD_A);
		const noRow = await holdStarSystem(scene([rowless, a], plan).ctx, plan, HOSTS_A);
		expect(noRow.heldHosts.size).toBe(0);
		expect(a.extrasolar!.tree).toBeNull();
		const noBody = await holdStarSystem(scene([body(POINT, [3, 4, 5])], plan).ctx, plan, HOSTS_A);
		expect(noBody.heldHosts.size).toBe(0);
		expect(noBody.ids).not.toContain(HELD_A);
	});

	it('draws the point while the host is back from the LRU without its row', async () => {
		const { point, b, ctx } = await wasp12();
		const back = heldBody(HELD_A);
		const known = new Map([point, back, b].map((star) => [star.data.id, star] as const));
		Object.assign(ctx, { getBody: (id: string) => known.get(id) });
		const promotion = { syncSystemBodies: () => {} } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		expect(systems.exactStars(point).map((star) => star.id)).toEqual([POINT]);
		expect(systems.exactStars(back).map((star) => star.id)).toEqual([POINT]);
	});

	it('draws the point alone after a hold with no index', async () => {
		const { a, ctx, plan } = await wasp12();
		const again = await holdStarSystem(ctx, plan);
		expect(again.heldHosts.size).toBe(0);
		useHeld(ctx, again);
		const promotion = { syncSystemBodies: () => {} } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		systems.update(frame(a, 1e6));
		await landed();
		systems.update(frame(a, 1e6));
		const exact = systems.exactStars(a);
		expect(exact.map((star) => star.id)).toEqual([POINT]);
		expect(systems.companions(exact)).toEqual([]);
	});

	it('draws in the stead of the point, whichever of the two is focused', async () => {
		const { point, a, ctx } = await wasp12();
		const promotion = { syncSystemBodies: vi.fn() } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		for (const focused of [a, point]) {
			systems.update(frame(focused, 1e6));
			await landed();
			systems.update(frame(focused, 1e6));
			const exact = systems.exactStars(focused);
			expect(exact.map((star) => star.id)).toEqual([HELD_A]);
			expect(systems.companions(exact)).toEqual([]);
		}
	});

	it('shows the planets of the host with the focus on the point', async () => {
		const { point, a, ctx } = await wasp12();
		const use = vi.fn();
		const host = { id: HELD_A, system: ROOT, planets: [1], position: null };
		Object.assign(ctx.exoplanets, {
			index: {
				file: { hosts: [] },
				host: (id: number) => (id === HELD_A ? host : undefined),
				hostsOf: (key: number) => (key === ROOT ? [HELD_A] : [])
			},
			ensureHost: async () => null,
			held: () => null,
			use
		});
		const promotion = { syncSystemBodies: () => {} } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		for (const focused of [a, point]) {
			systems.update(frame(focused, 1e6));
			await landed();
			systems.update(frame(focused, 1e6));
			expect([...use.mock.lastCall![0]]).toEqual([ROOT]);
		}
	});

	it('carries the halo and name of the point', async () => {
		const { point, a, ctx } = await wasp12();
		const system = new FocusedStarSystem(ctx, () => {});
		for (const focused of [a, point]) {
			system.update(frame(focused, 1e6));
			await landed();
			system.update(frame(focused, 1e6));
			expect(system.centres.get('x-1')).toBe(0);
			expect(system.centres.get('x-11')).toBe(1);
			expect(system.haloOf(POINT)).toBe(HELD_A);
			expect(system.shares.size).toBe(0);
		}
	});

	it('leaves the point to draw with no index', async () => {
		const nodes = pointPair();
		nodes.get(POINT)!.orbit = null;
		const point = body(POINT, [3, 4, 5]);
		const a = heldBody(HELD_A);
		const plan = planOf(nodes, [POINT]);
		const held = await holdStarSystem(scene([point, a], plan).ctx, plan);
		expect(held.heldHosts.size).toBe(0);
		expect(a.extrasolar!.tree).toBeNull();
	});
});

describe('a pair inside a point', () => {
	const INNER = 20;
	const INNER_A = 21;
	const INNER_B = 22;

	/** One point that holds a star and a resolved pair. */
	async function triple() {
		const nodes = pointPair();
		const outer = nodes.get(POINT)!;
		const light = { gMag: null, vMag: null, mass: 2 };
		outer.members = [
			{ ...outer.members[0], ...light },
			{ ...outer.members[1], id: INNER, kind: 'system', ...light }
		];
		nodes.set(INNER, {
			id: INNER,
			point: false,
			depth: 1,
			primary: POINT,
			distance: 10,
			orbit: orbit(),
			star: null,
			members: [
				{ id: INNER_A, kind: 'held star', gMag: null, vMag: null, mass: null },
				{ id: INNER_B, kind: 'held star', gMag: null, vMag: null, mass: null }
			]
		} as unknown as SystemNode);
		nodes.set(INNER_A, held(INNER_A));
		nodes.set(INNER_B, held(INNER_B));
		const point = body(POINT, [0, 0, 0]);
		const star = body(HELD_A, [0, 10, 0]);
		const inner = body(INNER, [0, -10, 0]);
		const innerA = body(INNER_A, [0, -10, 0.1]);
		const innerB = body(INNER_B, [0, -10, -0.1]);
		for (const b of [star, inner, innerA, innerB]) b.extrasolar!.tree = null;
		const plan = planOf(nodes, [POINT]);
		const { ctx } = scene([point, star, inner, innerA, innerB], plan);
		await holdStarSystem(ctx, plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(point, 1e6));
		await landed();
		return { point, star, innerA, innerB, system };
	}

	it('splits the light of the point among all its stars', async () => {
		const { star, innerA, innerB } = await triple();
		const flux = (b: PositionedBody) => 10 ** (-0.4 * b.extrasolar!.absMag!);
		expect(flux(star) + flux(innerA) + flux(innerB)).toBeCloseTo(10 ** (-0.4 * 5), 9);
		expect(flux(innerA)).toBeCloseTo(flux(innerB), 9);
		expect(flux(star)).toBeCloseTo(2 * flux(innerA), 9);
	});

	it('hands the light over as the outer pair parts, and adds up in the fade', async () => {
		const { point, star, innerA, innerB, system } = await triple();
		const light = (b: PositionedBody) => b.extrasolar!.light;
		for (let i = 0; i < 20; i++) system.update(frame(point, 1e6));
		expect([light(point), light(star), light(innerA), light(innerB)]).toEqual([1, 0, 0, 0]);
		for (let i = 0; i < 20; i++) system.update(frame(point, 200));
		expect([light(point), light(star), light(innerA), light(innerB)]).toEqual([0, 1, 1, 1]);
		system.update(frame(undefined, 200, 100));
		expect(light(innerA)).toBeGreaterThan(0);
		expect(light(innerA)).toBeLessThan(1);
		expect(light(innerB)).toBe(light(star));
		expect(light(innerA)).toBe(light(star));
		expect(light(point)! + light(star)!).toBeCloseTo(1, 12);
	});

	it('leaves no light behind when the system goes', async () => {
		const { point, innerA, system } = await triple();
		for (let i = 0; i < 20; i++) system.update(frame(point, 200));
		for (let i = 0; i < 10; i++) system.update(frame(undefined, 200, 100));
		expect(innerA.extrasolar!.light).toBeUndefined();
		expect(innerA.extrasolar!.drawnAt).toBeUndefined();
		expect(point.extrasolar!.light).toBeUndefined();
	});
});

describe('a star on the barycentre of its pair', () => {
	/** A system whose primary stays on the centre, as Procyon A does. */
	async function centred() {
		const nodes = pointPair();
		nodes.get(POINT)!.orbit = orbit({ barycentre: 0 });
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const b = body(HELD_B, [0, 10, 0]);
		a.extrasolar!.tree = null;
		b.extrasolar!.tree = null;
		const plan = planOf(nodes, [POINT]);
		const { ctx } = scene([point, a, b], plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(point, 1e6));
		await landed();
		return { point, a, b, ctx, plan, system };
	}

	it('stands in for the halo of the node, and of a node at its place', async () => {
		const { b, system } = await centred();
		expect(system.haloOf(POINT)).toBe(HELD_A);
		expect(system.haloOf(HELD_B)).toBe(HELD_B);
		b.extrasolar!.scene = [0, 0, 0];
		expect(system.haloOf(HELD_B)).toBe(HELD_A);
	});

	it('carries the halo of the system, whichever body is focused', async () => {
		const { point, a, b, system } = await centred();
		for (const focused of [point, a, b]) {
			system.update(frame(focused, 1e6));
			expect(system.centres.get('x-11')).toBe(1);
			expect(system.centres.get('x-1')).toBe(0);
		}
	});

	it('leaves a pair with a real barycentre to its centre', async () => {
		const { a, b, point, system } = await focusedSystem(10);
		system.update(frame(b, 1e6));
		expect([...system.centres]).toEqual([['x-1', 1]]);
		system.update(frame(point, 1e6));
		expect([...system.centres]).toEqual([['x-1', 1]]);
		system.update(frame(a, 1e6));
		expect(system.centres.get('x-11')).toBeUndefined();
	});

	it('keeps a star as the halo of the system while the orbit fades out', async () => {
		const { point, system } = await centred();
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		system.update(frame(undefined, 100, 100));
		expect(system.centres.get('x-11')).toBe(1);
		for (let i = 0; i < 10; i++) system.update(frame(undefined, 100, 100));
		expect(system.centres.size).toBe(0);
	});

	it('gives the halo of a focused inner pair to its star, and keeps the centre', async () => {
		const INNER = 20;
		const INNER_A = 21;
		const INNER_B = 22;
		const nodes = pointPair();
		const held2 = (id: number) => ({ id, kind: 'star', gMag: null, vMag: null, mass: null });
		nodes.get(POINT)!.members[1] = { ...nodes.get(POINT)!.members[1], id: INNER, kind: 'system' };
		nodes.set(INNER, {
			id: INNER,
			point: false,
			depth: 1,
			primary: INNER_A,
			distance: 10,
			orbit: orbit({ barycentre: 0 }),
			star: null,
			members: [held2(INNER_A), held2(INNER_B)]
		} as unknown as SystemNode);
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const inner = body(INNER, [0, 50, 0]);
		const innerA = body(INNER_A, [0, 50, 0]);
		const innerB = body(INNER_B, [0, 60, 0]);
		const plan = planOf(nodes, [POINT, INNER_A, INNER_B]);
		const { ctx } = scene([point, a, inner, innerA, innerB], plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(inner, 1e6));
		await landed();
		system.update(frame(inner, 1e6));
		expect(system.centres.get('x-1')).toBe(1);
		expect(system.centres.get(`x-${INNER}`)).toBe(0);
		expect(system.centres.get(`x-${INNER_A}`)).toBe(1);
		system.update(frame(point, 1e6));
		expect(system.centres.has(`x-${INNER}`)).toBe(false);
	});

	it('builds the star, and not the node, for the scene', async () => {
		const { point, ctx } = await centred();
		const promotion = { syncSystemBodies: vi.fn() } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		systems.update(frame(point, 1e6));
		await landed();
		systems.update(frame(point, 1e6));
		const built = vi.mocked(promotion.syncSystemBodies).mock.lastCall?.[0];
		expect(built?.map((b) => b.data.id)).toEqual(['x-11']);
		expect(ctx.visibility.systemCentres.get('x-11')).toBe(1);
		expect(ctx.visibility.systemCentres.get('x-1')).toBe(0);
	});
});

describe('the planets of a focused star', () => {
	const OTHER_ROOT = 900;
	const OTHER = 901;

	/** System `ROOT` has planets on its point. `OTHER` is in a system with none. */
	async function twoSystems() {
		const { point, a, b, ctx } = await focusedSystem(10);
		const root = body(OTHER_ROOT, [500, 0, 0], OTHER_ROOT);
		const other = body(OTHER, [500, 0, 0], OTHER_ROOT);
		const known = new Map([point, a, b, root, other].map((star) => [star.data.id, star] as const));
		const planOfRoot = planOf(pointPair(), [POINT]);
		const empty = { ...planOf(new Map(), [OTHER]), root: OTHER_ROOT };
		const use = vi.fn();
		const hostOfPoint = { id: POINT, system: ROOT, planets: [1], position: null };
		Object.assign(ctx, { getBody: (id: string) => known.get(id) });
		Object.assign(ctx.exoplanets, {
			index: {
				file: { hosts: [] },
				host: (id: number) => (id === POINT ? hostOfPoint : undefined),
				hostsOf: (key: number) => (key === ROOT ? [POINT] : [])
			},
			ensureHost: async () => null,
			ensureStarSystem: async (id: number) => (id === ROOT ? planOfRoot : empty),
			held: () => null,
			use
		});
		const promotion = { syncSystemBodies: () => {} } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		return { point, a, other, systems, use };
	}

	it('takes the file of the root for a star on a drawn orbit with no planets', async () => {
		const { a, systems, use } = await twoSystems();
		systems.update(frame(a, 100));
		await landed();
		systems.update(frame(a, 100));
		expect([...use.mock.lastCall![0]]).toEqual([ROOT]);
	});

	it('takes no file from a system that fades out', async () => {
		const { a, other, systems, use } = await twoSystems();
		systems.update(frame(a, 100));
		await landed();
		for (let i = 0; i < 10; i++) systems.update(frame(a, 100));
		systems.update(frame(other, 100, 16));
		expect(systems.fading).toBe(true);
		expect([...use.mock.lastCall![0]]).toEqual([]);
	});
});

describe('a star on no drawn orbit', () => {
	it('shows by its distance from the centre, the primary carrying the system', async () => {
		const root = {
			id: ROOT,
			point: false,
			depth: 0,
			primary: 21,
			distance: 10,
			orbit: null,
			members: [
				{ id: 21, kind: 'star', gMag: null, vMag: null, mass: null },
				{ id: 22, kind: 'star', gMag: null, vMag: null, mass: null }
			]
		} as unknown as SystemNode;
		const a = body(21, [100, 0, 0]);
		const b = body(22, [100, 300, 0]);
		const plan = planOf(new Map([[ROOT, root]]), [21, 22]);
		const { ctx } = scene([body(ROOT, [100, 0, 0]), a, b], plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(a, 1e6));
		await landed();
		system.update(frame(a, 1e6));
		expect(b.extrasolar!.pairAxis).toBeCloseTo(30, 9);
		expect(system.shares.get('x-22')).toBe(1);
		expect(system.shares.has('x-21')).toBe(false);
		expect(system.centres.get(`x-${ROOT}`)).toBe(0);
		expect(system.centres.get('x-21')).toBe(1);

		system.update(frame(body(9, [0, 0, 0], 0), 1e6));
		expect(b.extrasolar!.pairAxis).toBeUndefined();
		expect(system.shares.size).toBe(0);
	});

	/** A centre star 21 and, 300 away, the point 30 of a tight pair of 31 and
	 *  32, as Acrab and β2 Sco. */
	function subSystemScene(barycentre: number) {
		const star = (id: number) => ({ id, kind: 'star', gMag: null, vMag: null, mass: null });
		const root = {
			id: ROOT,
			point: false,
			depth: 0,
			primary: 21,
			distance: 10,
			orbit: null,
			members: [star(21), { ...star(30), kind: 'system' }]
		} as unknown as SystemNode;
		const sub = {
			id: 30,
			point: true,
			depth: 1,
			primary: 31,
			distance: 10,
			orbit: orbit({ barycentre }),
			members: [star(31), star(32)]
		} as unknown as SystemNode;
		const nodes = new Map([
			[ROOT, root],
			[30, sub]
		]);
		const a = body(21, [0, 0, 0]);
		const point = body(30, [0, 300, 0]);
		const plan = planOf(nodes, [21, 30]);
		const bodies = [body(ROOT, [0, 0, 0]), a, point, body(31, [0, 300, 0]), body(32, [0, 301, 0])];
		return { a, point, ctx: scene(bodies, plan).ctx };
	}

	async function subSystem(barycentre: number) {
		const { a, point, ctx } = subSystemScene(barycentre);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(a, 1e12));
		await landed();
		system.update(frame(a, 1e12));
		return { point, system };
	}

	it('leaves the other stars their halos and clicks while no orbit draws', async () => {
		const { a, point, ctx } = subSystemScene(0.25);
		const promotion = { syncSystemBodies: () => {} } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		systems.update(frame(a, 1e12));
		await landed();
		systems.update(frame(a, 1e12));
		expect(ctx.visibility.systemShares.get('x-30')).toBe(1);
		expect(ctx.visibility.insideShare).toBe(0);
		for (let i = 0; i < 10; i++) systems.update(frame(point, 100));
		expect(ctx.visibility.insideShare).toBe(1);
	});

	it('is the point of a pair too tight to show, by its distance from the centre', async () => {
		const { point, system } = await subSystem(0.25);
		expect(point.extrasolar!.pairAxis).toBeCloseTo(30, 9);
		expect([...system.shares]).toEqual([['x-30', 1]]);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		expect([...system.shares.keys()].sort()).toEqual(['x-30', 'x-31', 'x-32']);
	});

	it('hands the halo of its point to the star on its barycentre', async () => {
		const { point, system } = await subSystem(0);
		system.update(frame(point, 100));
		const half = system.shares.get('x-31')!;
		expect(half).toBeGreaterThan(0);
		expect(system.shares.get('x-30')).toBeCloseTo(1 - half, 12);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		expect(system.shares.has('x-30')).toBe(false);
		expect(system.shares.get('x-31')).toBe(1);
	});

	it('is never the host of a point on a drawn orbit', async () => {
		const members = [21, 22].map((id) => ({
			id,
			kind: 'star',
			gMag: null,
			vMag: null,
			mass: null
		}));
		const root = {
			id: ROOT,
			point: false,
			depth: 0,
			primary: 21,
			distance: 10,
			orbit: orbit(),
			members
		};
		// A plan that holdStarSystem never makes: a host for a point on an orbit.
		const nodes = new Map([[ROOT, root as unknown as SystemNode]]);
		const plan = { ...planOf(nodes, [21, 22]), heldHosts: new Map([[22, 23]]) };
		const a = body(21, [100, 0, 0]);
		const { ctx } = scene(
			[body(ROOT, [100, 0, 0]), a, body(22, [100, 3, 0]), body(23, [100, 3, 0])],
			plan
		);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(a, 1e6));
		await landed();
		system.update(frame(a, 1e6));
		expect(system.shares.has('x-23')).toBe(false);
	});
});

describe('FocusedStarSystem', () => {
	it('puts the two members on their orbits about the pair', async () => {
		const { a, b, system } = await focusedSystem(1);
		system.update(frame(a, 1e6));
		expect(a.data.parentId).toBe('x-1');
		expect(a.data.a).toBeCloseTo(0.5, 12);
		expect(a.data.w).toBe(180);
		expect(b.data.a).toBeCloseTo(1.5, 12);
		expect(a.orbitElements).toBe(a.data);
		expect(a.orbitCenterId).toBe('x-1');
		expect(a.extrasolar!.drawnAt).toEqual(a.position);
		expect(a.extrasolar!.pairAxis).toBe(2);
		expect(b.extrasolar!.pairAxis).toBe(2);
	});

	it('leaves a primary with no mass ratio on the centre, with no line', async () => {
		const nodes = pointPair();
		nodes.get(POINT)!.orbit = orbit({ barycentre: 0 });
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const b = body(HELD_B, [0, 1, 0]);
		const plan = planOf(nodes, [POINT]);
		const { ctx } = scene([point, a, b], plan);
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(point, 1e6));
		await landed();
		system.update(frame(point, 1e6));
		expect(a.data.a).toBe(0);
		expect(a.data.parentId).toBe('x-1');
		expect(a.orbitElements).toBeUndefined();
		expect(b.orbitElements).toBe(b.data);
	});

	it('hands the light of the point to the stars as they part on screen', async () => {
		const { point, a, b, system } = await focusedSystem(10);
		// 1,000 px over 60°: 866 px per radian, so 10 units from 1e6 is under a pixel.
		for (let i = 0; i < 20; i++) system.update(frame(point, 1e6));
		expect(point.extrasolar!.light).toBe(1);
		expect(a.extrasolar!.light).toBe(0);
		// Close enough for 20 px apart.
		for (let i = 0; i < 20; i++) system.update(frame(point, 433));
		expect(point.extrasolar!.light).toBe(0);
		expect(b.extrasolar!.light).toBe(1);
		// Between the two, the light is shared.
		system.update(frame(point, 2165));
		const share = a.extrasolar!.light!;
		expect(share).toBeGreaterThan(0);
		expect(share).toBeLessThan(1);
		expect(point.extrasolar!.light).toBeCloseTo(1 - share, 9);
	});

	it('keeps the light of the third star of a point of three in the point', async () => {
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const b = body(HELD_B, [0, 10, 0]);
		a.extrasolar!.tree = null;
		b.extrasolar!.tree = null;
		const plan = planOf(pointOfThree(), [POINT]);
		const held = await holdStarSystem(scene([point, a, b], plan).ctx, plan);
		const system = new FocusedStarSystem(scene([point, a, b], held).ctx, () => {});
		system.update(frame(point, 1e6));
		await landed();
		for (let i = 0; i < 20; i++) system.update(frame(point, 433));
		expect(a.extrasolar!.light).toBe(1);
		expect(b.extrasolar!.light).toBe(1);
		expect(point.extrasolar!.light).toBeCloseTo(THIRD_SHARE, 12);
	});

	it('shows the halos and the lines while the orbit is wide enough on screen', async () => {
		const { point, system } = await focusedSystem(10);
		system.update(frame(point, 1e12));
		expect(system.shares.size).toBe(0);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		expect([...system.shares.keys()].sort()).toEqual(['x-11', 'x-12']);
		expect(system.shares.get('x-11')).toBe(1);
	});

	it('fades the pair out after the focus leaves, then takes the stars off it', async () => {
		const { point, a, b, notify, system } = await focusedSystem(10);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		notify.mockClear();
		// One step of the fade: the stars stay, for now.
		system.update(frame(undefined, 100, 100));
		expect(a.data.parentId).toBe('x-1');
		expect(a.extrasolar!.light).toBeGreaterThan(0);
		expect(a.extrasolar!.light).toBeLessThan(1);
		expect(system.stars.map((s) => s.id).sort()).toEqual([POINT, HELD_A, HELD_B]);
		expect(system.fading).toBe(true);
		for (let i = 0; i < 10; i++) system.update(frame(undefined, 100, 100));
		expect(a.data.parentId).toBe('');
		expect(a.orbitElements).toBeUndefined();
		expect(a.orbitCenter).toBeNull();
		expect(a.extrasolar!.drawnAt).toBeUndefined();
		expect(a.extrasolar!.pairAxis).toBeUndefined();
		expect(b.extrasolar!.light).toBeUndefined();
		expect(point.extrasolar!.light).toBeUndefined();
		expect(notify).toHaveBeenCalledTimes(1);
		expect(system.stars).toEqual([]);
	});

	it('keeps the point exact through the fade, with its light and the stars adding up', async () => {
		const { point, a, b, system } = await focusedSystem(10);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		expect(point.extrasolar!.light).toBe(0);
		let last = 0;
		for (let i = 0; i < 6; i++) {
			system.update(frame(undefined, 100, 50));
			const light = point.extrasolar!.light!;
			expect(light + a.extrasolar!.light!).toBeCloseTo(1, 12);
			expect(b.extrasolar!.light).toBe(a.extrasolar!.light);
			expect(system.stars).toContain(point.extrasolar);
			expect(light).toBeGreaterThan(last);
			expect(light - last).toBeLessThan(0.3);
			last = light;
		}
		system.update(frame(undefined, 100, 50));
		expect(point.extrasolar!.light).toBeUndefined();
		expect(system.stars).toEqual([]);
	});

	it('shows the centre of the system with the focus on a star of it', async () => {
		const { b, system } = await focusedSystem(10);
		system.update(frame(b, 1e6));
		expect([...system.centres]).toEqual([['x-1', 1]]);
	});

	it('shows the centre with no share of its orbits to carry it', async () => {
		const { b, system } = await focusedSystem(10);
		system.update(frame(b, 1e12));
		expect(system.shares.size).toBe(0);
		expect(system.centres.get('x-1')).toBe(1);
	});

	it('shows one halo while the focused body sits on the centre', async () => {
		const { point, a, system } = await focusedSystem(10);
		system.update(frame(a, 1e6));
		expect(system.centres.get('x-1')).toBe(0);
		system.update(frame(point, 1e6));
		expect(system.centres.get('x-1')).toBe(1);
	});

	it('takes the centre away with the last orbit of the system', async () => {
		const { point, system } = await focusedSystem(10);
		for (let i = 0; i < 10; i++) system.update(frame(point, 100));
		system.update(frame(undefined, 100, 100));
		expect(system.centres.get('x-1')).toBe(1);
		for (let i = 0; i < 10; i++) system.update(frame(undefined, 100, 100));
		expect(system.centres.size).toBe(0);
	});

	it('has no centre with no focus in a system', () => {
		const point = body(POINT, [0, 0, 0]);
		const { ctx } = scene([point], planOf(pointPair(), [POINT]));
		const system = new FocusedStarSystem(ctx, () => {});
		system.update(frame(undefined, 100));
		expect(system.centres.size).toBe(0);
	});

	it('names a drawn pair whose placement is not measured', async () => {
		const inView = async (assumed: string[]) => {
			const [point, a, b] = [
				body(POINT, [0, 0, 0]),
				body(HELD_A, [0, 0, 0]),
				body(HELD_B, [0, 10, 0])
			];
			const { ctx } = scene([point, a, b], planOf(pointPair({ assumed }), [POINT]));
			const promotion = { syncSystemBodies: vi.fn() } as unknown as PromotionRegistry;
			const systems = new ExoplanetSystems(ctx, promotion, () => {});
			systems.update(frame(a, 100));
			await landed();
			for (let i = 0; i < 10; i++) systems.update(frame(a, 100));
			return ctx.visibility.placementInView;
		};
		expect(await inView(['epoch', 'node'])).toBe(POINT);
		expect(await inView(['node'])).toBeNull();
	});

	it('draws a held star on an orbit on its own, and its point too', async () => {
		const point = body(POINT, [0, 0, 0]);
		const a = body(HELD_A, [0, 0, 0]);
		const b = body(HELD_B, [0, 10, 0]);
		a.extrasolar!.tree = null;
		b.extrasolar!.tree = null;
		const plan = planOf(pointPair(), [POINT]);
		const { ctx } = scene([point, a, b], plan);
		const promotion = { syncSystemBodies: vi.fn() } as unknown as PromotionRegistry;
		const systems = new ExoplanetSystems(ctx, promotion, () => {});
		systems.update(frame(a, 100));
		await landed();
		for (let i = 0; i < 10; i++) systems.update(frame(a, 100));
		const exact = systems.exactStars(a);
		const ids = [...exact, ...systems.companions(exact)].map((star) => star.id);
		expect(ids[0]).toBe(HELD_A);
		expect([...ids].sort()).toEqual([POINT, HELD_A, HELD_B].sort());
		const drawn = vi.mocked(promotion.syncSystemBodies).mock.lastCall?.[0];
		expect(drawn?.map((body) => body.data.id)).toEqual(['x-11', 'x-12']);
		expect(ctx.visibility.systemShares.get('x-12')).toBe(1);
	});
});
