import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ObjectType, type BodyData, type PositionedBody } from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { EARTH_ID } from '#lib/constants.ts';
import { PromotionRegistry, type PromotionDeps } from './promotion';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { PointCloudSystem } from '#lib/scene/pointclouds/system.ts';
import { MinorBucket } from '#lib/fetch/position/minor-columns.ts';

vi.mock('#lib/fetch/position/labels.ts', () => ({ fetchLabels: () => Promise.resolve(new Map()) }));

vi.mock('#lib/scene/objects/body/lifecycle.ts', () => ({
	buildMajorBodies: (bodies: PositionedBody[], ...rest: unknown[]) => {
		const bodyObjects = rest[3] as Map<string, unknown>;
		for (const b of bodies) bodyObjects.set(b.data.id, { body: b });
	},
	disposeMaterial: () => {}
}));
vi.mock('#lib/scene/objects/body/bulk.ts', () => ({ buildTrails: () => {} }));
vi.mock('#lib/scene/objects/body/textures.ts', () => ({
	loadBodyLabel: () => {},
	unloadBodyTexture: () => {}
}));
vi.mock('#lib/scene/objects/body/model.ts', () => ({ unloadBodyModel: () => {} }));
vi.mock('#lib/scene/objects/surface/nomenclature.ts', () => ({
	disposeNomenclatureLabels: () => {}
}));

// Earth-sat emphasis ramps off members valid at sim time; scrubbing across a
// snapshot's validity window loads no data, so the registry must recount on
// sim-time changes alone, not only on chunk flushes and rollovers.

/** Snapshot validity window: the whole Earth zone shares the file header's bounds. */
const WINDOW_START = 2461217.6;
const WINDOW_END = 2461273.9;
const MEMBERS = 600;

function mkBody(data: Partial<BodyData> & Pick<BodyData, 'id'>): PositionedBody {
	return {
		data: {
			name: null,
			objectType: ObjectType.SPACECRAFT,
			parentId: EARTH_ID,
			a: 0,
			e: 0,
			i: 0,
			om: 0,
			w: 0,
			ma: 0,
			n: 0,
			epoch: WINDOW_START,
			radiusKm: 0,
			hasLocalized: false,
			validityStart: WINDOW_START,
			validityEnd: WINDOW_END,
			orbitalSource: OrbitalSource.CELESTRAK,
			...data
		},
		position: [0, 0, 0]
	};
}

function buildRegistry(jd: number) {
	const bucket = new Map<string, PositionedBody>();
	for (let i = 0; i < MEMBERS; i++) bucket.set(`sat-${i}`, mkBody({ id: `sat-${i}` }));
	const clock = { jd };
	const setEarthSatEmphasis = vi.fn();
	const ctx = {
		bodies: {
			spacecraftByParent: new Map([[EARTH_ID, bucket]]),
			asteroidBodiesByZone: new Map(),
			dirtySpacecraftGroups: new Set<string>(),
			dirtyAsteroidZones: new Set<string>(),
			findAsteroidZone: () => undefined,
			onBodiesAdded: () => () => {}
		},
		onEarthSatRollover: () => () => {},
		onGroupFilterChange: () => () => {},
		onSmallBodyFilterChange: () => () => {},
		earthSatFilter: null,
		smallBodyFilter: null,
		getBody: () => undefined,
		place: (body: PositionedBody) => body.position
	} as unknown as ContextManager;
	const pointClouds = {
		setEarthSatEmphasis,
		setEmphasizedSmallBodyZone: vi.fn(),
		rebuildMinor: vi.fn(),
		basis: () => null
	} as unknown as PointCloudSystem;
	const deps = {
		bodyObjects: new Map(),
		ctx,
		clock,
		pointClouds,
		hoveredBodyIds: new Set<string>(),
		inFocus: () => false,
		onUserPromotedChange: vi.fn(),
		scene: { remove: vi.fn() },
		renderer: { domElement: {} },
		assignMapLayerToTrails: () => {},
		repositionAll: () => {}
	} as unknown as PromotionDeps;
	return { registry: new PromotionRegistry(deps), deps, clock, setEarthSatEmphasis };
}

describe('earth-sat emphasis across sim time', () => {
	let harness: ReturnType<typeof buildRegistry>;

	beforeEach(() => {
		// Loaded past the snapshot's validity window: nothing is observable.
		harness = buildRegistry(WINDOW_END + 15);
	});

	it('counts nothing outside the validity window', () => {
		harness.registry.onSimTimeChanged();
		expect(harness.setEarthSatEmphasis).toHaveBeenLastCalledWith(0);
	});

	it('recounts when the clock scrubs back into the window', () => {
		harness.registry.onSimTimeChanged();
		harness.clock.jd = WINDOW_START + 1;
		harness.registry.onSimTimeChanged();
		expect(harness.setEarthSatEmphasis).toHaveBeenLastCalledWith(MEMBERS);
	});

	it('skips the walk while the clock stays inside the counted bracket', () => {
		harness.clock.jd = WINDOW_START + 1;
		harness.registry.onSimTimeChanged();
		harness.setEarthSatEmphasis.mockClear();
		harness.clock.jd = WINDOW_START + 2;
		harness.registry.onSimTimeChanged();
		expect(harness.setEarthSatEmphasis).not.toHaveBeenCalled();
	});
});

describe('asteroid-moon auto-promotion', () => {
	/** `31 Euphrosyne` is in MINOR_PROMOTED_IDS; `22 Kalliope` is in neither
	 *  curated set, standing in for the hundreds of belt and TNO binaries. */
	const CURATED_HOST = 'spkid-20000031';
	const PLAIN_HOST = 'spkid-20000022';

	async function promotedIds(): Promise<Set<string>> {
		const hosts = new Map(
			[CURATED_HOST, PLAIN_HOST].map((id) => [
				id,
				mkBody({ id, objectType: ObjectType.ASTEROID_MAIN_BELT, parentId: 'naif-10' })
			])
		);
		const moons = new MinorBucket(new Map());
		moons.addPlaceholder(
			mkBody({ id: 'spkid-120000031', objectType: ObjectType.MOON, parentId: CURATED_HOST })
		);
		moons.addPlaceholder(
			mkBody({ id: 'spkid-120000022', objectType: ObjectType.MOON, parentId: PLAIN_HOST })
		);
		const ctx = {
			bodies: {
				spacecraftByParent: new Map(),
				asteroidBodiesByZone: new Map([['small_body_moons', moons]]),
				dirtySpacecraftGroups: new Set<string>(),
				dirtyAsteroidZones: new Set<string>(),
				findAsteroidZone: () => 'small_body_moons',
				onBodiesAdded: () => () => {}
			},
			onEarthSatRollover: () => () => {},
			onGroupFilterChange: () => () => {},
			onSmallBodyFilterChange: () => () => {},
			earthSatFilter: null,
			smallBodyFilter: null,
			getBody: (id: string) => hosts.get(id),
			place: (body: PositionedBody) => body.position
		} as unknown as ContextManager;
		const bodyObjects = new Map<string, unknown>();
		new PromotionRegistry({
			bodyObjects,
			ctx,
			clock: { jd: WINDOW_START + 1 },
			pointClouds: {
				setEarthSatEmphasis: vi.fn(),
				setEmphasizedSmallBodyZone: vi.fn(),
				rebuildMinor: vi.fn(),
				basis: () => null
			},
			// Read before the mocked buildMajorBodies sees it.
			renderer: { domElement: {} },
			assignMapLayerToTrails: () => {},
			repositionAll: () => {},
			inFocus: () => false
		} as unknown as PromotionDeps);
		// The only sweep runs once fetchLabels resolves.
		await Promise.resolve();
		return new Set(bodyObjects.keys());
	}

	it('promotes a moon and its host only when the host is curated', async () => {
		expect(await promotedIds()).toEqual(new Set([CURATED_HOST, 'spkid-120000031']));
	});
});

describe('persistent star promotion', () => {
	it('keeps previously focused stars clearable and preserves the current focus', async () => {
		const { registry, deps } = buildRegistry(WINDOW_START + 1);
		await Promise.resolve();
		let focusedId: string | undefined;
		deps.inFocus = (id) => id === focusedId;
		const first = mkBody({ id: 'extrasolar-1', objectType: ObjectType.EXTRASOLAR });
		const second = mkBody({ id: 'extrasolar-2', objectType: ObjectType.EXTRASOLAR });

		registry.ensureBodyObjects(first);
		focusedId = first.data.id;
		registry.emitUserPromotedCount();
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(0);

		registry.ensureBodyObjects(second);
		focusedId = second.data.id;
		registry.emitUserPromotedCount();
		expect(deps.bodyObjects.has(first.data.id)).toBe(true);
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(1);

		registry.clearUserPromoted();
		expect([...deps.bodyObjects.keys()]).toEqual([second.data.id]);
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(0);

		focusedId = undefined;
		registry.emitUserPromotedCount();
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(1);
		registry.clearUserPromoted();
		expect(deps.bodyObjects.size).toBe(0);
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(0);

		registry.ensureBodyObjects(first);
		registry.ensureBodyObjects(first);
		expect([...deps.bodyObjects.keys()]).toEqual([first.data.id]);
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(1);
	});

	it('lets go of the chunks a torn-down probe trail holds', async () => {
		const { registry } = buildRegistry(WINDOW_START + 1);
		await Promise.resolve();
		const probe = mkBody({ id: 'probe-1' });
		const drop = vi.fn();
		probe.probeTrail = { drop } as unknown as PositionedBody['probeTrail'];
		registry.ensureBodyObjects(probe);
		registry.clearUserPromoted();
		expect(drop).toHaveBeenCalledTimes(1);
	});

	it('keeps a landed probe in view and the body it stands on', async () => {
		const { registry, deps } = buildRegistry(WINDOW_START + 1);
		await Promise.resolve();
		const host = mkBody({ id: 'spkid-2000433', objectType: ObjectType.ASTEROID });
		const probe = mkBody({ id: 'near-shoemaker', parentId: host.data.id });
		const other = mkBody({ id: 'extrasolar-1', objectType: ObjectType.EXTRASOLAR });
		deps.inFocus = (id) => id === host.data.id || id === probe.data.id;
		for (const b of [host, probe, other]) registry.ensureBodyObjects(b);
		registry.emitUserPromotedCount();
		expect(deps.onUserPromotedChange).toHaveBeenLastCalledWith(1);
		registry.clearUserPromoted();
		expect(new Set(deps.bodyObjects.keys())).toEqual(new Set([host.data.id, probe.data.id]));
	});
});

describe('the bodies of a drawn planetary system', () => {
	const HOST = 'x-27424668';
	const B = 'x-27424668-b-1';
	const C = 'x-27424668-b-2';

	function harness() {
		const bodies = new Map<string, PositionedBody>([
			[HOST, mkBody({ id: HOST, objectType: ObjectType.EXTRASOLAR, parentId: '' })],
			[B, mkBody({ id: B, objectType: ObjectType.EXOPLANET, parentId: HOST })],
			[C, mkBody({ id: C, objectType: ObjectType.EXOPLANET, parentId: HOST })]
		]);
		const ctx = {
			bodies: {
				spacecraftByParent: new Map(),
				asteroidBodiesByZone: new Map(),
				dirtySpacecraftGroups: new Set<string>(),
				dirtyAsteroidZones: new Set<string>(),
				onBodiesAdded: () => () => {}
			},
			onEarthSatRollover: () => () => {},
			onGroupFilterChange: () => () => {},
			onSmallBodyFilterChange: () => () => {},
			earthSatFilter: null,
			smallBodyFilter: null,
			getBody: (id: string) => bodies.get(id),
			place: (body: PositionedBody) => body.position
		} as unknown as ContextManager;
		const bodyObjects = new Map<string, { body: PositionedBody }>();
		let focused: string | undefined;
		const onUserPromotedChange = vi.fn();
		const hoveredBodyIds = new Set<string>();
		const registry = new PromotionRegistry({
			bodyObjects,
			ctx,
			clock: { jd: WINDOW_START },
			scene: { remove: () => {} },
			clickables: [],
			meshToBody: new Map(),
			pointClouds: {
				setEarthSatEmphasis: vi.fn(),
				setEmphasizedSmallBodyZone: vi.fn(),
				rebuildMinor: vi.fn(),
				basis: () => null
			},
			renderer: { domElement: {} },
			hoveredBodyIds,
			assignMapLayerToTrails: () => {},
			repositionAll: () => {},
			inFocus: (id: string) => id === focused,
			onUserPromotedChange
		} as unknown as PromotionDeps);
		return {
			registry,
			bodies,
			hoveredBodyIds,
			built: () => new Set(bodyObjects.keys()),
			bodyOf: (id: string) => bodyObjects.get(id)?.body,
			/** The halo that the view makes for `id` from its name-tree row. */
			rowBody: (id: string) => mkBody({ id, objectType: ObjectType.EXTRASOLAR, parentId: '' }),
			focus: (id: string | undefined) => (focused = id),
			onUserPromotedChange
		};
	}

	it('keeps a pinned planet that no drawn system holds', () => {
		const h = harness();
		h.registry.setPinned([B]);
		expect(h.built()).toEqual(new Set([B]));
		h.registry.syncSystemBodies([]);
		expect(h.built()).toEqual(new Set([B]));
	});

	it('builds them, and takes down the ones that left', () => {
		const h = harness();
		h.registry.syncSystemBodies([...h.bodies.values()]);
		expect(h.built()).toEqual(new Set([HOST, B, C]));
		// A planet keeps no orbit it was not given.
		expect(h.bodies.get(B)!.orbitElements).toBeUndefined();
		// They are not the reader's: the clear button does not count them.
		h.registry.emitUserPromotedCount();
		expect(h.onUserPromotedChange).toHaveBeenLastCalledWith(0);
		h.registry.syncSystemBodies([]);
		expect(h.built()).toEqual(new Set());
	});

	it('keeps a focused planet until it is cleared, as a focused star', () => {
		const h = harness();
		h.registry.syncSystemBodies([...h.bodies.values()]);
		h.focus(B);
		h.registry.syncSystemBodies([]);
		expect(h.built()).toEqual(new Set([B]));
		h.focus(undefined);
		h.registry.syncSystemBodies([]);
		expect(h.built()).toEqual(new Set([B]));
		h.registry.clearUserPromoted();
		expect(h.built()).toEqual(new Set());
	});

	it('builds a star the view picked, and takes it down once let go', () => {
		const h = harness();
		const host = h.bodies.get(HOST)!;
		h.registry.syncViewBodies([host]);
		expect(h.built()).toEqual(new Set([HOST]));
		expect(h.registry.heldForView(HOST)).toBe(true);
		h.registry.emitUserPromotedCount();
		expect(h.onUserPromotedChange).toHaveBeenLastCalledWith(0);
		h.registry.syncViewBodies([]);
		expect(h.built()).toEqual(new Set());
	});

	it('lets go of the hover of a halo taken down under the pointer', () => {
		const h = harness();
		const body = { style: { cursor: 'pointer' } };
		vi.stubGlobal('document', { body });
		try {
			h.registry.syncViewBodies([h.rowBody(HOST), h.rowBody(B)]);
			h.hoveredBodyIds.add(HOST);
			h.registry.syncViewBodies([h.rowBody(HOST)]);
			expect(body.style.cursor).toBe('pointer');
			h.registry.syncViewBodies([]);
			expect(h.hoveredBodyIds.size).toBe(0);
			expect(body.style.cursor).toBe('');
		} finally {
			vi.unstubAllGlobals();
		}
	});

	it('gives the halo of the view up to its object once the focus builds it', () => {
		const h = harness();
		const host = h.bodies.get(HOST)!;
		h.registry.syncViewBodies([h.rowBody(HOST)]);
		h.focus(HOST);
		h.registry.ensureBodyObjects(host);
		expect(h.bodyOf(HOST)).toBe(host);
		expect(h.registry.heldForView(HOST)).toBe(false);
		h.registry.syncViewBodies([]);
		expect(h.built()).toEqual(new Set([HOST]));
		h.focus(undefined);
		h.registry.clearUserPromoted();
		expect(h.built()).toEqual(new Set());
	});

	it('gives the halo of the view up to its object once a drawn system builds it', () => {
		const h = harness();
		const host = h.bodies.get(HOST)!;
		h.registry.syncViewBodies([h.rowBody(HOST)]);
		h.registry.syncSystemBodies([host]);
		h.registry.syncViewBodies([]);
		expect(h.bodyOf(HOST)).toBe(host);
		expect(h.registry.heldForView(HOST)).toBe(false);
	});

	it('keeps a focused host while its system draws, after the focus moves to a planet', () => {
		const h = harness();
		h.focus(HOST);
		h.registry.ensureBodyObjects(h.bodies.get(HOST)!);
		h.registry.syncSystemBodies([...h.bodies.values()]);
		h.focus(B);
		h.registry.syncSystemBodies([...h.bodies.values()]);
		expect(h.built()).toEqual(new Set([HOST, B, C]));
	});
});
