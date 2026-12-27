import { describe, it, expect, vi } from 'vitest';

vi.mock('$app/paths', () => ({
	resolve: (route: string, params: Record<string, string | undefined>) =>
		route
			.replace('[type]', params.type ?? '')
			.replace('[id]', params.id ?? '')
			.replace('[n]', params.n ?? '')
			.replace('[figure]', params.figure ?? '')
			.replace('[featureId]', params.featureId ?? '')
			.replace('/[[from]]', params.from ? `/${params.from}` : '')
			.replace('/[[to]]', params.to ? `/${params.to}` : '')
			.replace('/[[name]]', params.name ? `/${params.name}` : '')
}));

// `parseUrl` reads `$app/state.page`; a mutable stand-in lets a test set the
// route it should see.
vi.mock('$app/state', () => ({
	page: { params: {}, route: { id: null }, url: new URL('http://x/') }
}));

import { page } from '$app/state';
import {
	applyClose,
	applyFeature,
	applyFocus,
	applyGroup,
	isCameraFree,
	pageSkyOf,
	applyNav,
	applyTab,
	formatNavEnd,
	isBodyId,
	parseNavEnd,
	parseUrl,
	serializeUrl
} from './url';
import { CHART_PICTURE } from '#lib/fetch/objects/galleries.ts';
import { DEFAULT_TRIP } from '#lib/travel/trip.ts';
import { figureKey } from '#lib/fetch/groups/registry.ts';
import { viewPageKey } from './focusable';
import { isOverView, pageOf, type MapViewState } from './view';

const baseView: MapViewState = {
	type: 'b',
	id: 'naif-10',
	name: 'Sun',
	date: new Date('2026-01-15T12:00:00Z'),
	isNow: false,
	latitude: 45,
	longitude: 0,
	zoom: 42.43,
	imageIndex: null,
	gallery: null,
	featureId: null,
	groupSlug: null,
	figure: null,
	pageId: null,
	tab: null,
	memberPage: null,
	xRayPage: null,
	quad: null,
	featureType: null,
	ring: null,
	navFrom: null,
	navTo: null,
	navFromFeature: null,
	navToFeature: null,
	navFromPlace: null,
	navToPlace: null,
	trip: DEFAULT_TRIP,
	north: null,
	pitch: 0,
	bearing: 0
};

describe('serializeUrl', () => {
	it('drops the name segment when name is empty', () => {
		expect(serializeUrl({ ...baseView, name: '' })).toBe(
			'/b/10?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43'
		);
	});

	it('writes "now" instead of an ISO date when isNow is true', () => {
		const url = serializeUrl({ ...baseView, isNow: true });
		expect(url).toContain('?at=now,');
	});

	it('uses the spkid- URL prefix for small bodies', () => {
		const url = serializeUrl({ ...baseView, type: 's', id: 'spkid-20134340', name: 'Bennu' });
		expect(url.startsWith('/s/20134340/Bennu?at=')).toBe(true);
	});

	it('uses the norad_satcat- URL prefix for satellites', () => {
		const url = serializeUrl({ ...baseView, type: 'e', id: 'norad_satcat-25544', name: 'ISS' });
		expect(url.startsWith('/e/25544/ISS?at=')).toBe(true);
	});

	it('takes the type segment of a body from its id', () => {
		// Leaving a feature sets the body type, whatever kind of id hosts it.
		const url = serializeUrl({ ...baseView, type: 'b', id: 'spkid-20000004', name: 'Vesta' });
		expect(url.startsWith('/s/20000004/Vesta?at=')).toBe(true);
	});

	it('nests features under the body route with the body type segment', () => {
		const url = serializeUrl({
			...baseView,
			type: 'f',
			id: 'naif-301',
			featureId: 14940,
			name: 'Tycho'
		});
		expect(url.startsWith('/b/301/f/14940/Tycho?at=')).toBe(true);
	});

	it('uses the s/ type segment for features on small bodies', () => {
		const url = serializeUrl({
			...baseView,
			type: 'f',
			id: 'spkid-20000004',
			featureId: 14940,
			name: 'Licinia'
		});
		expect(url.startsWith('/s/20000004/f/14940/Licinia?at=')).toBe(true);
	});

	describe('imageIndex serialization', () => {
		it('omits img= when imageIndex is null', () => {
			expect(serializeUrl({ ...baseView, imageIndex: null })).not.toContain('img=');
		});

		it('emits img=0 when imageIndex is 0', () => {
			expect(serializeUrl({ ...baseView, imageIndex: 0 })).toContain('&img=0');
		});

		it('emits img=N for any non-negative integer', () => {
			expect(serializeUrl({ ...baseView, imageIndex: 7 })).toContain('&img=7');
		});

		// Regression: an earlier `state.imageIndex !== null` check let undefined
		// slip through and produced literal "&img=undefined" in the URL.
		it('omits img= when imageIndex is undefined', () => {
			const view = { ...baseView, imageIndex: undefined as unknown as null };
			expect(serializeUrl(view)).not.toContain('img=');
		});

		it('omits img= when imageIndex is NaN', () => {
			const view = { ...baseView, imageIndex: NaN as unknown as number };
			expect(serializeUrl(view)).not.toContain('img=');
		});

		it('omits img= when imageIndex is a non-integer number', () => {
			const view = { ...baseView, imageIndex: 1.5 };
			expect(serializeUrl(view)).not.toContain('img=');
		});

		it('emits img= on group routes too', () => {
			const url = serializeUrl({
				...baseView,
				type: 'g',
				groupSlug: 'cat-moons',
				name: 'Moons',
				imageIndex: 2
			});
			expect(url.startsWith('/g/cat-moons/Moons?at=')).toBe(true);
			expect(url).toContain('&img=2');
		});

		it('closes the viewer on the way to another object', () => {
			const open: MapViewState = {
				...baseView,
				imageIndex: CHART_PICTURE,
				tab: 'images',
				gallery: 'main'
			};
			const star = applyFocus(open, { type: 'x', id: 'x-22610699', name: 'Rigel' });
			expect(star.imageIndex).toBeNull();
			expect(serializeUrl(star)).not.toContain('img=');
		});

		it('names the chart of the shelf with no index', () => {
			const url = serializeUrl({ ...baseView, imageIndex: CHART_PICTURE, tab: 'images' });
			expect(url).toContain('&img=chart&tab=images');
		});
	});

	describe('group focus serialization', () => {
		const group = { ...baseView, type: 'g', groupSlug: 'cat-moons', name: 'Moons' };

		it('omits focus= while the camera is on the group anchor', () => {
			expect(serializeUrl({ ...group, id: 'naif-10' })).not.toContain('focus=');
		});

		it('emits &focus=<id> for a member the camera moved to', () => {
			expect(serializeUrl({ ...group, id: 'naif-301' })).toContain('&focus=naif-301');
		});

		it('names a feature the camera is on the way a trip end does', () => {
			const url = serializeUrl({ ...group, id: 'naif-499', featureId: 2757 });
			expect(url).toContain('&focus=naif-499-f-2757');
		});
	});

	describe('tab serialization', () => {
		it('omits tab= for the default overview tab (null)', () => {
			expect(serializeUrl({ ...baseView, tab: null })).not.toContain('tab=');
		});

		it('emits &tab=members for the members tab', () => {
			expect(serializeUrl({ ...baseView, tab: 'members' })).toContain('&tab=members');
		});

		it('emits &tab=images for the images tab', () => {
			expect(serializeUrl({ ...baseView, tab: 'images' })).toContain('&tab=images');
		});

		it('serializes the tab on group routes too', () => {
			const url = serializeUrl({
				...baseView,
				type: 'g',
				groupSlug: 'cat-moons',
				name: 'Moons',
				tab: 'members'
			});
			expect(url.startsWith('/g/cat-moons/Moons?at=')).toBe(true);
			expect(url).toContain('&tab=members');
		});
	});

	describe('member-page (mp) serialization', () => {
		it('emits &mp=N under the members tab', () => {
			const url = serializeUrl({ ...baseView, tab: 'members', memberPage: 3 });
			expect(url).toContain('&mp=3');
		});

		it('omits mp= for page 1 (the implicit default)', () => {
			expect(serializeUrl({ ...baseView, tab: 'members', memberPage: 1 })).not.toContain('mp=');
		});

		it('omits mp= when memberPage is null', () => {
			expect(serializeUrl({ ...baseView, tab: 'members', memberPage: null })).not.toContain('mp=');
		});

		// mp is meaningless outside the one paginated list — never leak it onto
		// other tabs even if the field is stale.
		it('omits mp= when the active tab is not members', () => {
			expect(serializeUrl({ ...baseView, tab: 'images', memberPage: 5 })).not.toContain('mp=');
		});

		it("gives each of an overview's two lists its own depth", () => {
			const url = serializeUrl({ ...baseView, memberPage: 2, xRayPage: 4 });
			expect(url).toContain('&mp=2&xp=4');
			const members = serializeUrl({ ...baseView, tab: 'members', memberPage: 2, xRayPage: 4 });
			expect(members).toContain('&mp=2');
			expect(members).not.toContain('xp=');
		});
	});

	// A feature's own pictures are a gallery like any other; its route just has
	// fewer query blocks to carry.
	describe('feature query block', () => {
		const feature = { ...baseView, type: 'f', id: 'naif-499', featureId: 1000, name: 'Candor' };

		it('carries the tab and the open image', () => {
			const url = serializeUrl({ ...feature, tab: 'images', imageIndex: 2 });
			expect(url).toContain('/b/499/f/1000/Candor?at=');
			expect(url).toContain('&img=2');
			expect(url).toContain('&tab=images');
		});

		it('omits the blocks a feature has no lists for', () => {
			const url = serializeUrl({ ...feature, tab: 'images', memberPage: 3, ring: 'c-ring' });
			expect(url).not.toContain('mp=');
			expect(url).not.toContain('ring=');
		});
	});

	describe('gallery serialization', () => {
		it('emits &gal= under the images tab', () => {
			const url = serializeUrl({ ...baseView, tab: 'images', gallery: 'moons' });
			expect(url).toContain('&tab=images&gal=moons');
		});

		it('omits gal= at the shelf index', () => {
			expect(serializeUrl({ ...baseView, tab: 'images', gallery: null })).not.toContain('gal=');
		});

		// A collection's shelves key by member id, which carries a prefix separator.
		it('encodes the gallery key', () => {
			const url = serializeUrl({ ...baseView, tab: 'images', gallery: 'naif-599' });
			expect(url).toContain('&gal=naif-599');
		});

		// The open shelf belongs to the images panel alone; a stale key must not
		// ride along on another tab's link.
		it('omits gal= when the active tab is not images', () => {
			expect(serializeUrl({ ...baseView, tab: 'rings', gallery: 'moons' })).not.toContain('gal=');
		});
	});

	describe('ring serialization', () => {
		it('emits &ring= under the rings tab', () => {
			const url = serializeUrl({ ...baseView, tab: 'rings', ring: 'cassini-division' });
			expect(url).toContain('&tab=rings&ring=cassini-division');
		});

		it('omits ring= at the top of the catalogue', () => {
			expect(serializeUrl({ ...baseView, tab: 'rings', ring: null })).not.toContain('ring=');
		});

		// The drill path belongs to the rings panel alone; a stale slug must not
		// ride along on another tab's link.
		it('omits ring= when the active tab is not rings', () => {
			expect(serializeUrl({ ...baseView, tab: 'images', ring: 'c-ring' })).not.toContain('ring=');
		});
	});
});

describe('an object page open over the view', () => {
	const vega = { ...baseView, id: 'x-20593262', name: 'Vega', north: 'galactic', pitch: 20 };
	const galaxy = { type: 'x', id: 'x-74489380', name: 'Milky Way', keepView: true };
	const over = applyFocus(vega, galaxy);
	const overUrl =
		'/x/74489380/Milky%20Way?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43' +
		'&north=galactic&angle=20.0,0.0&focus=x-20593262';

	function open(url: string, params: Record<string, string> = { type: 'x', id: '74489380' }) {
		page.params = params;
		page.route = { id: '/[type]/[id]/[[name]]' } as typeof page.route;
		page.url = new URL(url, 'http://x/') as typeof page.url;
		return parseUrl()!;
	}

	it('keeps the camera on its object, and names that object as the focus', () => {
		expect(over).toMatchObject({
			type: 'x',
			id: 'x-20593262',
			pageId: 'x-74489380',
			name: 'Milky Way',
			latitude: 45,
			zoom: 42.43
		});
		expect(over).not.toHaveProperty('keepView');
		expect(serializeUrl(over)).toBe(overUrl);
	});

	it('reads its link back to the same view', () => {
		const view = open(overUrl);
		expect(view).toMatchObject({
			type: 'x',
			id: 'x-20593262',
			pageId: 'x-74489380',
			framed: 'link',
			north: 'galactic',
			pitch: 20
		});
		expect(serializeUrl({ ...view, name: 'Milky Way' })).toBe(overUrl);
	});

	it('is the page of the object itself with no focus, or with its own id as the focus', () => {
		for (const query of ['', '?focus=x-74489380', '?focus=pha', '?focus=naif-499-at-1,2']) {
			const view = open(`/x/74489380${query}`);
			expect(view).toMatchObject({ id: 'x-74489380', pageId: null });
			expect(view.framed).toBeUndefined();
			expect(serializeUrl(view)).not.toContain('focus=');
		}
	});

	it('opens over a body of the solar system, or a feature on one', () => {
		expect(open('/x/74489380?focus=naif-10')).toMatchObject({
			id: 'naif-10',
			pageId: 'x-74489380',
			featureId: null
		});
		const onFeature = open('/x/74489380?at=now,1,2,3&focus=naif-499-f-2757');
		expect(onFeature).toMatchObject({ id: 'naif-499', pageId: 'x-74489380', featureId: 2757 });
		expect(serializeUrl(onFeature)).toContain('/x/74489380?at=now,1.00000,2.00000,3&focus=');
		expect(serializeUrl(onFeature)).toContain('&focus=naif-499-f-2757');
	});

	it('reads a focus on a planet page too', () => {
		page.params = { id: '16782998', n: '1' };
		page.route = { id: '/x/[id]/b/[n]/[[name]]' } as typeof page.route;
		page.url = new URL('http://x/x/16782998/b/1?focus=naif-10') as typeof page.url;
		const view = parseUrl()!;
		expect(view).toMatchObject({ id: 'naif-10', pageId: 'x-16782998-b-1' });
		expect(serializeUrl(view)).toContain('/x/16782998/b/1?');
	});

	it('keeps a feature the camera is on, as a group does', () => {
		const onFeature = { ...baseView, type: 'f', id: 'naif-499', featureId: 2757 };
		const view = applyFocus(onFeature, galaxy);
		expect(view).toMatchObject({ type: 'x', id: 'naif-499', featureId: 2757 });
		expect(serializeUrl(view)).toContain('&focus=naif-499-f-2757');
		// Its close parks on the feature, as a group's does.
		expect(applyClose(view, 'naif-499')).toMatchObject({
			type: 'f',
			featureId: 2757,
			pageId: null
		});
	});

	it('is the plain page when the camera is on its object already', () => {
		const onGalaxy = { ...baseView, type: 'x', id: 'x-74489380' };
		const view = applyFocus(onGalaxy, galaxy);
		expect(view).toMatchObject({ id: 'x-74489380', pageId: null });
		expect(serializeUrl(view)).not.toContain('focus=');
	});

	it('closes a feature onto itself, and a launch site onto its body', () => {
		const pad = { bodyId: 'naif-399', featureId: 'baikonur-lc1', featureName: 'LC1' };
		expect(applyClose(applyFeature(baseView, pad), 'naif-399')).toMatchObject({
			type: 'f',
			featureId: 'baikonur-lc1'
		});
		const onSite = applyFeature(baseView, { ...pad, group: 'site-baikonur' });
		expect(applyClose(onSite, 'naif-399')).toMatchObject({
			type: 'b',
			groupSlug: null,
			featureId: null
		});
	});

	it('leaves the ground of a launch site with the page of the site', () => {
		const pad = { bodyId: 'naif-399', featureId: 'baikonur-lc1', featureName: 'LC1' };
		const onSite = applyFeature(baseView, { ...pad, group: 'site-baikonur' });
		const onRocket = applyGroup(onSite, 'lv-soyuz', 'Soyuz');
		expect(onRocket).toMatchObject({ id: 'naif-399', featureId: null });
		expect(applyClose(onRocket, 'naif-399')).toMatchObject({ type: 'b', featureId: null });
		expect(applyFocus(onSite, galaxy)).toMatchObject({ id: 'naif-399', featureId: null });
		const onCrater = { ...baseView, type: 'f', id: 'naif-301', featureId: 6163 };
		expect(applyGroup(onCrater, 'cat-moons', 'Moons').featureId).toBe(6163);
	});

	it('ends with the next object, feature, trip or close, and the camera stays in the link', () => {
		const earth = { type: 'b', id: 'naif-399', name: 'Earth' };
		expect(applyFocus(over, earth)).toMatchObject({ id: 'naif-399', pageId: null });
		const feature = { bodyId: 'naif-301', featureId: 1, featureName: 'Tycho' };
		expect(applyFeature(over, feature).pageId).toBeNull();
		expect(applyNav(over, 'naif-399', 'naif-499').pageId).toBeNull();
		const closed = applyClose(over, 'x-20593262');
		expect(closed).toMatchObject({ id: 'x-20593262', pageId: null, name: '' });
		expect(serializeUrl(closed)).toBe(
			'/x/20593262?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43&north=galactic&angle=20.0,0.0'
		);
	});

	it('gives a group opened from it the link that the same tile gives on the object in view', () => {
		const fromPage = applyGroup(over, 'cat-stars', 'Stars');
		expect(fromPage).toMatchObject({ id: 'x-20593262', pageId: null, groupSlug: 'cat-stars' });
		expect(serializeUrl(fromPage)).toBe(serializeUrl(applyGroup(vega, 'cat-stars', 'Stars')));
		expect(serializeUrl(fromPage)).toContain('&focus=x-20593262');
	});

	it('opens another page over the same view', () => {
		const sirius = { type: 'x', id: 'x-55692301', name: 'Sirius', keepView: true };
		expect(applyFocus(over, sirius)).toMatchObject({ id: 'x-20593262', pageId: 'x-55692301' });
	});
});

describe('pageOf', () => {
	it('puts a group, then an object over the view, before the subject of the camera', () => {
		const onFeature = { ...baseView, id: 'naif-499', featureId: 2757 };
		expect(pageOf(baseView)).toEqual({ kind: 'object', id: 'naif-10' });
		expect(pageOf(onFeature)).toEqual({ kind: 'feature', bodyId: 'naif-499', featureId: 2757 });
		expect(pageOf({ ...onFeature, pageId: 'x-74489380' })).toEqual({
			kind: 'object',
			id: 'x-74489380'
		});
		expect(pageOf({ ...onFeature, type: 'g', groupSlug: 'ft-chasma' })).toEqual({
			kind: 'group',
			slug: 'ft-chasma',
			figure: null
		});
	});

	it('keys the page as its focusable is keyed', () => {
		const onFeature = { ...baseView, id: 'naif-499', featureId: 2757 };
		expect(viewPageKey(baseView)).toBe('naif-10');
		expect(viewPageKey(onFeature)).toBe('feature-2757');
		expect(viewPageKey({ ...onFeature, pageId: 'x-74489380' })).toBe('x-74489380');
		expect(viewPageKey({ ...baseView, type: 'g', groupSlug: 'cat-stars' })).toBe('group-cat-stars');
		expect(viewPageKey({ ...baseView, type: 'g', groupSlug: 'culture-maya', figure: '003' })).toBe(
			`group-${figureKey('culture-maya', '003')}`
		);
	});

	it('tells a page over the view from the page of the object in view', () => {
		expect(isOverView(baseView)).toBe(false);
		expect(isOverView({ ...baseView, pageId: 'x-74489380' })).toBe(true);
		expect(isOverView({ ...baseView, type: 'g', groupSlug: 'cat-stars' })).toBe(true);
	});
});

describe('applyGroup', () => {
	it('names the Sun as focus on a sky page, where it is also the anchor', () => {
		const sun = { ...baseView, id: 'naif-10' };
		const view = applyGroup(sun, 'culture-greek_almagest', 'Canis Minor', { figure: 'CMi' });
		expect(serializeUrl(view)).toContain('focus=naif-10');
	});

	it('keeps the body in view as the focus, since opening moves no camera', () => {
		const view = applyGroup(
			{ ...baseView, id: 'spkid-20000001', zoom: 3 },
			'class-mba',
			'Main belt'
		);
		expect(view.groupSlug).toBe('class-mba');
		expect(view.id).toBe('spkid-20000001');
		expect(view.zoom).toBe(3);
		expect(serializeUrl(view)).toContain('&focus=spkid-20000001');
	});

	it('keeps a feature in view as the focus', () => {
		const view = applyGroup(
			{ ...baseView, type: 'f', id: 'naif-499', featureId: 2757 },
			'ft-chasma',
			'Chasma'
		);
		expect(view.featureId).toBe(2757);
		expect(serializeUrl(view)).toContain('&focus=naif-499-f-2757');
	});

	it('opens on the tab it names, and on the overview without one', () => {
		const view = applyGroup(baseView, 'cat-planets', 'Planets', { tab: 'solar-system' });
		expect(view.tab).toBe('solar-system');
		expect(serializeUrl(view)).toContain('&tab=solar-system');
		expect(applyGroup({ ...baseView, tab: 'members' }, 'cat-moons', 'Moons').tab).toBeNull();
	});
});

describe('parseUrl on a group', () => {
	function open(url: string) {
		const parsed = new URL(url);
		const [, type, id, name] = parsed.pathname.split('/');
		page.params = { type, id, name };
		// Kit types `page.url.pathname` as the route union; the stand-in is a
		// plain URL.
		page.url = parsed as typeof page.url;
	}

	it('reads the picture of the viewer: an image by its index, or the chart', () => {
		open('http://x/g/cat-moons/Moons?img=2&tab=images&gal=main');
		expect(parseUrl()).toMatchObject({ imageIndex: 2, gallery: 'main' });
		open('http://x/g/cat-moons/Moons?img=chart&tab=images&gal=main');
		expect(parseUrl()!.imageIndex).toBe(CHART_PICTURE);
		for (const none of ['', 'map', '-1', '1.5']) {
			open(`http://x/g/cat-moons/Moons?img=${none}`);
			expect(parseUrl()!.imageIndex, none).toBeNull();
		}
	});

	it('writes the chart and an image index as it read them', () => {
		for (const img of ['chart', '0', '3']) {
			open(`http://x/g/cat-moons/Moons?img=${img}&tab=images&gal=main`);
			const url = new URL(serializeUrl({ ...parseUrl()!, name: 'Moons' }), 'http://x');
			expect(url.searchParams.get('img')).toBe(img);
			expect(url.searchParams.get('gal')).toBe('main');
		}
	});

	it('lands on the anchor, framed at the anchor zoom, without focus=', () => {
		open('http://x/g/cat-moons/Moons');
		const view = parseUrl()!;
		expect(view.id).toBe('naif-10');
		expect(view.framed).toBe('anchor');
	});

	it('leaves a launch site unframed for its ground to frame, unless at= does', () => {
		open('http://x/g/site-baikonur');
		expect(parseUrl()).toMatchObject({
			id: 'naif-399',
			featureId: 'baikonur',
			framed: undefined
		});
		open('http://x/g/site-baikonur?at=now,46,63,0.0005');
		expect(parseUrl()).toMatchObject({ latitude: 46, longitude: 63, framed: 'link' });
	});

	it('names the pad of a launch site that the camera is on, and not its ground', () => {
		open('http://x/g/site-baikonur/Baikonur?focus=naif-399-f-baikonur-lc1');
		const onPad = parseUrl()!;
		expect(onPad).toMatchObject({ groupSlug: 'site-baikonur', featureId: 'baikonur-lc1' });
		expect(serializeUrl(onPad)).toContain('&focus=naif-399-f-baikonur-lc1');
		expect(serializeUrl({ ...onPad, featureId: 'baikonur' })).not.toContain('focus=');
	});

	it('opens a launch site with its name, and one of its pads without until it is read', () => {
		const group = 'site-baikonur';
		const site = { bodyId: 'naif-399', featureId: 'baikonur', featureName: 'Baikonur', group };
		const onSite = applyFeature(baseView, site);
		expect(onSite).toMatchObject({ groupSlug: group, name: 'Baikonur' });
		const pad = { ...site, featureId: 'baikonur-lc1', featureName: 'LC1' };
		expect(applyFeature(baseView, pad).name).toBe('');
		expect(applyFeature(onSite, pad).name).toBe('Baikonur');
	});

	it('leaves the ground of a launch site for the whole Earth', () => {
		open('http://x/g/site-baikonur/Baikonur?focus=naif-399');
		const onEarth = parseUrl()!;
		expect(onEarth).toMatchObject({ id: 'naif-399', featureId: null });
		expect(serializeUrl(onEarth)).toMatch(/&focus=naif-399$/);
	});

	it('lands on the focus= member, unframed so it frames by size', () => {
		open('http://x/g/cat-moons/Moons?focus=naif-301');
		const view = parseUrl()!;
		expect(view.groupSlug).toBe('cat-moons');
		expect(view.id).toBe('naif-301');
		expect(view.framed).toBeUndefined();
	});

	it('keeps an at= camera on the focus= member', () => {
		open('http://x/g/cat-moons/Moons?at=now,10,20,0.5&focus=spkid-20000001');
		const view = parseUrl()!;
		expect(view.id).toBe('spkid-20000001');
		expect(view.framed).toBe('link');
		expect(view.zoom).toBe(0.5);
	});

	it('reads a camera that the page is still to place', () => {
		open('http://x/g/cat-galaxies/Galaxies?at=now,10,20,0.5&camera=free&focus=naif-399');
		const view = parseUrl()!;
		expect(view).toMatchObject({ framed: 'free', id: 'naif-399', zoom: 0.5 });
		expect(isCameraFree(view)).toBe(true);
		expect(serializeUrl({ ...view, name: 'Galaxies' })).toContain('&camera=free');
	});

	it('lands on a focus= feature, on its body', () => {
		open('http://x/g/cat-moons/Moons?at=now,10,20,0.5&focus=naif-499-f-2757');
		const view = parseUrl()!;
		expect(view.groupSlug).toBe('cat-moons');
		expect(view.id).toBe('naif-499');
		expect(view.featureId).toBe(2757);
		expect(view.framed).toBe('link');
	});

	it('lands on a focus= star, as the link of a group opened from a star names one', () => {
		open('http://x/g/cat-moons/Moons?at=now,10,20,0.5&focus=x-20593262');
		const view = parseUrl()!;
		expect(view).toMatchObject({ groupSlug: 'cat-moons', id: 'x-20593262', pageId: null });
		expect(serializeUrl(view)).toContain('&focus=x-20593262');
	});

	it('ignores a focus= that is a bare point', () => {
		open('http://x/g/cat-moons/Moons?focus=naif-499-at-1,2');
		expect(parseUrl()!.id).toBe('naif-10');
	});

	it('ignores a focus= that is not a body id', () => {
		open('http://x/g/cat-moons/Moons?focus=pha');
		expect(parseUrl()!.id).toBe('naif-10');
	});

	it('does not read the name segment', () => {
		open('http://x/g/cat-moons/Moons');
		expect(parseUrl()!.name).toBe('');
	});

	it('reads the tabs of the Planets page from a deep link', () => {
		open('http://x/g/cat-planets/Planets?tab=solar-system');
		expect(parseUrl()!.tab).toBe('solar-system');
		open('http://x/g/cat-planets/Planets?tab=exoplanets');
		expect(parseUrl()!.tab).toBe('exoplanets');
		open('http://x/g/cat-planets/Planets?tab=solar');
		expect(parseUrl()!.tab).toBeNull();
	});
});

describe('parseUrl on an object', () => {
	function open(params: Record<string, string>) {
		page.params = params;
		page.url = new URL('http://x/') as typeof page.url;
	}

	it('does not read the name segment', () => {
		// A link cannot name a page: the view waits for the export's name.
		open({ type: 'b', id: '399', name: 'Planet Nine Found' });
		expect(parseUrl()).toMatchObject({ id: 'naif-399', name: '' });
		open({ type: 'b', id: '499', featureId: '4', name: 'Planet Nine Found' });
		expect(parseUrl()).toMatchObject({ id: 'naif-499', featureId: 4, name: '' });
	});

	it('reads no object out of an id that is not a plain number', () => {
		for (const id of ['abc', '399.5', '0399', '1e2', '0x10', ' 399', '']) {
			open({ type: 'b', id });
			expect(parseUrl(), id).toBeNull();
		}
	});

	it('reads no feature out of an id that is neither a plain number nor a slug', () => {
		for (const featureId of ['Crater', '-4', '4.5', '04', 'lc39a-', 'lc--39a', '']) {
			open({ type: 'b', id: '499', featureId });
			expect(parseUrl(), featureId).toBeNull();
		}
		open({ type: 'b', id: '499', featureId: '4' });
		expect(parseUrl()).toMatchObject({ id: 'naif-499', featureId: 4 });
		open({ type: 'b', id: '399', featureId: 'mauna-kea' });
		expect(parseUrl()).toMatchObject({ type: 'f', id: 'naif-399', featureId: 'mauna-kea' });
	});
});

describe('isBodyId', () => {
	it('takes a prefix and a plain number, and nothing else', () => {
		expect(isBodyId('naif-399')).toBe(true);
		expect(isBodyId('norad_satcat-25544')).toBe(true);
		for (const id of ['naif-', 'naif-1e2', 'naif- 399', 'naif-399.5', 'moon-301', '399']) {
			expect(isBodyId(id), id).toBe(false);
		}
	});
});

describe('applyTab', () => {
	it('clears the depth reached inside the tab being left', () => {
		const next = applyTab(
			{
				...baseView,
				tab: 'features',
				memberPage: 3,
				xRayPage: 2,
				quad: 'H-5',
				featureType: 'AA',
				ring: 'c'
			},
			'members'
		);
		expect(next).toMatchObject({
			tab: 'members',
			memberPage: null,
			xRayPage: null,
			quad: null,
			featureType: null,
			ring: null
		});
	});

	// The viewer counts into the open shelf; carried across a tab switch it
	// silently re-points at whichever shelf leads instead.
	it('closes an open picture along with its shelf', () => {
		const next = applyTab(
			{ ...baseView, tab: 'images', gallery: 'rings', imageIndex: 2 },
			'images'
		);
		expect(next.gallery).toBeNull();
		expect(next.imageIndex).toBeNull();
	});
});

describe('isBodyId', () => {
	it('accepts every prefix the app addresses a body by', () => {
		expect(isBodyId('naif-499')).toBe(true);
		expect(isBodyId('spkid-20134340')).toBe(true);
		expect(isBodyId('norad_satcat-25544')).toBe(true);
		expect(isBodyId('probe-7')).toBe(true);
		expect(isBodyId('extra-1')).toBe(true);
	});

	it('rejects an unknown prefix or a non-numeric tail', () => {
		expect(isBodyId('cat-solar-system')).toBe(false);
		expect(isBodyId('naif-mars')).toBe(false);
		expect(isBodyId('499')).toBe(false);
		expect(isBodyId('')).toBe(false);
	});
});

describe('parseNavEnd', () => {
	it('round-trips every shape of an end', () => {
		expect(parseNavEnd(formatNavEnd('naif-499', null))).toEqual({
			bodyId: 'naif-499',
			featureId: null,
			place: null
		});
		expect(parseNavEnd(formatNavEnd('naif-499', 15057))).toEqual({
			bodyId: 'naif-499',
			featureId: 15057,
			place: null
		});
		expect(parseNavEnd(formatNavEnd('naif-399', 'cape-canaveral-lc39a'))).toEqual({
			bodyId: 'naif-399',
			featureId: 'cape-canaveral-lc39a',
			place: null
		});
		// The collection of a point rides the query, not this token.
		const pad = { latDeg: 51.88449, lonDeg: 128.33383, siteSlug: 'site-vostochny' };
		expect(parseNavEnd(formatNavEnd('naif-399', null, pad))).toEqual({
			bodyId: 'naif-399',
			featureId: null,
			place: { latDeg: 51.88449, lonDeg: 128.33383 }
		});
	});

	it('keeps a point to about a metre and no further', () => {
		expect(formatNavEnd('naif-399', null, { latDeg: 28.6083892, lonDeg: -80.6041482 })).toBe(
			'naif-399-at-28.60839,-80.60415'
		);
		// Trailing zeros are noise on a coordinate, not precision.
		expect(formatNavEnd('naif-399', null, { latDeg: 5.2, lonDeg: -52.75 })).toBe(
			'naif-399-at-5.2,-52.75'
		);
	});

	// A negative NAIF id already carries a dash, so the split has to key on the
	// infix rather than on dash counting.
	it('splits a body id that has dashes of its own', () => {
		expect(parseNavEnd('naif--164-f-3537')).toEqual({
			bodyId: 'naif--164',
			featureId: 3537,
			place: null
		});
	});

	it('reads a slug that has a separator in it', () => {
		for (const slug of ['pad-at-sea', 'site-f-1', 'a-f-b-at-1', 'at-1', 'f-1']) {
			expect(parseNavEnd(formatNavEnd('naif-399', slug)), slug).toEqual({
				bodyId: 'naif-399',
				featureId: slug,
				place: null
			});
		}
	});

	it('rejects a malformed end', () => {
		expect(parseNavEnd('naif-499-f-')).toBeNull();
		expect(parseNavEnd('naif-499-f-Crater')).toBeNull();
		expect(parseNavEnd('naif-499-f-0')).toBeNull();
		expect(parseNavEnd('cat-surface-features-f-1')).toBeNull();
	});

	it('rejects a point that is not one, or is not on a globe', () => {
		expect(parseNavEnd('naif-399-at-')).toBeNull();
		expect(parseNavEnd('naif-399-at-51.88')).toBeNull();
		expect(parseNavEnd('naif-399-at-north,east')).toBeNull();
		expect(parseNavEnd('naif-399-at-51.88,128.33,0')).toBeNull();
		// Nothing sits at 91 degrees of latitude.
		expect(parseNavEnd('naif-399-at-91,0')).toBeNull();
	});

	it('round-trips a star, a star system and a planet of another star', () => {
		for (const id of ['x-21238067', 'x-597894079', 'x-558442032-b-4']) {
			expect(parseNavEnd(formatNavEnd(id, null))).toEqual({
				bodyId: id,
				featureId: null,
				place: null
			});
		}
	});

	it('rejects a malformed extrasolar end, or one with a place on it', () => {
		for (const segment of [
			'x-',
			'x-021238067',
			'x-0',
			'x-9007199254740992',
			'x-21238067-b-0',
			'x-21238067-b-',
			'x-21238067-f-3',
			'x-21238067-b-1-f-3',
			'x-21238067-at-1,2'
		]) {
			expect(parseNavEnd(segment), segment).toBeNull();
		}
	});
});

describe('a trip to another star', () => {
	it('reads both ends out of the path and writes them back', () => {
		page.params = { from: 'naif-399', to: 'x-558442032-b-4' };
		page.route = { id: '/nav/[[from]]/[[to]]' } as typeof page.route;
		page.url = new URL('http://x/nav/naif-399/x-558442032-b-4?at=now,1,2,3') as typeof page.url;
		const view = parseUrl()!;
		expect(view).toMatchObject({
			type: 'nav',
			id: 'x-558442032-b-4',
			navFrom: 'naif-399',
			navTo: 'x-558442032-b-4'
		});
		expect(serializeUrl(view).startsWith('/nav/naif-399/x-558442032-b-4?at=now,')).toBe(true);
	});

	it('writes a star-to-star trip', () => {
		const url = serializeUrl(applyNav(baseView, 'x-27424668', 'x-21238067'));
		expect(url.startsWith('/nav/x-27424668/x-21238067?at=')).toBe(true);
	});
});

describe('applyNav', () => {
	it('frames the destination and keeps both ends', () => {
		const next = applyNav(baseView, 'naif-399', 'naif-499');
		expect(next).toMatchObject({
			type: 'nav',
			id: 'naif-499',
			navFrom: 'naif-399',
			navTo: 'naif-499'
		});
	});

	// A body's own planner opens this way: you are looking at where you want to
	// end up, and where you would set out from is the question.
	it('takes a destination with no departure', () => {
		const next = applyNav(baseView, null, 'naif-499');
		expect(next).toMatchObject({ id: 'naif-499', navFrom: null, navTo: 'naif-499' });
	});

	it('tears down the drawer depth of the page it left', () => {
		const next = applyNav(
			{ ...baseView, tab: 'images', gallery: 'rings', imageIndex: 2, groupSlug: 'cat-oceans' },
			'naif-399',
			'naif-499'
		);
		expect(next).toMatchObject({
			tab: null,
			gallery: null,
			imageIndex: null,
			groupSlug: null
		});
	});

	// Leaving a trip for a body must not leave the trip in the URL, or the nav
	// branch of serializeUrl keeps winning.
	it('is cleared by focusing a body', () => {
		const trip = applyNav(baseView, 'naif-399', 'naif-499');
		const next = applyFocus(trip, { type: 'b', id: 'naif-599', name: 'Jupiter' });
		expect(next.navFrom).toBeNull();
		expect(next.navTo).toBeNull();
		expect(serializeUrl(next).startsWith('/b/599/Jupiter?at=')).toBe(true);
	});
});

describe('serializeUrl on a trip', () => {
	it('writes /nav/<from>/<to> with the camera block', () => {
		const url = serializeUrl(applyNav(baseView, 'naif-399', 'naif-499'));
		expect(url).toBe('/nav/naif-399/naif-499?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43');
	});

	// Both ends carry their prefix: a trip can join two id spaces, and the path
	// has no type segment to tell them apart.
	it('keeps full prefixed ids across id spaces', () => {
		const url = serializeUrl(applyNav(baseView, 'probe-7', 'spkid-20134340'));
		expect(url.startsWith('/nav/probe-7/spkid-20134340?at=')).toBe(true);
	});

	// The empty form is a real, shareable URL, and the departure segment stays on
	// it — dropping it would make /nav/<x> ambiguous between the two ends.
	it('drops only the destination segment when there is no destination', () => {
		const url = serializeUrl(applyNav(baseView, 'naif-399'));
		expect(url.startsWith('/nav/naif-399?at=')).toBe(true);
	});

	// The other way round the slot cannot be dropped, for the same reason: a
	// marker holds the departure's place so the destination stays second.
	it('marks the departure slot when there is nowhere to set out from', () => {
		const url = serializeUrl(applyNav(baseView, null, 'naif-499'));
		expect(url.startsWith('/nav/-/naif-499?at=')).toBe(true);
	});

	it('frames the departure when there is nowhere to go yet', () => {
		expect(applyNav(baseView, 'naif-499').id).toBe('naif-499');
	});

	// A departure's feature names a place on a body that is no longer an end.
	it('drops a departure feature when there is no departure', () => {
		const url = serializeUrl({
			...applyNav(baseView, null, 'naif-499'),
			navFromFeature: 14940
		});
		expect(url.startsWith('/nav/-/naif-499?at=')).toBe(true);
		expect(url).not.toContain('14940');
	});

	// The pair is one key, so it stays in one segment: splitting it across the
	// path and the query left half an end's identity in a query param.
	it('writes an end that is a place on a body as one segment', () => {
		const url = serializeUrl(applyNav(baseView, 'naif-399', { id: 'naif-499', featureId: 15057 }));
		expect(url.startsWith('/nav/naif-399/naif-499-f-15057?at=')).toBe(true);
		expect(url).not.toContain('tf=');
	});

	it('carries a feature at the departure end too', () => {
		const url = serializeUrl(applyNav(baseView, { id: 'naif-399', featureId: 14940 }, 'naif-499'));
		expect(url.startsWith('/nav/naif-399-f-14940/naif-499?at=')).toBe(true);
	});

	// The destination's feature belongs to a destination; without one it would
	// name a place on nothing.
	it('drops a destination feature when there is no destination', () => {
		const url = serializeUrl({
			...applyNav(baseView, 'naif-399'),
			navToFeature: 15057
		});
		expect(url.startsWith('/nav/naif-399?at=')).toBe(true);
		expect(url).not.toContain('15057');
	});

	it('carries the terms the trip is flown on', () => {
		const url = serializeUrl({
			...applyNav(baseView, 'naif-399', 'naif-499'),
			trip: {
				...DEFAULT_TRIP,
				ends: { ...DEFAULT_TRIP.ends, target: { ...DEFAULT_TRIP.ends.target, mode: 'flyby' } },
				vehicleId: 'starship',
				passengers: 6
			}
		});
		expect(url).toContain('&tm=flyby');
		expect(url).toContain('&craft=starship');
		expect(url).toContain('&crew=6');
	});

	// The terms describe the planner, not the pair — moving an end keeps the same
	// craft loaded the same way.
	it('keeps the terms when an end moves', () => {
		const trip = { ...DEFAULT_TRIP, vehicleId: 'starship', payloadKg: 100 };
		const moved = applyNav(
			{ ...applyNav(baseView, 'naif-399', 'naif-499'), trip },
			'naif-399',
			'naif-599'
		);
		expect(moved.trip).toEqual(trip);
	});

	// Off /nav there is no trip, and a stale craft would reappear on the next one.
	it('drops the terms when a body is focused', () => {
		const trip = { ...DEFAULT_TRIP, vehicleId: 'starship' };
		const next = applyFocus(
			{ ...applyNav(baseView, 'naif-399', 'naif-499'), trip },
			{
				type: 'b',
				id: 'naif-599',
				name: 'Jupiter'
			}
		);
		expect(next.trip).toEqual(DEFAULT_TRIP);
	});
});

describe('the x route of extrasolar objects', () => {
	function open(url: string, id: string) {
		page.params = { type: 'x', id };
		page.route = { id: '/[type]/[id]/[[name]]' } as typeof page.route;
		page.url = new URL(url) as typeof page.url;
	}

	it('parses /x/<id> as the object x-<id>, and writes it back', () => {
		open('http://x/x/22137869/Whatever?at=now,1,2,10000', '22137869');
		const view = parseUrl()!;
		expect(view.type).toBe('x');
		expect(view.id).toBe('x-22137869');
		expect(view.zoom).toBe(10000);
		expect(serializeUrl({ ...view, name: 'Sirius' })).toBe(
			'/x/22137869/Sirius?at=now,1.00000,2.00000,10000'
		);
	});

	it('has no view for an ID the URL check refuses', () => {
		for (const id of ['022137869', '0', '9007199254740992', '1e7']) {
			open(`http://x/x/${id}`, id);
			expect(parseUrl()).toBeNull();
		}
	});

	it('focuses an extrasolar object from its id', () => {
		const view = applyFocus(baseView, { type: 'x', id: 'x-27424668', name: 'Proxima Centauri' });
		expect(serializeUrl(view).startsWith('/x/27424668/Proxima%20Centauri?at=')).toBe(true);
	});
});

describe('a planet in the URL', () => {
	function open(params: Record<string, string>, search = '') {
		page.params = params;
		page.url = new URL(`http://x/${search}`) as typeof page.url;
	}

	it('reads the planet route into the view, and not its name', () => {
		open({ id: '27424668', n: '1', name: 'Planet Nine Found' }, '?at=now,1,2,3');
		expect(parseUrl()).toMatchObject({
			type: 'x',
			id: 'x-27424668-b-1',
			name: '',
			latitude: 1,
			longitude: 2,
			zoom: 3,
			framed: 'link'
		});
	});

	it('reads no planet out of a bad number', () => {
		for (const n of ['0', '01', 'b', '1.5']) {
			open({ id: '27424668', n });
			expect(parseUrl(), n).toBeNull();
		}
	});

	it('writes the planet route back, with its name', () => {
		const view = applyFocus(baseView, { type: 'x', id: 'x-27424668-b-1', name: 'Proxima Cen b' });
		expect(serializeUrl(view)).toBe(
			'/x/27424668/b/1/Proxima%20Cen%20b?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43'
		);
	});
});

describe('figure pages', () => {
	const at = '?at=2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43';

	function visit(params: Record<string, string>, query = '') {
		Object.assign(page, {
			params,
			route: { id: '/g/[id]/f/[figure]/[[name]]' },
			url: new URL(`http://x/g/${params.id}/f/${params.figure}${query}`)
		});
	}

	it('writes a figure under its culture, with its name', () => {
		const view = applyGroup(baseView, 'culture-maya', 'Tortuga', { figure: '003' });
		expect(view.figure).toBe('003');
		expect(serializeUrl(view)).toBe(`/g/culture-maya/f/003/Tortuga${at}&focus=naif-10`);
	});

	it('writes a figure whose name it does not know yet with no name segment', () => {
		const view = applyGroup(baseView, 'culture-japanese', '', { figure: '05A-2' });
		expect(serializeUrl(view)).toBe(`/g/culture-japanese/f/05A-2${at}&focus=naif-10`);
	});

	it('reads a figure from its route, whatever the name segment says', () => {
		visit({ id: 'culture-modern_iau', figure: 'Ori', name: 'not-read' });
		const view = parseUrl();
		expect(view).toMatchObject({
			type: 'g',
			groupSlug: 'culture-modern_iau',
			figure: 'Ori',
			id: 'naif-10',
			name: ''
		});
		expect(serializeUrl({ ...view!, name: 'Orion' })).toMatch(
			/^\/g\/culture-modern_iau\/f\/Ori\/Orion\?at=/
		);
	});

	it('keeps the tab and the member the camera is on', () => {
		visit({ id: 'culture-maya', figure: 'ast-001' }, '?tab=members&focus=naif-399');
		expect(parseUrl()).toMatchObject({ figure: 'ast-001', tab: 'members', id: 'naif-399' });
	});

	it('names no view outside a culture, or for an unsafe segment', () => {
		visit({ id: 'star-giant', figure: 'Ori' });
		expect(parseUrl()).toBeNull();
		visit({ id: 'culture-maya', figure: 'a b' });
		expect(parseUrl()).toBeNull();
	});

	it('leaves the figure when the view leaves the page', () => {
		const open = applyGroup(baseView, 'culture-maya', 'Tortuga', { figure: '003' });
		expect(applyGroup(open, 'culture-maya', 'Maya').figure).toBeNull();
		expect(applyFocus(open, { type: 'b', id: 'naif-399', name: 'Earth' }).figure).toBeNull();
		expect(applyNav(open, 'naif-399', 'naif-499').figure).toBeNull();
	});
});

describe('pageSkyOf', () => {
	it('draws the culture of a figure page and aims at the figure', () => {
		expect(pageSkyOf('culture-chinese', true, '042')).toEqual({
			culture: 'chinese',
			figure: '042',
			opening: true,
			hidden: false
		});
	});

	it('draws a culture on its page, with nothing to aim at', () => {
		expect(pageSkyOf('culture-aztec', false)).toEqual({
			culture: 'aztec',
			figure: null,
			opening: false,
			hidden: false
		});
	});

	it('leaves every other page alone', () => {
		expect(pageSkyOf('star-giant', false)).toBeNull();
		expect(pageSkyOf('sky-orion', false)).toBeNull();
		expect(pageSkyOf(null, false)).toBeNull();
	});
});

describe('the north ref', () => {
	function open(url: string) {
		page.params = { type: 'b', id: '301' };
		page.route = { id: '/[type]/[id]/[[name]]' } as typeof page.route;
		page.url = new URL(url) as typeof page.url;
	}

	it('round-trips on a body page', () => {
		for (const ref of ['body', 'galactic', 'parent', 'parent-2']) {
			open(`http://x/b/301?at=now,1,2,3&north=${ref}`);
			const view = parseUrl()!;
			expect(view.north).toBe(ref);
			expect(serializeUrl(view)).toContain(`&north=${ref}`);
		}
	});

	it('names no id: an id, a step of 1 or 0 is no ref', () => {
		for (const ref of ['naif-399', 'parent-1', 'parent-0', 'parent-02', 'up']) {
			open(`http://x/b/301?north=${ref}`);
			expect(parseUrl()!.north).toBeNull();
		}
	});

	it('writes nothing for the default', () => {
		expect(serializeUrl(baseView)).not.toContain('north=');
	});

	it('rides along on a focus change, a group and a trip', () => {
		const view = { ...baseView, north: 'parent' };
		expect(serializeUrl(applyFocus(view, { type: 'b', id: 'naif-401', name: 'Phobos' }))).toContain(
			'&north=parent'
		);
		expect(serializeUrl(applyGroup(view, 'cat-moons', 'Moons'))).toContain('&north=parent');
		expect(serializeUrl(applyNav(view, 'naif-399', 'naif-499'))).toContain('&north=parent');
	});
});

describe('the camera angle', () => {
	function open(url: string) {
		page.params = { type: 'b', id: '499' };
		page.route = { id: '/[type]/[id]/[[name]]' } as typeof page.route;
		page.url = new URL(url) as typeof page.url;
	}

	it('round-trips to a tenth of a degree', () => {
		open('http://x/b/499?at=now,1,2,3&angle=62.5,-40');
		const view = parseUrl()!;
		expect([view.pitch, view.bearing]).toEqual([62.5, -40]);
		expect(serializeUrl({ ...view, pitch: 62.54, bearing: -40.01 })).toContain('&angle=62.5,-40.0');
	});

	it('reads a level view from anything else', () => {
		for (const raw of ['', '12', 'a,b', '1,2,3x']) {
			open(`http://x/b/499?at=now,1,2,3&angle=${raw}`);
			const view = parseUrl()!;
			expect([view.pitch, view.bearing]).toEqual([0, 0]);
		}
	});

	it('writes nothing for a level view', () => {
		expect(serializeUrl({ ...baseView, pitch: 0.01, bearing: -0.04 })).not.toContain('angle=');
	});
});

describe('the camera distance', () => {
	it('keeps a camera tens of metres over Mars where it was', () => {
		const zoom = 0.000226826123; // ~3392.4 km in scene units
		const view = { ...baseView, zoom };
		const written = serializeUrl(view).match(/at=[^,]*,[^,]*,[^,]*,([^&]*)/)![1];
		expect(Math.abs(Number(written) - zoom) / zoom).toBeLessThan(1e-8);
	});
});
