import { describe, it, expect, vi } from 'vitest';
import { loadSystemsGlobal } from '#lib/fetch/systems-global.ts';
import type { BodyData } from '#lib/types/objects.ts';
import { ObjectType } from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import {
	elementsToState,
	GM_SUN_KM3_S2,
	muFromElements,
	parkingAltitudeKm
} from '#lib/math/travel/index.ts';
import { AU_KM } from '#lib/math/units.ts';
import {
	heliocentricAncestor,
	lookupIn,
	toTravelBody,
	transferCenterId,
	transferFrame,
	transferPlan,
	unplannedEnds,
	wellsAbove
} from './travel-body';
import { systemOf } from '#lib/state/nav-end.ts';

/** Minimal body row; only the fields the adapter reads are meaningful. */
function body(id: string, parentId: string, over: Partial<BodyData> = {}): BodyData {
	return {
		id,
		name: id,
		hasLocalized: false,
		objectType: ObjectType.PLANET,
		parentId,
		radiusKm: 1000,
		a: 1,
		e: 0.01,
		i: 0,
		om: 0,
		w: 0,
		ma: 0,
		n: 0.9856,
		epoch: 2451545,
		...over
	} as BodyData;
}

/** Sun, the two barycentres, and the bodies around them. */
function solarSystem() {
	const rows = [
		body('naif-10', 'naif-0'),
		body('naif-3', 'naif-10', { a: 1.00000261, n: 0.9856076 }),
		body('naif-399', 'naif-3', { a: 3.0e-5, radiusKm: 6371 }),
		body('naif-301', 'naif-3', { a: 2.57e-3, n: 13.1764, radiusKm: 1737.4 }),
		body('naif-5', 'naif-10', { a: 5.202887, n: 0.0830912 }),
		// Jupiter's own row is all zeroes in the export: its position comes from
		// sampled ephemeris, and it sits inside the barycentre either way.
		body('naif-599', 'naif-5', { a: 0, n: 0, radiusKm: 69911 }),
		body('naif-502', 'naif-5', { a: 4.4858e-3, n: 101.3747, radiusKm: 1560.8 }),
		body('naif-503', 'naif-5', { a: 7.1551e-3, n: 50.3176, radiusKm: 2631.2 })
	];
	return new Map(rows.map((r) => [r.id, r]));
}

describe('heliocentricAncestor', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);

	it('resolves Earth to the Earth-Moon barycentre', () => {
		expect(heliocentricAncestor(bodies.get('naif-399')!, look)!.id).toBe('naif-3');
	});

	it('resolves a moon of another planet to that planet barycentre', () => {
		expect(heliocentricAncestor(bodies.get('naif-502')!, look)!.id).toBe('naif-5');
	});

	it('resolves a body already orbiting the Sun to itself', () => {
		const asteroid = body('spkid-2000004', 'naif-10');
		expect(heliocentricAncestor(asteroid, lookupIn(new Map()))!.id).toBe('spkid-2000004');
	});

	it('returns null when the chain cannot be walked', () => {
		const orphan = body('naif-9999', 'naif-8888');
		expect(heliocentricAncestor(orphan, lookupIn(new Map()))).toBeNull();
	});

	it('gives up rather than looping on a cycle', () => {
		const cyclic = new Map([
			['a', body('a', 'b')],
			['b', body('b', 'a')]
		]);
		expect(heliocentricAncestor(cyclic.get('a')!, lookupIn(cyclic))).toBeNull();
	});
});

describe('toTravelBody', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);

	it('takes elements from the ancestor and size from the body', () => {
		const earth = toTravelBody(bodies.get('naif-399')!, look)!;
		expect(earth.radiusKm).toBe(6371);
		// The Earth-Moon barycentre's heliocentric orbit, not Earth's about it.
		expect(earth.elements.a).toBeCloseTo(1.00000261, 9);
	});

	// What decides whether an end is drawn where the crossing meets it or off the
	// live body. Read structurally — "the elements are an ancestor's" — it caught
	// every planet, since each one flies on its own system barycentre, and put
	// both ends of every trip on the bodies instead of at the arcs' ends.
	it('marks elements as borrowed only where the body leaves the centre they name', () => {
		const borrowed = (id: string) => toTravelBody(bodies.get(id)!, look)!.borrowedElements;
		// The Earth-Moon barycentre is 4700 km out: inside Earth.
		expect(borrowed('naif-399')).toBe(false);
		expect(borrowed('naif-599')).toBe(false);
		expect(borrowed('naif-301')).toBe(true);
		expect(borrowed('naif-502')).toBe(true);
	});

	it('gives the Sun no Hill radius, so its low orbit takes the ordinary path', () => {
		// Its row is a fit about the barycentre, 0.0046 au and e = 0.6.
		const row = {
			...bodies.get('naif-399')!,
			id: 'naif-10',
			parentId: 'naif-0',
			radiusKm: 695_700
		};
		const fit = { ...row, a: 0.0046, e: 0.6 };
		const sun = toTravelBody(fit, lookupIn(new Map([[fit.id, fit]])), null, 'own')!;
		expect(sun.hillKm).toBeUndefined();
		expect(parkingAltitudeKm(sun.radiusKm, sun.hillKm)).toBe(200);
	});

	it('still gives a planet its Hill radius', () => {
		expect(toTravelBody(bodies.get('naif-399')!, look)!.hillKm).toBeGreaterThan(0);
	});

	it('estimates mu when no measured value is loaded', () => {
		// systems-global is unloaded in tests, so every body takes the fallback.
		const earth = toTravelBody(bodies.get('naif-399')!, look)!;
		expect(earth.muEstimated).toBe(true);
		expect(earth.mu).toBeGreaterThan(0);
	});

	function withPressure(level: string, pa = 101325) {
		return toTravelBody(bodies.get('naif-399')!, look, {
			atmosphere: { type: 'x', pressure: { pa, level } }
		} as never)!;
	}

	it('reads surface pressure into bar', () => {
		expect(withPressure('surface').surfacePressureBar).toBeCloseTo(1.01325, 5);
	});

	// The exporter quotes the ground under whichever name that body's geodesy
	// gives it; all three are the surface. Earth's says "sea_level", and reading
	// only "surface" priced it airless — no drag on ascent, no aerocapture.
	it('accepts every name the exporter gives the surface datum', () => {
		expect(withPressure('sea_level').surfacePressureBar).toBeCloseTo(1.01325, 5);
		expect(withPressure('areoid').surfacePressureBar).toBeCloseTo(1.01325, 5);
	});

	it('ignores a level with no surface under it', () => {
		expect(withPressure('cloud_top').surfacePressureBar).toBeUndefined();
		expect(withPressure('one_bar').surfacePressureBar).toBeUndefined();
	});

	// Having no ground is not having no air. A giant is the best thing in the
	// system to brake against and the worst to quote a surface for, so the two
	// questions are answered separately.
	it('still reports an atmosphere where there is no surface to read it at', () => {
		expect(withPressure('cloud_top').hasAtmosphere).toBe(true);
		expect(withPressure('one_bar').hasAtmosphere).toBe(true);
		expect(withPressure('surface').hasAtmosphere).toBe(true);
	});

	it('says nothing about the air of a body whose detail never loaded', () => {
		expect(toTravelBody(bodies.get('naif-399')!, look)!.hasAtmosphere).toBeUndefined();
	});

	function withAtmosphere(atmosphere: unknown) {
		return toTravelBody(bodies.get('naif-399')!, look, { atmosphere } as never)!;
	}

	it('carries the quoted pressure as the braking-pass datum', () => {
		expect(withPressure('surface').aeroPressurePa).toBe(101325);
		expect(withPressure('cloud_top').aeroPressurePa).toBe(101325);
	});

	// Mercury ships a 5e-10 Pa upper limit — a non-detection dressed as a number,
	// not an envelope to brake against.
	it('reports no envelope for an upper limit', () => {
		expect(
			withAtmosphere({
				type: 'exosphere',
				pressure: { pa: 5e-10, level: 'surface', qualifier: 'upper_limit' }
			}).aeroPressurePa
		).toBeUndefined();
	});

	// The Sun's 12.5 kPa photosphere is the one envelope with no top to skim and
	// come back out of.
	it('reports no envelope at a photosphere', () => {
		expect(
			withAtmosphere({
				type: 'stellar_atmosphere',
				pressure: { pa: 12500, level: 'photosphere', qualifier: 'approximate' },
				structure: { datum: 'photosphere', datum_pressure_pa: 12500, layers: [] }
			}).aeroPressurePa
		).toBeUndefined();
	});

	// The giants quote their headline pressure at the cloud tops, but their
	// radius — and so the pass depth — is measured from the 1 bar datum.
	it('prefers the structure datum pressure over the headline reading', () => {
		expect(
			withAtmosphere({
				type: 'gas_giant_envelope',
				pressure: { pa: 10000, level: 'cloud_top' },
				structure: { datum: 'one_bar', datum_pressure_pa: 100000, layers: [] }
			}).aeroPressurePa
		).toBe(100000);
	});

	it('treats a body with no detail as airless', () => {
		expect(toTravelBody(bodies.get('naif-399')!, look)!.surfacePressureBar).toBeUndefined();
	});

	// Earth's IAU pole is the ICRF pole, so what comes back is the obliquity and
	// nothing else — which is the one case the conversion can be checked against
	// by hand.
	const EARTH_ORIENTATION = {
		pole_ra_0: 0,
		pole_ra_1: 0,
		pole_dec_0: 90,
		pole_dec_1: 0,
		w0: 190.147,
		w1: 360.9856235,
		w2: 0
	};

	it('reads the spin and the pole off the orientation', () => {
		const earth = toTravelBody(bodies.get('naif-399')!, look, {
			orientation: EARTH_ORIENTATION
		} as never)!;
		// One sidereal turn a day.
		expect(earth.spinRadPerSec).toBeCloseTo(7.292115e-5, 10);
		// The pole leans away from the ecliptic's own by the obliquity, in the
		// plane of the solstices.
		const [x, y, z] = earth.poleEcliptic!;
		expect(x).toBeCloseTo(0, 9);
		expect(y).toBeCloseTo(Math.sin((23.4392911 * Math.PI) / 180), 6);
		expect(z).toBeCloseTo(Math.cos((23.4392911 * Math.PI) / 180), 6);
	});

	// Triton's PCK pole, mean and nutation terms, and the angles of the Neptune system.
	const TRITON_DETAIL = {
		orientation: { ...EARTH_ORIENTATION, pole_ra_0: 299.36, pole_dec_0: 41.17 },
		nut_prec: {
			ra: [0, 0, 0, 0, 0, 0, 0, -32.35, 0, -6.28, -2.08, -0.74, -0.28, -0.11, -0.07, -0.02, -0.01],
			dec: [0, 0, 0, 0, 0, 0, 0, 22.55, 0, 2.1, 0.55, 0.16, 0.05, 0.02, 0.01, 0, 0],
			pm: []
		}
	};
	const NEPTUNE_ANGLES = [
		357.85, 52.316, 323.92, 62606.6, 220.51, 55064.2, 354.27, 46564.5, 75.31, 26109.4, 35.36,
		14325.4, 142.61, 2824.6, 177.85, 52.316, 647.84, 125213.2, 355.7, 104.632, 533.55, 156.948,
		711.4, 209.264, 889.25, 261.58, 1067.1, 313.896, 1244.95, 366.212, 1422.8, 418.528, 1600.65,
		470.844
	];

	it("reads the pole on today's date, nutation terms included", async () => {
		vi.stubGlobal('fetch', async () => Response.json({ nut_prec_angles: { 8: NEPTUNE_ANGLES } }));
		await loadSystemsGlobal();
		vi.unstubAllGlobals();
		vi.useFakeTimers({ now: Date.parse('2026-10-27T00:00:00Z'), toFake: ['Date'] });
		const triton = toTravelBody(
			body('naif-801', 'naif-8'),
			lookupIn(new Map()),
			TRITON_DETAIL as never,
			'own'
		)!;
		vi.useRealTimers();
		// Back to equatorial axes: the terms move the pole from dec 41.17° to 20.7°.
		const [, y, z] = triton.poleEcliptic!;
		const eps = (23.4392911 * Math.PI) / 180;
		const decDeg = (Math.asin(y * Math.sin(eps) + z * Math.cos(eps)) * 180) / Math.PI;
		expect(decDeg).toBeCloseTo(20.67, 1);
	});

	it('leaves both absent for a body that ships no orientation', () => {
		const earth = toTravelBody(bodies.get('naif-399')!, look)!;
		expect(earth.spinRadPerSec).toBeUndefined();
		expect(earth.poleEcliptic).toBeUndefined();
	});

	it('returns null for a body with no reachable heliocentric orbit', () => {
		expect(toTravelBody(body('naif-9999', 'naif-8888'), lookupIn(new Map()))).toBeNull();
	});

	// Without q/tp a parabolic comet is left with only a=0/n=0, which propagates
	// to nothing and reads as orbitless.
	it('carries the perihelion pair a parabolic orbit is described by', () => {
		const comet = body('spkid-1000616', 'naif-10', {
			a: 0,
			e: 1,
			n: 0,
			ma: 0,
			q: 0.8249,
			tp: 2182934.79,
			epoch: 2182934.79
		});
		const travel = toTravelBody(comet, lookupIn(new Map()))!;
		expect(travel.elements.q).toBe(0.8249);
		expect(travel.elements.tp).toBe(2182934.79);
		expect(elementsToState(travel.elements, 2461000)).not.toBeNull();
	});

	it('substitutes a positive radius for a missing one', () => {
		const sized = toTravelBody(
			body('naif-1234', 'naif-10', { radiusKm: NaN }),
			lookupIn(new Map())
		)!;
		expect(sized.radiusKm).toBeGreaterThan(0);
		expect(Number.isFinite(sized.mu)).toBe(true);
	});

	// The barycentre-referenced fit is only an orbit at the instant it is taken;
	// propagating it the years a trip lasts walked Mars 50 million km off the
	// planet the scene drew.
	it('prefers the Sun-centred fit for a heliocentric orbit', () => {
		const rows = solarSystem();
		rows.set(
			'naif-4',
			body('naif-4', 'naif-0', {
				a: 1.511776,
				n: 0.5302407,
				helioElements: { ...rows.get('naif-3')!, a: 1.523608, n: 0.5240208 }
			})
		);
		rows.set('naif-499', body('naif-499', 'naif-4', { a: 0, n: 0, radiusKm: 3389.5 }));
		const mars = toTravelBody(rows.get('naif-499')!, lookupIn(rows))!;
		expect(mars.elements.a).toBeCloseTo(1.523608, 6);
		expect(mars.elements.n).toBeCloseTo(0.5240208, 7);
	});

	// A moon goes round its planet; there is no Sun-centred version of that
	// orbit to prefer, and reaching for one would price the wrong transfer.
	it('keeps a body its own elements when the trip stays inside a system', () => {
		const rows = solarSystem();
		const io = body('naif-501', 'naif-5', {
			a: 2.819e-3,
			n: 203.4889,
			helioElements: { ...rows.get('naif-5')! }
		});
		rows.set('naif-501', io);
		expect(toTravelBody(io, lookupIn(rows), null, 'own')!.elements.a).toBeCloseTo(2.819e-3, 9);
	});
});

describe('transferCenterId', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);
	const plan = (origin: string, target: string) =>
		transferPlan(bodies.get(origin)!, bodies.get(target)!, look);

	it('draws a heliocentric arc from whatever its elements are measured from', () => {
		const rows = solarSystem();
		const emb = rows.get('naif-3')!;
		const jove = rows.get('naif-5')!;
		const earth = rows.get('naif-399')!;
		const jupiter = rows.get('naif-599')!;
		const kind = transferPlan(earth, jupiter, lookupIn(rows));

		// Without a Sun-centred fit the elements are the ancestor's own, about
		// whatever the export catalogues it against.
		expect(transferCenterId(kind, earth, jupiter, lookupIn(rows))).toBe('naif-10');

		rows.set('naif-3', { ...emb, parentId: 'naif-0', helioElements: { ...emb } });
		rows.set('naif-5', { ...jove, parentId: 'naif-0', helioElements: { ...jove } });
		expect(transferCenterId(kind, earth, jupiter, lookupIn(rows))).toBe('naif-10');

		// The Chebyshev fit before the Sun-centred one is taken: both ends really
		// are measured from the barycentre.
		rows.set('naif-3', { ...emb, parentId: 'naif-0', orbitalSource: OrbitalSource.SPICE });
		rows.set('naif-5', { ...jove, parentId: 'naif-0', orbitalSource: OrbitalSource.SPICE });
		expect(transferCenterId(kind, earth, jupiter, lookupIn(rows))).toBe('naif-0');
	});

	// The shipped perturbing asteroids hang under the barycentre so the scene
	// tree matches their Chebyshev ephemeris, but the catalogue row the resolver
	// falls back on describes them with SBDB's Sun-centred orbit — the frame has
	// to come from the orbital source, not from `parentId`.
	it('reads an SBDB orbit as Sun-centred however the body is filed', () => {
		const rows = solarSystem();
		const vesta = body('spkid-20000004', 'naif-0', {
			a: 2.3617,
			n: 0.2716,
			orbitalSource: OrbitalSource.SBDB
		});
		rows.set(vesta.id, vesta);
		const earth = rows.get('naif-399')!;
		const look = lookupIn(rows);
		const kind = transferPlan(earth, vesta, look);
		expect(transferCenterId(kind, earth, vesta, look)).toBe('naif-10');
		expect(transferCenterId(kind, vesta, earth, look)).toBe('naif-10');
	});

	// Asking the origin alone would flip the anchor depending on which way round
	// the trip is read, drawing one end or the other adrift.
	it('anchors on the Sun when the two ends disagree, whichever way round', () => {
		const rows = solarSystem();
		const emb = rows.get('naif-3')!;
		rows.set('naif-3', { ...emb, parentId: 'naif-0', orbitalSource: OrbitalSource.SPICE });
		const comet = body('spkid-1000616', 'naif-10', {
			a: 17.834,
			n: 0.01308,
			orbitalSource: OrbitalSource.SBDB
		});
		rows.set(comet.id, comet);
		const earth = rows.get('naif-399')!;
		const look = lookupIn(rows);
		const kind = transferPlan(earth, comet, look);
		expect(transferCenterId(kind, earth, comet, look)).toBe('naif-10');
		expect(transferCenterId(kind, comet, earth, look)).toBe('naif-10');
	});

	it('centres a system transfer on the body being gone round', () => {
		const earth = bodies.get('naif-399')!;
		const moon = bodies.get('naif-301')!;
		expect(transferCenterId(plan('naif-399', 'naif-301'), earth, moon, look)).toBe('naif-399');
	});
});

describe('transferPlan', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);
	const plan = (from: string, to: string) => transferPlan(bodies.get(from)!, bodies.get(to)!, look);

	it('sends bodies of different primaries round the Sun', () => {
		expect(plan('naif-399', 'naif-502')).toEqual({ kind: 'heliocentric' });
	});

	// Earth and its Moon share one heliocentric orbit, so there is no arc between
	// them out there; the transfer belongs about Earth, which is one of the ends.
	it('solves Earth to its own Moon about Earth', () => {
		expect(plan('naif-399', 'naif-301')).toEqual({ kind: 'system', primary: 'origin' });
	});

	it('solves the way back about Earth too', () => {
		expect(plan('naif-301', 'naif-399')).toEqual({ kind: 'system', primary: 'target' });
	});

	it('reads a planet as the centre of its own barycentre', () => {
		expect(plan('naif-502', 'naif-599')).toEqual({ kind: 'system', primary: 'target' });
	});

	// Neither end is the body the arc goes round, so it is an ordinary two-orbit
	// transfer again — about Jupiter rather than about the Sun.
	it('sends one moon to another of the same planet round their planet', () => {
		expect(plan('naif-502', 'naif-503')).toMatchObject({
			kind: 'sibling',
			centreId: 'naif-599'
		});
	});

	// systems-global is unloaded in tests, so the mass comes from Kepler's third
	// law on Europa's own orbit — which is exactly the fallback's job.
	it('recovers the planet mass from a moon it never looked up', () => {
		const solved = plan('naif-502', 'naif-503');
		const mu = solved.kind === 'sibling' ? solved.centralMu : NaN;
		// Jupiter's GM, 1.26687e8 km³/s², to within a tenth of a percent.
		expect(mu / 1.26687e8).toBeCloseTo(1, 3);
	});

	// Both ends on one body: the trip is between two of its orbits, and it is the
	// panel that decides whether the pair of them is a trip at all.
	it('reads one body at both ends as an orbit change', () => {
		expect(plan('naif-399', 'naif-399')).toEqual({ kind: 'orbit-change' });
	});

	it('blocks a pair whose shared centre has no mass to be found', () => {
		const rows = [
			body('rock', 'naif-10'),
			body('rock-a', 'rock', { n: 0 }),
			body('rock-b', 'rock', { n: 0 })
		];
		const rocks = new Map(rows.map((r) => [r.id, r]));
		expect(transferPlan(rocks.get('rock-a')!, rocks.get('rock-b')!, lookupIn(rocks))).toEqual({
			kind: 'blocked',
			reason: 'unknown-primary',
			bodyId: 'rock'
		});
	});

	it('blocks a body whose orbit cannot be resolved', () => {
		expect(transferPlan(bodies.get('naif-399')!, body('naif-9999', 'naif-8888'), look)).toEqual({
			kind: 'blocked',
			reason: 'unknown-orbit',
			bodyId: 'naif-9999'
		});
	});
});

describe('a trip to another star', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);
	const earth = bodies.get('naif-399')!;
	// A star row has no orbit and no parent; a planet goes round its host.
	const tauCeti = body('x-21238067', '', { objectType: ObjectType.EXTRASOLAR, a: 0, n: 0 });
	const proxima = body('x-27424668', '', { objectType: ObjectType.EXTRASOLAR, a: 0, n: 0 });
	const proximaB = body('x-27424668-b-1', 'x-27424668', { objectType: ObjectType.EXOPLANET });
	const proximaD = body('x-27424668-b-3', 'x-27424668', { objectType: ObjectType.EXOPLANET });

	it('names the system of an end by its star', () => {
		expect(systemOf('naif-399')).toBe('naif-10');
		expect(systemOf('spkid-20000004')).toBe('naif-10');
		expect(systemOf('x-21238067')).toBe('x-21238067');
		expect(systemOf('x-27424668-b-1')).toBe('x-27424668');
	});

	it('crosses between two systems, either way round', () => {
		expect(transferPlan(earth, tauCeti, look)).toEqual({
			kind: 'interstellar',
			originSystem: 'naif-10',
			targetSystem: 'x-21238067'
		});
		expect(transferPlan(proximaB, earth, look)).toEqual({
			kind: 'interstellar',
			originSystem: 'x-27424668',
			targetSystem: 'naif-10'
		});
		expect(transferPlan(tauCeti, proximaB, look)).toMatchObject({ kind: 'interstellar' });
	});

	describe('inside the system of another star', () => {
		const MU = 0.12 * GM_SUN_KM3_S2;
		/** No star row in the lookup: the trip has only its two ends. */
		const none = lookupIn(new Map());
		const noOrbit = body('x-27424668-b-4', 'x-27424668', {
			objectType: ObjectType.EXOPLANET,
			n: 0
		});

		it('goes between two planets about the star', () => {
			expect(transferPlan(proximaB, proximaD, none, MU)).toEqual({
				kind: 'sibling',
				centreId: 'x-27424668',
				centralMu: MU
			});
		});

		it('goes between a star and its own planet, either way round', () => {
			expect(transferPlan(proxima, proximaB, none, MU)).toEqual({
				kind: 'system',
				primary: 'origin',
				centralMu: MU
			});
			expect(transferPlan(proximaB, proxima, none, MU)).toEqual({
				kind: 'system',
				primary: 'target',
				centralMu: MU
			});
		});

		it('joins two orbits about one body', () => {
			expect(transferPlan(proxima, proxima, none, MU)).toEqual({ kind: 'orbit-change' });
			expect(transferPlan(proximaB, proximaB, none, MU)).toEqual({ kind: 'orbit-change' });
			expect(transferPlan(noOrbit, noOrbit, none)).toEqual({ kind: 'orbit-change' });
		});

		it("takes μ from a planet's period when the mass of the star is unknown", () => {
			const fromPeriod = muFromElements(proximaB);
			expect(transferPlan(proximaB, proximaD, none)).toMatchObject({ centralMu: fromPeriod });
			expect(transferPlan(proxima, proximaD, none, null)).toMatchObject({
				centralMu: muFromElements(proximaD)
			});
			expect(fromPeriod).toBeGreaterThan(0);
		});

		it('blocks a planet with no published orbit', () => {
			const blocked = { kind: 'blocked', reason: 'unknown-orbit', bodyId: noOrbit.id };
			expect(transferPlan(proximaB, noOrbit, none, MU)).toEqual(blocked);
			expect(transferPlan(noOrbit, proximaB, none, MU)).toEqual(blocked);
			expect(transferPlan(proxima, noOrbit, none, MU)).toEqual(blocked);
		});

		it('keeps each frame about its own orbits, with the μ of the star', () => {
			const sibling = transferFrame(transferPlan(proximaB, proximaD, none, MU));
			expect(sibling).toEqual({ orbit: 'own', centralMu: MU });
			const outbound = transferFrame(transferPlan(proxima, proximaB, none, MU));
			expect(outbound).toEqual({ orbit: 'own', systemPrimary: 'departure', centralMu: MU });
			const inbound = transferFrame(transferPlan(proximaB, proxima, none, MU));
			expect(inbound).toEqual({ orbit: 'own', systemPrimary: 'target', centralMu: MU });
			const same = transferFrame(transferPlan(proxima, proxima, none, MU));
			expect(same).toEqual({ orbit: 'own', orbitChange: true });
		});

		it('measures every frame from the star, or from the body it stays at', () => {
			const center = (from: BodyData, to: BodyData) =>
				transferCenterId(transferPlan(from, to, none, MU), from, to, none);
			expect(center(proximaB, proximaD)).toBe('x-27424668');
			expect(center(proxima, proximaB)).toBe('x-27424668');
			expect(center(proximaB, proxima)).toBe('x-27424668');
			expect(center(proxima, proxima)).toBe('x-27424668');
			expect(center(proximaB, proximaB)).toBe('x-27424668-b-1');
		});

		it('never reads the solar lookup', () => {
			const lookup = vi.fn(look);
			transferPlan(proximaB, proximaD, lookup, MU);
			transferPlan(proxima, proximaB, lookup, MU);
			expect(lookup).not.toHaveBeenCalled();
		});

		it('offers the search the star and the planets of the other end', () => {
			const away = [proxima, proximaB, proximaD, noOrbit, tauCeti];
			const scene = new Map([...bodies, ...away.map((b) => [b.id, b] as const)]);
			const ids = (against: BodyData) => unplannedEnds(against, scene);
			expect(ids(proximaB)).toEqual(new Set([noOrbit.id]));
			expect(ids(proxima)).toEqual(new Set([noOrbit.id]));
			expect(ids(earth).has(proximaB.id)).toBe(false);
			expect(ids(earth).has(proxima.id)).toBe(false);
			expect(unplannedEnds(null, scene).size).toBe(0);
			// Nothing plans a trip to a planet with no orbit, but its own orbits.
			expect(ids(noOrbit)).toEqual(new Set([proxima.id, proximaB.id, proximaD.id]));
		});
	});

	it('measures a trip to or from the solar system about the barycentre', () => {
		expect(transferCenterId(transferPlan(earth, tauCeti, look), earth, tauCeti, look)).toBe(
			'naif-0'
		);
		expect(transferCenterId(transferPlan(proximaB, earth, look), proximaB, earth, look)).toBe(
			'naif-0'
		);
	});

	it('measures a trip between two other stars about the star it leaves', () => {
		expect(transferCenterId(transferPlan(tauCeti, proximaB, look), tauCeti, proximaB, look)).toBe(
			'x-21238067'
		);
		expect(transferCenterId(transferPlan(proximaB, tauCeti, look), proximaB, tauCeti, look)).toBe(
			'x-27424668'
		);
	});
});

describe('wellsAbove', () => {
	const bodies = solarSystem();
	const look = lookupIn(bodies);
	const wells = (id: string) => wellsAbove(bodies.get(id)!, look);

	it('puts a planet in no well, whatever barycentre holds it', () => {
		expect(wells('naif-399')).toEqual([]);
		expect(wells('naif-599')).toEqual([]);
		expect(wells('naif-5')).toEqual([]);
	});

	// systems-global holds no masses in tests, so each μ comes from the moon's own orbit.
	it("puts a moon in its planet's well, at the radius of its own orbit", () => {
		const [europa] = wells('naif-502')!;
		expect(europa.mu / 1.26687e8).toBeCloseTo(1, 3);
		expect(europa.radiusKm).toBeCloseTo(4.4858e-3 * AU_KM, 6);
		const [moon] = wells('naif-301')!;
		expect(moon.radiusKm).toBeCloseTo(2.57e-3 * AU_KM, 6);
	});

	it('lists the wells of a craft about a moon from the outermost in', () => {
		const craft = body('probe-1', 'naif-301', { a: 2000 / AU_KM, n: 0 });
		const [earth, moon] = wellsAbove(craft, look)!;
		expect(earth.radiusKm).toBeCloseTo(2.57e-3 * AU_KM, 6);
		expect(moon.radiusKm).toBeCloseTo(2000, 6);
	});

	it('has no answer for a chain it cannot walk', () => {
		expect(wellsAbove(body('naif-9999', 'naif-8888'), look)).toBeNull();
	});
});
