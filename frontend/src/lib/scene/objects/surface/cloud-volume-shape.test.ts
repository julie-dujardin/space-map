import { describe, expect, it } from 'vitest';
import { glslVec3 } from '#lib/scene/dust/glsl.ts';
import { NOISE_VALUE_GLSL, cloudValue, detailValue } from './cloud-noise';
import {
	CLOUD_SHAPE_GLSL,
	CROSS_FADE_GLSL,
	FORM_CONSTANTS,
	MAX_TOP_KM,
	SHAPE_CONSTANTS,
	SLAB_TOP_KM,
	STREAK_AXES,
	cloudBase,
	cloudColumn,
	cloudColumnAt,
	cloudForm,
	cloudLayer,
	cloudProfile,
	cloudType,
	columnOptics,
	coverField,
	coverMask,
	crossFade,
	denseOctaves,
	denseSplit,
	massOptics,
	elementCover,
	elementDepth,
	elementExtinction,
	elementOpacity,
	elementTopShare,
	depthLift,
	elementResolve,
	footEdge,
	denseShare,
	erodedField,
	formKinds,
	glslFloat,
	groundedColumn,
	horizonReliefPx,
	layerOpacity,
	localEast,
	lowerShare,
	marchStep,
	STEP_LIMIT,
	marchReach,
	modelColumn,
	modelKinds,
	normalCdf,
	satelliteColumn,
	shadowTexelShare,
	shadowUnwarp,
	shadowWarp,
	SHADOW_WARP_GLSL,
	octaveScore,
	octaveWeight,
	profileAbove,
	profileMean,
	REACH_FROM_KM,
	REACH_FULL_KM,
	slabSpan,
	sphereHits,
	streakPair,
	streakPlace,
	volumeShare,
	weatherHalfAngle
} from './cloud-volume-shape';
import { runGlsl } from './test-helpers';

const R = 6378;

/** A camera `alt` km over the point (R, 0, 0), looking `down` radians under the horizontal. */
function ray(alt: number, down: number): { o: number[]; d: number[] } {
	return { o: [R + alt, 0, 0], d: [-Math.sin(down), Math.cos(down), 0] };
}

describe('cloudColumn', () => {
	it('rises with opacity to the highest top', () => {
		const tops = [0, 0.25, 0.5, 0.75, 1].map((c) => cloudColumn(c).topKm);
		for (let i = 1; i < tops.length; i++) expect(tops[i]).toBeGreaterThan(tops[i - 1]);
		expect(tops[4]).toBeCloseTo(MAX_TOP_KM);
	});

	it('keeps the base under the top and above the slab floor', () => {
		for (const c of [-1, 0, 0.1, 0.5, 1, 2]) {
			const { baseKm, topKm } = cloudColumn(c);
			expect(topKm - baseKm).toBeGreaterThanOrEqual(0.6 - 1e-9);
			expect(baseKm).toBeGreaterThanOrEqual(0.3);
			expect(topKm).toBeLessThanOrEqual(13);
		}
	});
});

describe('cloudColumnAt', () => {
	it('keeps the top of the data', () => {
		for (const top of [2, 5, 9, 14]) {
			for (const c of [0.1, 0.5, 1]) expect(cloudColumnAt(c, top).topKm).toBe(top);
		}
	});

	it('reaches down to a low base under an opaque cloud', () => {
		expect(cloudBase(12, 1)).toBeCloseTo(1.2);
		expect(cloudBase(2, 1)).toBeCloseTo(1.2);
	});

	it('makes a thin cloud a sheet under its top', () => {
		expect(cloudBase(10, 0)).toBeCloseTo(8.5);
		expect(cloudBase(10, 0.2)).toBeGreaterThan(7);
	});

	it('lowers the base as the opacity grows', () => {
		const bases = [0, 0.25, 0.5, 0.75, 1].map((c) => cloudBase(10, c));
		for (let i = 1; i < bases.length; i++) expect(bases[i]).toBeLessThan(bases[i - 1]);
	});

	it('keeps a column at least the thinnest deep, above the lowest base', () => {
		for (const top of [-1, 0, 0.5, 1, 1.5, 3, 15]) {
			for (const c of [-1, 0, 0.3, 1, 2]) {
				const { baseKm, topKm } = cloudColumnAt(c, top);
				expect(topKm - baseKm).toBeGreaterThanOrEqual(0.6 - 1e-9);
				expect(baseKm).toBeGreaterThanOrEqual(0.5 - 1e-9);
			}
		}
	});
});

describe('groundedColumn', () => {
	it('stands the column on the ground', () => {
		const column = cloudColumn(0.3);
		const grounded = groundedColumn(column, 1);
		expect(grounded.baseKm).toBeCloseTo(column.baseKm + 1);
		expect(grounded.topKm).toBeCloseTo(column.topKm + 1);
	});

	it('moves a tall column down into the slab, no lower than the ground', () => {
		const column = cloudColumn(1);
		const high = groundedColumn(column, 4.5);
		expect(high.topKm).toBe(SLAB_TOP_KM);
		expect(high.baseKm).toBeCloseTo(Math.max(SLAB_TOP_KM - (column.topKm - column.baseKm), 4.5));
	});

	it('keeps a thin high cloud over high ground in the slab, at its depth', () => {
		const sheet = { baseKm: SLAB_TOP_KM - 3, topKm: SLAB_TOP_KM - 1.5 };
		const high = groundedColumn(sheet, 5);
		expect(high.topKm).toBe(SLAB_TOP_KM);
		expect(high.baseKm).toBeCloseTo(SLAB_TOP_KM - 1.5);
	});

	it('keeps the thinnest column at the top of the slab over ground above it', () => {
		const high = groundedColumn(cloudColumn(0.5), SLAB_TOP_KM + 1);
		expect(high.topKm).toBe(SLAB_TOP_KM);
		expect(high.baseKm).toBeCloseTo(SLAB_TOP_KM - 0.6);
	});

	it('counts ground under the datum as the datum', () => {
		expect(groundedColumn(cloudColumn(0.3), -3)).toEqual(cloudColumn(0.3));
	});
});

describe('satelliteColumn', () => {
	it('stands the satellite’s top, above sea level, over the ground', () => {
		// The top stays where the satellite saw it; the guessed base is over the ground.
		const column = satelliteColumn(0.9, 8, 5);
		expect(column.topKm).toBeCloseTo(8, 9);
		expect(column.baseKm).toBeGreaterThanOrEqual(5);
		expect(column).toEqual(groundedColumn(cloudColumnAt(0.9, 3), 5));
		// Over the sea it is the satellite's column.
		expect(satelliteColumn(0.4, 6, -0.1)).toEqual(cloudColumnAt(0.4, 6));
		// A top under the ground puts a low cloud over it.
		expect(satelliteColumn(0.4, 1.5, 4)).toEqual(groundedColumn(cloudColumnAt(0.4, 0), 4));
	});

	it('has a GLSL twin', () => {
		const glsl = runGlsl(CLOUD_SHAPE_GLSL);
		for (const [c, top, ground] of [
			[0.9, 8, 5],
			[0.4, 6, -0.1],
			[0.4, 1.5, 4],
			[0.1, 14, 2]
		]) {
			const want = satelliteColumn(c, top, ground);
			const got = glsl.satelliteColumn(c, top, ground) as number[];
			expect(got).toEqual([want.baseKm, want.topKm].map((v) => expect.closeTo(v, 9)));
		}
	});
});

describe('shadow warp', () => {
	it('is undone by its inverse, and its texel share is its inverse’s rate', () => {
		const a = 0.05;
		for (const g of [0, 0.01, 0.2, 0.7, 1])
			expect(shadowUnwarp(shadowWarp(g, a), a)).toBeCloseTo(g, 12);
		for (const s of [0.01, 0.3, 0.6, 0.95]) {
			const h = 1e-6;
			const rate = (shadowUnwarp(s + h, a) - shadowUnwarp(s - h, a)) / (2 * h);
			expect(shadowTexelShare(s, a)).toBeCloseTo(rate, 5);
		}
		// Under the camera a texel is 1 + 1/a times finer than an even one.
		expect(1 / shadowTexelShare(0, a)).toBeCloseTo(1 + 1 / a, 9);
	});

	it('has GLSL twins', () => {
		const glsl = runGlsl(SHADOW_WARP_GLSL);
		for (const x of [0, 0.3, 0.9]) {
			expect(glsl.shadowWarp(x, 0.05)).toBeCloseTo(shadowWarp(x, 0.05), 12);
			expect(glsl.shadowUnwarp(x, 0.05)).toBeCloseTo(shadowUnwarp(x, 0.05), 12);
			expect(glsl.shadowTexelShare(x, 0.05)).toBeCloseTo(shadowTexelShare(x, 0.05), 12);
		}
	});
});

describe('cloudProfile', () => {
	it('is zero outside the column and positive inside', () => {
		for (const type of [0, 0.5, 1]) {
			expect(cloudProfile(0, type)).toBe(0);
			expect(cloudProfile(1, type)).toBe(0);
			expect(cloudProfile(-0.2, type)).toBe(0);
			expect(cloudProfile(0.5, type)).toBeGreaterThan(0);
		}
	});

	it('keeps a flat layer full higher up than a tower', () => {
		expect(cloudProfile(0.7, cloudType(1))).toBeGreaterThan(cloudProfile(0.7, cloudType(10)));
	});
});

describe('profileMean', () => {
	it('is the mean of the profile over the column', () => {
		for (const type of [0, 0.3, 1]) {
			let sum = 0;
			const n = 20000;
			for (let i = 0; i < n; i++) sum += cloudProfile((i + 0.5) / n, type);
			expect(profileMean(type)).toBeCloseTo(sum / n, 4);
		}
	});
});

/** Mean of `f` over a field uniform on 0 to 1. */
function fieldMean(f: (field: number) => number, n = 20000): number {
	let sum = 0;
	for (let i = 0; i < n; i++) sum += f((i + 0.5) / n);
	return sum / n;
}

/** The standard normal distribution function, by its series (exact to 1e-12 here). */
function exactCdf(z: number): number {
	let term = z;
	let sum = z;
	for (let k = 1; k < 200; k++) {
		term *= (-z * z) / (2 * k);
		sum += term / (2 * k + 1);
	}
	return 0.5 + sum / Math.sqrt(2 * Math.PI);
}

describe('formKinds', () => {
	it('sums to one and tells a deck, a tower and thin high cloud apart', () => {
		const cases: [number, number, number, number][] = [
			[0.8, 2.5, 1.2, 0],
			[0.9, 13, 1, 1],
			[0.2, 11, 9.5, 2]
		];
		for (const [c, top, base, kind] of cases) {
			const k = formKinds(c, top, base);
			expect(k[0] + k[1] + k[2]).toBeCloseTo(1, 12);
			expect(Math.max(...k)).toBe(k[kind]);
		}
	});

	it('gives each form its own look', () => {
		const deck = cloudForm(0.8, 2.5, 1.2);
		const tower = cloudForm(0.9, 13, 1);
		const wisp = cloudForm(0.2, 11, 9.5);
		expect(wisp.wisp).toBeGreaterThan(deck.wisp);
		expect(wisp.opacity).toBeLessThan(deck.opacity);
		expect(tower.flatTop).toBeLessThan(deck.flatTop);
		const depth = (f: typeof deck) => f.slab[1] - f.slab[0];
		expect(depth(tower)).toBeGreaterThan(depth(deck));
		expect(deck.slab).toEqual([1.5, 2.5]);
		expect(cloudForm(1, 13, 1).slab).toEqual([1, 13]);
	});
});

describe('coverMask', () => {
	it('keeps the cover as its mean over a uniform field, with any rim', () => {
		for (const cover of [0, 0.03, 0.2, 0.5, 0.8, 0.99, 1]) {
			for (const edge of [0, 0.3, 1]) {
				expect(fieldMean((x) => coverMask(x, cover, edge))).toBeCloseTo(cover, 3);
			}
		}
	});
});

describe('elementOpacity', () => {
	it('keeps the opacity of the texel as its mean, resolved or not', () => {
		for (const c of [0.05, 0.4, 0.7, 1]) {
			for (const formOpacity of [0.5, 0.95]) {
				for (const resolve of [0, 0.4, 1]) {
					const mean = fieldMean((x) => elementOpacity(c, formOpacity, x, 0.6, resolve));
					expect(mean).toBeCloseTo(0.97 * c, 3);
				}
			}
		}
	});

	it('breaks a thin texel into opaque elements and clear gaps', () => {
		const values = [0.05, 0.5, 0.95].map((x) => elementOpacity(0.4, 0.95, x, 0.3, 1));
		expect(values[0]).toBe(0);
		expect(values[2]).toBeCloseTo(0.95);
		expect(elementCover(0.4, 0.95)).toBeCloseTo((0.97 * 0.4) / 0.95);
	});

	it('takes the opacity of the texel where it is opaquer than the form', () => {
		expect(elementCover(1, 0.5)).toBeCloseTo(1);
		expect(elementOpacity(1, 0.5, 0.01, 0.6, 1)).toBeCloseTo(0.97);
	});
});

describe('erodedField', () => {
	it('keeps the cover while the shift stays inside the field', () => {
		for (const cover of [0.1, 0.5, 0.9]) {
			// Every shift over every field: the shift is independent of the field.
			const n = 400;
			let sum = 0;
			for (let j = 0; j < n; j++) {
				const shift = 0.4 * Math.sin((2 * Math.PI * (j + 0.5)) / n);
				for (let i = 0; i < n; i++)
					sum += coverMask(erodedField((i + 0.5) / n, cover, shift), cover, 0);
			}
			expect(sum / (n * n)).toBeCloseTo(cover, 2);
		}
	});

	it('leaves a full or an empty cover alone', () => {
		expect(erodedField(0.3, 1, 0.5)).toBe(0.3);
		expect(erodedField(0.3, 0, -0.5)).toBe(0.3);
	});
});

describe('elementTopShare', () => {
	it('domes from the rim to the core', () => {
		expect(elementTopShare(0.4, 0.95, 0.1, 0.3, 1)).toBeCloseTo(0.3);
		expect(elementTopShare(0.4, 0.95, 1, 0.3, 1)).toBeCloseTo(1);
		expect(elementTopShare(0.4, 0.95, 0.8, 0.3, 0)).toBe(1);
	});

	it('follows the relief as it is under a dense cover, with no flat plateau', () => {
		const at = (field: number) => elementTopShare(1, 0.95, field, 0.3, 1);
		expect(at(0.5) - at(0.25)).toBeCloseTo(at(0.75) - at(0.5), 6);
		expect(at(0.9)).toBeLessThan(at(1));
	});
});

describe('depthLift', () => {
	it('leaves the cloud to the ridges low down and clears them in orbit', () => {
		expect(depthLift(25)).toBe(0);
		expect(depthLift(400)).toBe(1);
		expect(depthLift(156)).toBeGreaterThan(0.2);
	});
});

describe('elementResolve', () => {
	it('draws the elements of decks, sheets and storms in from where the middle octave starts', () => {
		expect(elementResolve(0.6, 1, 3)).toBe(0);
		expect(elementResolve(0.25, 1, 3)).toBe(1);
		const mid = elementResolve(0.4, 1, 3);
		expect(mid).toBeGreaterThan(0.2);
		expect(mid).toBeLessThan(0.8);
		expect(elementResolve(0.6, 0.4, 1)).toBe(0);
		expect(elementResolve(0.6, 0.4, 10)).toBe(0);
	});

	it('draws broken cumulus in over a zoom of 4 times', () => {
		expect(elementResolve(1.25, 0.4, 3)).toBe(0);
		expect(elementResolve(0.25, 0.4, 3)).toBe(1);
		for (let foot = 1.2; foot > 0.3; foot /= 1.1)
			expect(elementResolve(foot / 1.1, 0.4, 3) - elementResolve(foot, 0.4, 3)).toBeLessThan(0.11);
	});
});

describe('footEdge', () => {
	it('softens the rims where a sample spans more than they do', () => {
		expect(footEdge(0.1, 10)).toBe(1);
		expect(footEdge(0.1, 0.01)).toBeCloseTo(0.1);
	});
});

describe('elementDepth', () => {
	it('keeps the relief of the tops within a few km', () => {
		expect(elementDepth(2, 0.5)).toBeCloseTo(1);
		expect(elementDepth(14, 0.2)).toBeCloseTo(14 - 0.8 * 3);
		expect(elementDepth(14, 1)).toBe(14);
	});
});

describe('elementExtinction', () => {
	it('gives the column its opacity', () => {
		for (const opacity of [0.2, 0.6, 0.95]) {
			for (const type of [0, 1]) {
				const depth = 3;
				const n = 4000;
				let tau = 0;
				for (let i = 0; i < n; i++)
					tau += (elementExtinction(opacity, (i + 0.5) / n, type, depth) * depth) / n;
				expect(1 - Math.exp(-tau)).toBeCloseTo(opacity, 3);
			}
		}
		expect(elementExtinction(0, 0.5, 0, 1)).toBeCloseTo(0, 12);
	});
});

describe('octaveWeight', () => {
	it('fades an octave in as a texel shrinks under its features', () => {
		expect(octaveWeight(10, 24)).toBe(0);
		expect(octaveWeight(0.5, 24)).toBe(1);
		expect(octaveWeight(1, 24)).toBeGreaterThan(0);
		expect(octaveWeight(1, 24)).toBeLessThan(1);
	});
});

/** A seeded uniform on 0 to 1. */
function uniforms(seed: number): () => number {
	let x = seed;
	return () => {
		x = (Math.imul(x, 1664525) + 1013904223) >>> 0;
		return (x + 0.5) / 4294967296;
	};
}

/** A seeded standard normal. */
function normals(seed: number): () => number {
	const u = uniforms(seed);
	return () => Math.sqrt(-2 * Math.log(u())) * Math.cos(2 * Math.PI * u());
}

describe('cover field', () => {
	it('is uniform for independent octave scores, any weights and any wisp share', () => {
		const z = normals(7);
		for (const weights of [
			[1, 0, 0],
			[1, 0.6, 0.35],
			[0.4, 0.7, 0.1]
		]) {
			for (const wisp of [0, 0.3, 0.5, 1]) {
				const n = 40000;
				const under = [0.1, 0.5, 0.9].map(() => 0);
				for (let i = 0; i < n; i++) {
					const plain = octaveScore([z(), z(), z(), z()], weights);
					const streak = octaveScore([z(), z(), z(), z()], weights);
					const field = coverField(plain, streak, wisp);
					[0.1, 0.5, 0.9].forEach((t, k) => (under[k] += field < t ? 1 : 0));
				}
				[0.1, 0.5, 0.9].forEach((t, k) => expect(Math.abs(under[k] / n - t)).toBeLessThan(0.01));
			}
		}
	});

	it('changes at the rate of its fields where the wisp share changes', () => {
		// Smooth stand-ins for the octaves' scores at a body-centred place, with features of a few km.
		const score = (q: number[]) =>
			Math.sin(q[0] / 0.7 + 1.3 * Math.sin(q[2] / 1.1)) + Math.cos(q[2] / 0.9 - q[1] / 1.7);
		// East along the equator at the datum; the wisp share rises from 0 to 1 over 10 km.
		const at = (x: number) => {
			const q = [R * Math.cos(x / R), 0, R * Math.sin(x / R)];
			const wisp = Math.min(Math.max((x - 1000) / 10, 0), 1);
			return coverField(score(q) / Math.SQRT2, score(streakPlace(q, [0, 0, 1])) / Math.SQRT2, wisp);
		};
		const steepest = (from: number, to: number) => {
			let most = 0;
			for (let x = from; x < to; x += 0.005)
				most = Math.max(most, Math.abs(at(x + 0.005) - at(x)) / 0.005);
			return most;
		};
		const plainOnly = steepest(980, 1000);
		const across = steepest(1000, 1010);
		expect(across).toBeLessThan(1.5 * plainOnly);
	});
});

describe('columns', () => {
	const forms: [string, number, number][] = [
		['deck', 2.5, 1.2],
		['tower', 13, 1],
		['wisp', 11, 9.5]
	];

	/** Vertical opacity of the column through an element at field `field`. */
	function columnOpacity(c: number, top: number, base: number, field: number, resolve: number) {
		const form = cloudForm(c, top, base);
		const [lo, hi] = form.slab;
		const n = 200;
		let tau = 0;
		for (let i = 0; i < n; i++) {
			const h = lo + ((hi - lo) * (i + 0.5)) / n;
			tau += (columnOptics(c, form, field, field, resolve, h).sigma * (hi - lo)) / n;
		}
		return 1 - Math.exp(-tau);
	}

	it('each have the opacity of their element', () => {
		for (const [, top, base] of forms) {
			for (const field of [0.1, 0.6, 0.95]) {
				const form = cloudForm(0.5, top, base);
				const want = elementOpacity(0.5, form.opacity, field, form.edge, 1);
				expect(columnOpacity(0.5, top, base, field, 1)).toBeCloseTo(want, 2);
			}
		}
	});

	it('keep the opacity of the texel as their mean, eroded, resolved or not', () => {
		// Quantiles of the detail's shift: zero mean, the spread of the real one (0.09).
		const reach = 0.22;
		const shifts = Array.from({ length: 16 }, (_, i) => {
			const p = (i + 0.5) / 16;
			return p < 0.5 ? reach * (Math.sqrt(2 * p) - 1) : reach * (1 - Math.sqrt(2 * (1 - p)));
		});
		for (const [name, top, base] of forms) {
			for (const c of [0.2, 0.5, 0.8]) {
				const form = cloudForm(c, top, base);
				const cover = elementCover(c, form.opacity);
				for (const resolve of [0.5, 1]) {
					const n = 300;
					let sum = 0;
					for (let i = 0; i < n; i++) {
						for (const shift of shifts) {
							const field = erodedField((i + 0.5) / n, cover, form.erosion * shift);
							sum += columnOpacity(c, top, base, field, resolve);
						}
					}
					const mean = sum / (n * shifts.length);
					expect(Math.abs(mean / (0.97 * c) - 1), `${name} ${c} ${resolve}`).toBeLessThan(0.01);
				}
			}
		}
	});

	it('keep the opacity of the texel under a dense cover, its mass and elements together', () => {
		/** Mean vertical opacity over a uniform field of the column, the mass under the elements included. */
		function meanOpacity(c: number, top: number, base: number, resolve: number) {
			const form = cloudForm(c, top, base);
			const [lo, hi] = form.slab;
			const split = denseSplit(c, form.opacity, lo, hi);
			let mass = 0;
			const dm = (split.massTopKm - lo) / 400;
			for (let j = 0; j < 400; j++)
				mass += massOptics(c, lo, hi, split.massTopKm, lo + (j + 0.5) * dm)[0] * dm;
			const elements = {
				...form,
				opacity: split.formOpacity,
				slab: [split.massTopKm, hi] as [number, number]
			};
			const n = 400;
			const steps = 200;
			const dh = (hi - split.massTopKm) / steps;
			let through = 0;
			for (let i = 0; i < n; i++) {
				const field = (i + 0.5) / n;
				let tau = mass;
				for (let j = 0; j < steps; j++) {
					const h = split.massTopKm + (j + 0.5) * dh;
					tau += columnOptics(split.coverage, elements, field, field, resolve, h).sigma * dh;
				}
				through += Math.exp(-tau);
			}
			return 1 - through / n;
		}
		for (const [name, top, base] of [
			['deck', 3, 1],
			['deep deck', 7, 1],
			['tower', 13, 1]
		] as [string, number, number][]) {
			for (const c of [0.05, 0.3, 0.6, 0.7, 0.8, 0.9, 0.95, 1]) {
				for (const resolve of [0, 1]) {
					const got = meanOpacity(c, top, base, resolve);
					expect(Math.abs(got / (0.97 * c) - 1), `${name} ${c} ${resolve}`).toBeLessThan(0.015);
				}
			}
		}
	});
});

describe('normalCdf', () => {
	it('is the normal distribution to 2e-4', () => {
		for (let z = -4; z <= 4; z += 0.05)
			expect(Math.abs(normalCdf(z) - exactCdf(z))).toBeLessThan(2e-4);
	});
});

describe('march steps', () => {
	/** Steps that a march takes over a span. */
	function count(startKm: number, spanKm: number, steps: number): number {
		let n = 0;
		for (let km = startKm; km < startKm + spanKm - 1e-6; n++)
			km += marchStep(km, spanKm / steps, steps);
		return n;
	}

	it('are even from outside the slab, short at a camera inside it', () => {
		expect(count(400, 20, 64)).toBe(64);
		expect(marchStep(0, 400 / 64, 64)).toBeLessThan(0.05);
		expect(marchStep(300, 400 / 64, 64)).toBe(400 / 64);
	});

	it('reach the end of the longest ray inside their limit', () => {
		// Level at the slab's top, over the horizon and out again.
		const longest = 2 * Math.sqrt((R + 15) ** 2 - R ** 2);
		for (const steps of [48, 64])
			for (const span of [10, 200, 600, longest])
				expect(count(0, span, steps), `${steps} ${span}`).toBeLessThanOrEqual(STEP_LIMIT * steps);
	});
});

describe('sphereHits', () => {
	it('finds the roots of a ray through the centre', () => {
		const hits = sphereHits([R + 400, 0, 0], [-1, 0, 0], 400, R, 10);
		expect(hits?.[0]).toBeCloseTo(390, 6);
		expect(hits?.[1]).toBeCloseTo(390 + 2 * (R + 10), 6);
	});

	it('misses a sphere the ray passes over', () => {
		const { o, d } = ray(400, 0);
		expect(sphereHits(o, d, 400, R, 10)).toBeNull();
	});

	it('keeps metres for a camera just over the sphere', () => {
		const hits = sphereHits([R + 0.002, 0, 0], [-1, 0, 0], 0.002, R, 0);
		expect(hits?.[0]).toBeCloseTo(0.002, 9);
	});
});

describe('slabSpan', () => {
	it('crosses the slab straight down', () => {
		const span = slabSpan([R + 400, 0, 0], [-1, 0, 0], 400, R, 1, 10);
		expect(span?.[0]).toBeCloseTo(390, 6);
		expect(span?.[1]).toBeCloseTo(399, 6);
	});

	it('runs long at the limb over the base', () => {
		// Tangent to the sphere 5 km up: it misses the base, so the span is the top's chord.
		const tangent = Math.acos((R + 5) / (R + 400));
		const { o, d } = ray(400, tangent);
		const span = slabSpan(o, d, 400, R, 1, 10);
		const halfChord = Math.sqrt((R + 10) ** 2 - (R + 5) ** 2);
		expect(span![1] - span![0]).toBeCloseTo(2 * halfChord, 3);
	});

	it('starts at the camera inside the slab and ends at the base below', () => {
		const span = slabSpan([R + 5, 0, 0], [-1, 0, 0], 5, R, 1, 10);
		expect(span).toEqual([0, expect.closeTo(4, 6)]);
	});

	it('starts at the base above a camera on the ground', () => {
		const span = slabSpan([R + 0.01, 0, 0], [1, 0, 0], 0.01, R, 1, 10);
		expect(span?.[0]).toBeCloseTo(0.99, 6);
		expect(span?.[1]).toBeCloseTo(9.99, 6);
	});

	it('has none for a ray down to the ground from under the base', () => {
		expect(slabSpan([R + 0.5, 0, 0], [-1, 0, 0], 0.5, R, 1, 10)).toBeNull();
	});

	it('has none for a ray that misses the slab', () => {
		const { o, d } = ray(400, -0.1);
		expect(slabSpan(o, d, 400, R, 1, 10)).toBeNull();
	});
});

describe('volume share', () => {
	const projScale = 1080 / (2 * Math.tan((25 * Math.PI) / 180));

	it('is nothing for a whole disc and whole near the ground', () => {
		expect(volumeShare(horizonReliefPx(3 * R, R, projScale))).toBe(0);
		expect(volumeShare(horizonReliefPx(400, R, projScale))).toBe(1);
		expect(volumeShare(horizonReliefPx(0, R, projScale))).toBe(1);
	});

	it('grows as the camera comes down', () => {
		let last = -1;
		for (const alt of [5000, 3000, 2000, 1500, 1000, 700, 400]) {
			const share = volumeShare(horizonReliefPx(alt, R, projScale));
			expect(share).toBeGreaterThanOrEqual(last);
			last = share;
		}
	});
});

describe('marchReach', () => {
	it('keeps the plan near the ground and takes its reach from altitude', () => {
		expect(marchReach(1.5, 11.5)).toBe(1);
		expect(marchReach(1.5, REACH_FROM_KM)).toBe(1);
		expect(marchReach(1.5, REACH_FULL_KM)).toBe(1.5);
		expect(marchReach(1.5, 600)).toBe(1.5);
		expect(marchReach(1, 300)).toBe(1);
	});

	it('grows with altitude in a few steps', () => {
		const seen = new Set<number>();
		let last = 1;
		for (let alt = REACH_FROM_KM; alt <= REACH_FULL_KM; alt += 0.25) {
			const k = marchReach(1.5, alt);
			expect(k).toBeGreaterThanOrEqual(last);
			last = k;
			seen.add(k);
		}
		expect(seen.size).toBeLessThanOrEqual(9);
	});
});

describe('crossFade', () => {
	const shell = [0.3, 0.3, 0.3, 0.5];
	const volume = [0.6, 0.5, 0.4, 0.8];

	it('is the flat shell alone at share 0 and the volume alone at 1', () => {
		expect(crossFade(shell, volume, 0)).toEqual(shell);
		expect(crossFade(shell, volume, 1)).toEqual(volume);
	});

	it('mixes opacity linearly, so the same cloud in both keeps its opacity', () => {
		for (const s of [0.25, 0.5, 0.75]) {
			expect(crossFade(shell, shell, s)[3]).toBeCloseTo(shell[3]);
			expect(crossFade(shell, volume, s)[3]).toBeCloseTo(0.5 + 0.3 * s);
		}
	});
});

describe('weatherHalfAngle', () => {
	it('reaches past the horizon of the slab top', () => {
		for (const alt of [0, 100, 400, 2000]) {
			const angle = weatherHalfAngle(alt, R);
			const horizon = Math.acos(R / (R + alt)) + Math.acos(R / (R + 13));
			expect(angle).toBeGreaterThan(horizon);
			expect(Math.tan(angle)).toBeLessThan(3);
		}
	});
});

describe('GLSL twins', () => {
	const glsl = runGlsl(CLOUD_SHAPE_GLSL);
	const fade = runGlsl(CROSS_FADE_GLSL);
	const grid = [0, 0.05, 0.2, 0.35, 0.5, 0.7, 0.9, 1];

	it('builds every constant into the GLSL', () => {
		for (const [name, value] of Object.entries(SHAPE_CONSTANTS)) {
			expect(CLOUD_SHAPE_GLSL, name).toContain(glslFloat(value));
		}
		for (const [name, value] of Object.entries(FORM_CONSTANTS)) {
			expect(CLOUD_SHAPE_GLSL, name).toContain(glslVec3(value));
		}
	});

	it('gives the same columns', () => {
		for (const c of grid) {
			const { baseKm, topKm } = cloudColumn(c);
			const [base, top] = glsl.cloudColumn(c) as number[];
			expect(base).toBeCloseTo(baseKm, 9);
			expect(top).toBeCloseTo(topKm, 9);
			for (const ground of [-2, 0, 1.5, 9, 14.7, 20]) {
				const want = groundedColumn({ baseKm, topKm }, ground);
				const got = glsl.groundedColumn([base, top], ground) as number[];
				expect(got[0]).toBeCloseTo(want.baseKm, 9);
				expect(got[1]).toBeCloseTo(want.topKm, 9);
			}
		}
	});

	it('gives the same columns from a top', () => {
		for (const c of grid) {
			for (const top of [-1, 0.8, 1.5, 4, 9.3, 14.9]) {
				const want = cloudColumnAt(c, top);
				const got = glsl.cloudColumnAt(c, top) as number[];
				expect(glsl.cloudBase(top, c)).toBeCloseTo(cloudBase(top, c), 9);
				expect(got[0]).toBeCloseTo(want.baseKm, 9);
				expect(got[1]).toBeCloseTo(want.topKm, 9);
			}
		}
	});

	it('gives the same profile and form', () => {
		for (const depth of [0.6, 2, 5, 11]) {
			const type = cloudType(depth);
			expect(glsl.cloudType(depth)).toBeCloseTo(type, 9);
			for (const h of grid)
				expect(glsl.cloudProfile(h, type)).toBeCloseTo(cloudProfile(h, type), 9);
		}
		for (const type of grid) expect(glsl.profileMean(type)).toBeCloseTo(profileMean(type), 9);
		for (const c of grid) {
			for (const [top, base] of [
				[2.5, 1.2],
				[13, 1],
				[11, 9.5],
				[8, 6.6]
			]) {
				const want = formKinds(c, top, base);
				const got = glsl.formKinds(c, top, base) as number[];
				got.forEach((v, i) => expect(v).toBeCloseTo(want[i], 9));
			}
		}
	});

	it('gives the same elements', () => {
		for (const c of grid) {
			for (const formOpacity of [0.5, 0.95]) {
				expect(glsl.elementCover(c, formOpacity)).toBeCloseTo(elementCover(c, formOpacity), 9);
				for (const field of grid) {
					for (const resolve of [0, 0.5, 1]) {
						expect(glsl.elementOpacity(c, formOpacity, field, 0.6, resolve)).toBeCloseTo(
							elementOpacity(c, formOpacity, field, 0.6, resolve),
							9
						);
						expect(glsl.elementTopShare(c, formOpacity, field, 0.3, resolve)).toBeCloseTo(
							elementTopShare(c, formOpacity, field, 0.3, resolve),
							9
						);
					}
					expect(glsl.coverMask(field, c, 0)).toBe(coverMask(field, c, 0));
					expect(glsl.erodedField(field, c, 0.2)).toBeCloseTo(erodedField(field, c, 0.2), 9);
					expect(glsl.elementDepth(c * 14, field)).toBeCloseTo(elementDepth(c * 14, field), 9);
					expect(glsl.elementExtinction(field, c, 0.4, 2.5)).toBeCloseTo(
						elementExtinction(field, c, 0.4, 2.5),
						9
					);
				}
			}
		}
		for (const foot of [0.01, 0.2, 0.5, 1.2, 3]) {
			expect(glsl.octaveWeight(foot, 6)).toBeCloseTo(octaveWeight(foot, 6), 9);
			for (const c of grid)
				for (const depth of [1, 1.5, 3, 5, 10])
					expect(glsl.elementResolve(foot, c, depth)).toBeCloseTo(
						elementResolve(foot, c, depth),
						9
					);
			expect(glsl.footEdge(0.15, foot)).toBeCloseTo(footEdge(0.15, foot), 9);
		}
		for (const cover of [0.5, 0.75, 0.9, 1])
			expect(glsl.denseShare(cover)).toBeCloseTo(denseShare(cover), 9);
		for (const z of [-3, -0.4, 0, 1.7]) expect(glsl.normalCdf(z)).toBeCloseTo(normalCdf(z), 9);
	});

	it('gives the same steps', () => {
		for (const km of [0, 3, 80, 500])
			expect(glsl.marchStep(km, 6, 64)).toBeCloseTo(marchStep(km, 6, 64), 9);
	});

	it('gives the same form and field', () => {
		for (const c of grid) {
			for (const [top, base] of [
				[2.5, 1.2],
				[13, 1],
				[11, 9.5],
				[8, 6.6]
			]) {
				const want = cloudForm(c, top, base);
				const kinds = glsl.formKinds(c, top, base);
				const slab = glsl.formSlab(c, [base, top], kinds) as number[];
				const look = glsl.formLook(kinds) as number[];
				const octaves = glsl.formOctaves(kinds) as number[];
				slab.forEach((v, i) => expect(v).toBeCloseTo(want.slab[i], 9));
				[want.opacity, want.edge, want.flatTop, want.erosion].forEach((v, i) =>
					expect(look[i]).toBeCloseTo(v, 9)
				);
				octaves.forEach((v, i) => expect(v).toBeCloseTo(want.octaves[i], 9));
				expect((kinds as number[])[2]).toBeCloseTo(want.wisp, 9);
				for (const field of [0.1, 0.7]) {
					for (const h of [base + 0.05, (base + top) / 2, top - 0.05]) {
						const optics = columnOptics(c, want, field, field, 0.6, h);
						expect(glsl.columnOptics(c, look, field, field, 0.6, h, slab)).toEqual(
							[optics.sigma, optics.tau, optics.above].map((v) => expect.closeTo(v, 9))
						);
					}
				}
			}
		}
		const scores = [0.3, -1.2, 0.8, 2.1];
		for (const weights of [
			[1, 0.6, 0.35],
			[0.4, 0, 0]
		]) {
			expect(glsl.octaveScore(scores, weights)).toBeCloseTo(octaveScore(scores, weights), 6);
		}
		for (const wisp of [0, 0.4, 1])
			expect(glsl.coverField(0.7, -0.4, wisp)).toBeCloseTo(coverField(0.7, -0.4, wisp), 9);
	});

	it('gives the same noise values', () => {
		const noise = runGlsl(NOISE_VALUE_GLSL);
		for (const n of [
			[0.2, 0.5, 0.1, 0.9],
			[1, 0, 1, 0],
			[0.6, 0.6, 0.6, 1]
		]) {
			expect(noise.cloudValue(n)).toBeCloseTo(cloudValue(n[0], n[1], n[2], n[3]), 9);
			expect(noise.detailValue(n)).toBeCloseTo(detailValue(n[0], n[1], n[2]), 9);
		}
	});

	it('gives the same cross-fade', () => {
		const shell = [0.3, 0.2, 0.1, 0.5];
		const volume = [0.6, 0.5, 0.4, 0.8];
		for (const s of [-0.5, 0, 0.3, 1, 2]) {
			const want = crossFade(shell, volume, s);
			const got = fade.crossFade(shell, volume, s) as number[];
			got.forEach((v, i) => expect(v).toBeCloseTo(want[i], 9));
		}
	});
});

describe('weather model columns', () => {
	const glsl = runGlsl(CLOUD_SHAPE_GLSL);
	const heights = { baseKm: 0.6, lowerTopKm: 2.2, upperBaseKm: 7.5, ceilingKm: 12 };
	const m = [heights.baseKm, heights.lowerTopKm, heights.upperBaseKm, heights.ceilingKm];

	it('gives the share of the profile above a height', () => {
		for (const type of [0, 0.4, 1]) {
			for (const h of [0, 0.01, 0.05, 0.2, 0.5, 0.8, 0.95, 1]) {
				const n = 4000;
				let sum = 0;
				for (let i = 0; i < n; i++) {
					const x = h + ((i + 0.5) / n) * (1 - h);
					sum += (cloudProfile(x, type) * (1 - h)) / n;
				}
				expect(profileAbove(h, type)).toBeCloseTo(sum / profileMean(type), 4);
				expect(glsl.profileAbove(h, type)).toBeCloseTo(profileAbove(h, type), 9);
			}
		}
	});

	it('makes towers of the convective share, away from the wisps', () => {
		const [deck, tower, wisp] = modelKinds(0.9, 8, 1, 0.7);
		expect(wisp).toBe(0);
		expect(tower).toBeCloseTo(0.7, 9);
		expect(deck + tower + wisp).toBeCloseTo(1, 9);
		expect(modelKinds(0.1, 11, 9, 1)[1]).toBeLessThan(0.3);
		for (const args of [
			[0.9, 8, 1, 0.7],
			[0.1, 11, 9, 1],
			[0.5, 6, 4, 0.2]
		])
			expect(glsl.modelKinds(...args)).toEqual(
				modelKinds(args[0], args[1], args[2], args[3]).map((v) => expect.closeTo(v, 9))
			);
	});

	it('puts the satellite’s top between four steps over the base and the ceiling', () => {
		const step = 20 / 255;
		expect(modelColumn(heights, 5, 0.5, step)).toEqual({ baseKm: 0.6, topKm: 5 });
		expect(modelColumn(heights, 14, 0, step).topKm).toBe(12);
		expect(modelColumn(heights, 0, 0, step).topKm).toBeCloseTo(0.6 + 4 * step, 9);
		for (const [top, ground] of [
			[5, 0.5],
			[14, 0],
			[0, -0.2],
			[8, 5]
		]) {
			const want = modelColumn(heights, top, ground, step);
			const got = glsl.modelColumn(m, top, ground, step) as number[];
			expect(got[0]).toBeCloseTo(want.baseKm, 6);
			expect(got[1]).toBeCloseTo(want.topKm, 6);
		}
	});

	it('takes every height above sea level, the base on the ground', () => {
		// A plateau 5 km high, cloud 3 km over it: the satellite's top is 8 km.
		const plateau = { baseKm: 5, lowerTopKm: 6, upperBaseKm: 7.5, ceilingKm: 12 };
		expect(modelColumn(plateau, 8, 5, 20 / 255)).toEqual({ baseKm: 5, topKm: 8 });
		// The renderer's ground over the model's base: the base goes onto it.
		expect(modelColumn(heights, 5, 1.5, 20 / 255)).toEqual({ baseKm: 1.5, topKm: 5 });
	});

	it('keeps the air between two layers clear, and fades the upper in with the top', () => {
		const share = 0.7;
		const column = { baseKm: 0.6, topKm: 11 };
		expect(cloudLayer(1.5, column, 2.2, 7.5, share)).toEqual({
			baseKm: 0.6,
			topKm: 2.2,
			share,
			upper: 0
		});
		expect(cloudLayer(5, column, 2.2, 7.5, share)).toBeNull();
		expect(cloudLayer(9, column, 2.2, 7.5, share)).toEqual({
			baseKm: 7.5,
			topKm: 11,
			share: expect.closeTo(0.3, 9),
			upper: 1
		});
		// A top under the upper base: one layer, with all the depth.
		const low = cloudLayer(1.5, { baseKm: 0.6, topKm: 5 }, 2.2, 7.5, share);
		expect(low?.share).toBe(1);
		// The upper layer's share grows from 0 as the top rises over its base.
		let last = 0;
		for (let top = 7.5; top <= 9.5; top += 0.05) {
			const upper = cloudLayer(top - 0.01, { baseKm: 0.6, topKm: top }, 2.2, 7.5, share);
			const s = upper && upper.upper > 0 ? upper.share : 0;
			expect(Math.abs(s - last)).toBeLessThan(0.03);
			last = s;
		}
		// No gap makes one layer.
		expect(cloudLayer(5, column, 5, 5, share)).toEqual({ ...column, share: 1, upper: 0 });
		for (const h of [1.5, 5, 9]) {
			const want = cloudLayer(h, column, 2.2, 7.5, share);
			const got = glsl.cloudLayer(h, [column.baseKm, column.topKm], 2.2, 7.5, share) as number[];
			if (!want) expect(got[2]).toBe(0);
			else
				expect(got).toEqual(
					[want.baseKm, want.topKm, want.share, want.upper].map((v) => expect.closeTo(v, 9))
				);
		}
	});

	it('parts the two layers smoothly as the gap between them opens', () => {
		// A filtered gap between 0 and LAYER_GAP_KM is the edge of a region of two
		// layers: a jump in the depth per km there would stand as a cliff.
		const column = { baseKm: 0.6, topKm: 11 };
		const layer = (gap: number, h: number) => cloudLayer(h, column, 4 - gap / 2, 4 + gap / 2, 0.7);
		// Each layer's depth per km, where a height is in it at both gaps.
		const perKm = (gap: number, h: number) => {
			const l = layer(gap, h);
			return l ? [l.upper > 0 ? 1 : 0, l.share / (l.topKm - l.baseKm)] : [-1, 0];
		};
		for (const h of [1.5, 6, 9, 10.99]) {
			for (let gap = 0.002; gap <= 2.5; gap += 0.002) {
				const [a, b] = [perKm(gap - 0.002, h), perKm(gap, h)];
				if (a[0] === b[0]) expect(Math.abs(b[1] - a[1]), `${h} ${gap}`).toBeLessThan(0.005);
			}
		}
		// The gap opens down from the top: the upper layer grows from nothing.
		let last = [column.topKm, column.topKm];
		for (let gap = 0.002; gap <= 2.5; gap += 0.002) {
			const up = layer(gap, 10.99);
			const edges = [layer(gap, 1.5)?.topKm ?? 0, up && up.upper > 0 ? up.baseKm : column.topKm];
			for (let i = 0; i < 2; i++) expect(Math.abs(edges[i] - last[i]), `${gap}`).toBeLessThan(0.05);
			last = edges;
		}
		expect(layer(0.001, 10.99)?.upper ?? 0).toBe(0);
		for (const gap of [0.05, 0.3, 0.6, 0.75, 0.9])
			for (const h of [1.5, 4.1, 9, 10.95]) {
				const want = layer(gap, h);
				const got = glsl.cloudLayer(
					h,
					[column.baseKm, column.topKm],
					4 - gap / 2,
					4 + gap / 2,
					0.7
				) as number[];
				if (!want) expect(got[2]).toBe(0);
				else
					expect(got).toEqual(
						[want.baseKm, want.topKm, want.share, want.upper].map((v) => expect.closeTo(v, 6))
					);
			}
	});

	it('lets through what the column does for any gap, its layers apart', () => {
		// The upper layer's field is offset from the lower's, so their elements fall
		// independently: the column lets through the product of the layers' means.
		for (const top of [5, 8, 11]) {
			const column = { baseKm: 0.6, topKm: top };
			for (const c of [0.2, 0.5, 0.8, 1]) {
				for (let gap = 0; gap <= 3; gap += 0.01) {
					const lower = cloudLayer(1, column, 4 - gap / 2, 4 + gap / 2, 0.7)!;
					const upper = cloudLayer(top - 1e-3, column, 4 - gap / 2, 4 + gap / 2, 0.7);
					const parts = upper && upper.upper > 0 ? [lower, upper] : [lower];
					const through = parts.reduce((t, l) => t * (1 - 0.97 * layerOpacity(c, l.share)), 1);
					expect(1 - through, `${top} ${c} ${gap}`).toBeCloseTo(0.97 * c, 9);
				}
			}
		}
	});

	it('splits the column’s opacity so the two layers let through what it does', () => {
		for (const c of [0.1, 0.5, 0.95, 1]) {
			for (const s of [0, 0.3, 0.8, 1]) {
				const through = (1 - 0.97 * layerOpacity(c, s)) * (1 - 0.97 * layerOpacity(c, 1 - s));
				expect(through).toBeCloseTo(1 - 0.97 * c, 9);
				expect(glsl.layerOpacity(c, s)).toBeCloseTo(layerOpacity(c, s), 9);
			}
		}
	});

	it('gives the lower layer its share of the depth by cover and density', () => {
		// Smooth as the gap closes: the filtered gap of the edge of a region of two layers.
		for (let gap = 0.01; gap <= 1; gap += 0.01) {
			const at = (g: number) =>
				lowerShare({ ...heights, upperBaseKm: heights.lowerTopKm + g }, [0.5, 0.5, 0.5]);
			expect(Math.abs(at(gap) - at(gap - 0.01))).toBeLessThan(0.01);
		}
		// Water cloud below and thin ice above: most of the depth is low.
		expect(lowerShare(heights, [0.8, 0, 0.8])).toBeGreaterThan(0.8);
		expect(lowerShare(heights, [0, 0, 0.8])).toBe(0);
		for (const covers of [
			[0.8, 0, 0.8],
			[0.2, 0.5, 0.9],
			[0, 0, 0]
		])
			expect(glsl.lowerShare(m, covers)).toBeCloseTo(lowerShare(heights, covers), 9);
	});

	it('gathers a dense cover’s elements under its top, each part with its share of the depth', () => {
		expect(denseSplit(0.4, 0.85, 1, 9)).toEqual({ massTopKm: 1, coverage: 0.4, formOpacity: 0.85 });
		const dense = denseSplit(1, 0.85, 1, 9);
		expect(dense.massTopKm).toBeCloseTo(9 - SHAPE_CONSTANTS.DENSE_DEPTH_KM, 9);
		expect(dense.coverage).toBeCloseTo(layerOpacity(1, SHAPE_CONSTANTS.DENSE_DEPTH_KM / 8), 9);
		// The elements keep the cover of the whole column.
		for (const c of [0.6, 0.8, 0.95]) {
			const split = denseSplit(c, 0.85, 1, 9);
			expect(elementCover(split.coverage, split.formOpacity)).toBeCloseTo(elementCover(c, 0.85), 9);
		}
		// A column shallower than that keeps its base.
		expect(denseSplit(1, 0.85, 1, 2).massTopKm).toBe(1);
		for (const c of [0.5, 0.8, 0.95, 1])
			for (const [base, top] of [
				[1, 9],
				[1, 2]
			]) {
				const want = denseSplit(c, 0.85, base, top);
				expect(glsl.denseSplit(c, 0.85, [base, top])).toEqual(
					[want.massTopKm, want.coverage, want.formOpacity].map((v) => expect.closeTo(v, 6))
				);
			}
	});

	it('fills the column under the elements by its profile, lit as one layer', () => {
		const tau = -Math.log(1 - SHAPE_CONSTANTS.FULL_OPACITY);
		for (const [base, top, massTop] of [
			[1, 9, 6.5],
			[1, 14, 11.5]
		]) {
			const depth = top - base;
			const n = 2000;
			let sum = 0;
			for (let i = 0; i < n; i++) {
				const h = base + ((i + 0.5) / n) * (massTop - base);
				sum += (massOptics(1, base, top, massTop, h)[0] * (massTop - base)) / n;
			}
			// The mass holds the column's share of the depth under the elements.
			expect(sum / tau).toBeCloseTo((massTop - base) / depth, 3);
			const [, t, atTop] = massOptics(1, base, top, massTop, massTop);
			expect(t).toBeCloseTo(tau, 9);
			expect(atTop).toBeCloseTo((top - massTop) / depth, 9);
			expect(massOptics(1, base, top, massTop, base)[2]).toBeCloseTo(1, 9);
		}
		// A tower thins out upwards; a flat layer stays full.
		const tower = (h: number) => massOptics(1, 1, 14, 11.5, h)[0];
		expect(tower(10)).toBeLessThan(0.5 * tower(4));
		expect(massOptics(1, 1, 2.6, 1.8, 1.7)[0]).toBeCloseTo(massOptics(1, 1, 2.6, 1.8, 1.3)[0], 9);
		for (const c of [0, 0.5, 1])
			expect(glsl.massOptics(c, [1, 9], 6.5, 3)).toEqual(
				massOptics(c, 1, 9, 6.5, 3).map((v) => expect.closeTo(v, 7))
			);
	});

	it('fades the middle and fine octaves under a dense cover only', () => {
		expect(denseOctaves(0.5)).toBe(1);
		expect(denseOctaves(1)).toBeCloseTo(1 - SHAPE_CONSTANTS.DENSE_DAMP, 9);
		for (const c of [0.5, 0.8, 0.95, 1])
			expect(glsl.denseOctaves(c)).toBeCloseTo(denseOctaves(c), 9);
	});
});

describe('wind streaks', () => {
	/** Weight of each axis in the mix for a direction. */
	const mix = (along: number[]) => {
		const w = new Array<number>(STREAK_AXES.length).fill(0);
		const pair = streakPair(along);
		pair.axes.forEach((a, i) => (w[a] = pair.weights[i]));
		return w;
	};

	it('streaks along an axis by that axis alone', () => {
		for (const axis of STREAK_AXES) {
			const w = mix([...axis]);
			expect(Math.max(...w)).toBeGreaterThan(0.4);
			expect(w.filter((v) => v > 1e-9)).toHaveLength(1);
		}
	});

	it('changes the mix smoothly as the direction turns', () => {
		for (let k = 0; k < 40; k++) {
			const a = (k * 2.39996) % (2 * Math.PI);
			const b = Math.acos(1 - 2 * ((k * 0.618) % 1));
			const dir = (t: number) => [
				Math.sin(b + t) * Math.cos(a),
				Math.cos(b + t),
				Math.sin(b + t) * Math.sin(a)
			];
			for (let t = 0; t < 0.5; t += 0.01) {
				const w0 = mix(dir(t));
				const w1 = mix(dir(t + 0.001));
				for (let i = 0; i < w0.length; i++) expect(Math.abs(w1[i] - w0[i])).toBeLessThan(0.01);
			}
		}
	});

	it('compresses the field along its axis only', () => {
		const q = [3, -2, 5];
		const axis = STREAK_AXES[5];
		const p = streakPlace(q, axis);
		const dot = (u: number[], v: readonly number[]) => u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
		expect(dot(p, axis)).toBeCloseTo(dot(q, axis) / SHAPE_CONSTANTS.WISP_STRETCH, 9);
		const off = q.map((v, i) => v - dot(q, axis) * axis[i]);
		expect(p.map((v, i) => v - dot(p, axis) * axis[i])).toEqual(
			off.map((v) => expect.closeTo(v, 9))
		);
	});

	it('takes east about the pole, level at the place', () => {
		const p = [3, 4, -2];
		const e = localEast(p);
		expect(Math.hypot(...e)).toBeCloseTo(1, 9);
		expect(e[1]).toBe(0);
		expect(e[0] * p[0] + e[2] * p[2]).toBeCloseTo(0, 9);
		// On the prime meridian east is −z.
		expect(localEast([1, 0, 0])).toEqual([0, 0, -1]);
	});
});
