import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FlatMap } from './flat-map';
import { clearTextureCache } from './texture-cache';

const EARTH = 'naif-399';
const MOON = 'naif-301';
const URANUS = 'naif-799';
const credit = { source: 'https://example.org', organisation: 'NASA', type: 'cylindrical' };
const layer = (body: string, map_type: string) => ({
	...credit,
	id: `${body}_layer-${map_type}`,
	tiers: ['low'],
	map_type,
	kind: 'fields',
	name: map_type
});
const world = (body: string) => ({
	texture: credit,
	tiers: ['low'],
	layers: [layer(body, 'gravity'), layer(body, 'iron')]
});
const systems: Record<string, object> = {
	'naif-3': { [EARTH]: world(EARTH), [MOON]: world(MOON) },
	'naif-7': {
		[URANUS]: {
			texture: { ...credit, distribution: 'non-commercial' },
			tiers: ['low'],
			layers: [layer(URANUS, 'near-infrared')]
		}
	}
};

/** What the constructor needs of an element. No canvas context: nothing draws. */
const element = () => ({
	setAttribute() {},
	append() {},
	getContext: () => null,
	classList: { toggle() {} },
	clientWidth: 0,
	clientHeight: 0
});

describe('setSurfaceMap', () => {
	/** Parts of the URLs that fail. */
	let broken: string[];
	/** Pictures wait for this. */
	let gate: Promise<void>;
	const fetched = vi.fn(async (url: string) => {
		const system = /systems\/(naif-\d)\.json/.exec(url);
		if (!system) await gate;
		if (broken.some((part) => url.includes(part))) return new Response(null, { status: 503 });
		return system ? Response.json(systems[system[1]]) : new Response('picture');
	});
	const fetchesOf = (part: string) => fetched.mock.calls.filter(([url]) => url.includes(part));

	beforeEach(() => {
		broken = [];
		gate = Promise.resolve();
		fetched.mockClear();
		vi.stubGlobal('document', { createElement: element, createElementNS: element });
		vi.stubGlobal('requestAnimationFrame', () => 1);
		vi.stubGlobal('cancelAnimationFrame', () => {});
		vi.stubGlobal('createImageBitmap', async () => ({ width: 2, height: 1, close() {} }));
		vi.stubGlobal('fetch', fetched);
	});
	afterEach(() => {
		clearTextureCache();
		vi.unstubAllGlobals();
	});

	async function open(body = MOON, surfaceMap?: string): Promise<FlatMap> {
		const map = new FlatMap({ body, surfaceMap, layers: { nomenclature: false } });
		await map.load();
		return map;
	}

	it('goes back to the choice before when the data does not load', async () => {
		const map = await open(URANUS, 'near-infrared');
		await expect(map.setSurfaceMap(null)).rejects.toThrow('may not be served here');
		expect(map.surfaceMap).toBe('near-infrared');
		await map.setBody(MOON);
		await map.setSurfaceMap('gravity');
		broken = ['systems'];
		await expect(map.setSurfaceMap('iron')).rejects.toThrow(MOON);
		broken = [];
		await map.setBody(EARTH);
		expect(map.surfaceMap).toBe('gravity');
	});

	it('goes back to the map before when the picture does not load', async () => {
		const map = await open();
		await map.setSurfaceMap('iron');
		broken = ['gravity'];
		await expect(map.setSurfaceMap('gravity')).rejects.toThrow('could not load');
		expect(map.surfaceMap).toBe('iron');
		broken = [];
		await map.setSurfaceMap('gravity');
		expect(map.surfaceMap).toBe('gravity');
	});

	it('leaves a later choice alone, and skips a failed one', async () => {
		const map = await open();
		broken = ['gravity'];
		const [first, second] = [map.setSurfaceMap('gravity'), map.setSurfaceMap('iron')];
		await Promise.allSettled([first, second]);
		expect(map.surfaceMap).toBe('iron');
		const twice = [map.setSurfaceMap('gravity'), map.setSurfaceMap('gravity')];
		const ends = await Promise.allSettled(twice);
		expect(ends.map((end) => end.status)).toEqual(['rejected', 'rejected']);
		expect(map.surfaceMap).toBe('iron');
	});

	it('waits for the picture that an identical call asked for', async () => {
		const map = await open();
		let arrive = () => {};
		gate = new Promise((resolve) => (arrive = resolve));
		const done = vi.fn();
		const both = [map.setSurfaceMap('gravity'), map.setSurfaceMap('gravity').then(done)];
		await vi.waitFor(() => expect(fetchesOf('gravity')).toHaveLength(1));
		await new Promise((resolve) => setTimeout(resolve, 10));
		expect(done).not.toHaveBeenCalled();
		arrive();
		await Promise.all(both);
		expect(done).toHaveBeenCalled();
		expect(fetchesOf('gravity')).toHaveLength(1);
	});

	it('asks again for a picture that is missing on the same map', async () => {
		broken = ['gravity'];
		const map = await open(MOON, 'gravity');
		await expect(map.setSurfaceMap('gravity')).rejects.toThrow('could not load');
		broken = [];
		await map.setSurfaceMap('gravity');
		expect(fetchesOf('gravity')).toHaveLength(4);
	});
});
