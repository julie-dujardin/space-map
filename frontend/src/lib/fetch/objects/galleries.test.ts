import { describe, expect, it } from 'vitest';
import {
	buildGalleries,
	CHART_PICTURE,
	EXOPLANETS_GALLERY,
	findGallery,
	imageCount,
	imageTitle,
	MAIN_GALLERY,
	pictureSlide,
	RINGS_GALLERY,
	shelfCount,
	slidePicture,
	withGalaxyHero
} from './galleries';
import type { ObjectImage } from './object-data';

function image(file: string, subject?: string | number): ObjectImage {
	return { file, source_url: `https://x/${file}`, kind: 'photo', variants: { s: 'webp' }, subject };
}

describe('buildGalleries', () => {
	it('returns nothing for a bundle with no pictures', () => {
		expect(buildGalleries(undefined, 'Saturn')).toEqual([]);
		expect(buildGalleries({}, 'Saturn')).toEqual([]);
	});

	it('leads with the object itself, named after it', () => {
		const galleries = buildGalleries({ images: [image('a.jpg')] }, 'Saturn');
		expect(galleries).toHaveLength(1);
		expect(galleries[0].key).toBe(MAIN_GALLERY);
		expect(galleries[0].title).toBe('Saturn');
	});

	it('puts the ring pictures on their own shelf, behind the object', () => {
		const galleries = buildGalleries(
			{ images: [image('a.jpg')], ring_images: [image('r.jpg')] },
			'Saturn'
		);
		expect(galleries.map((g) => g.key)).toEqual([MAIN_GALLERY, RINGS_GALLERY]);
		expect(galleries[1].images).toHaveLength(1);
	});

	// The panel's shelves read in the order the tab bar lists what they are
	// about, whatever order the exporter emitted them in.
	it('orders the aspect shelves the way the tabs are', () => {
		const galleries = buildGalleries(
			{
				images: [image('a.jpg')],
				ring_images: [image('r.jpg')],
				galleries: [
					{ key: 'moons', images: [image('m.jpg', 'naif-502')] },
					{ key: 'atmosphere', images: [image('at.jpg')] },
					{ key: 'features', images: [image('f.jpg', 14940)] }
				]
			},
			'Jupiter',
			undefined,
			(key) => ({ features: 'Features', moons: 'Moons' })[key]
		);
		expect(galleries.map((g) => g.key)).toEqual([
			MAIN_GALLERY,
			'features',
			'atmosphere',
			RINGS_GALLERY,
			'moons'
		]);
		expect(galleries[1].title).toBe('Features');
		expect(galleries[4].title).toBe('Moons');
	});

	// A collection's member shelves name a body, not an aspect, so no tab
	// orders them; they follow the aspects in the order they were exported.
	it('keeps the exporter order for member shelves, behind the aspects', () => {
		const galleries = buildGalleries(
			{
				galleries: [
					{ key: 'naif-502', subject: 'naif-502', images: [image('e.jpg')] },
					{ key: 'naif-501', subject: 'naif-501', images: [image('i.jpg')] },
					{ key: 'features', images: [image('f.jpg', 14940)] }
				]
			},
			'Moons'
		);
		expect(galleries.map((g) => g.key)).toEqual(['features', 'naif-502', 'naif-501']);
	});

	it("puts a tab's shelf behind the page's own pictures, as that tab's hero", () => {
		const galleries = buildGalleries(
			{
				images: [image('a.jpg')],
				galleries: [{ key: 'naif-599', subject: 'naif-599', images: [image('j.jpg')] }],
				tab_galleries: [{ key: EXOPLANETS_GALLERY, images: [image('x.jpg')] }]
			},
			'Planets',
			undefined,
			(key) => (key === EXOPLANETS_GALLERY ? 'Exoplanets' : undefined)
		);
		expect(galleries.map((g) => g.key)).toEqual([MAIN_GALLERY, EXOPLANETS_GALLERY, 'naif-599']);
		expect(galleries[1].title).toBe('Exoplanets');
		expect(galleries[1].tabHero).toBe(true);
		expect(galleries[2].tabHero).toBeUndefined();
	});

	it("names a member's shelf after the member, and links to it", () => {
		const galleries = buildGalleries(
			{ galleries: [{ key: 'naif-502', subject: 'naif-502', images: [image('e.jpg')] }] },
			'Ring Systems',
			(subject) => (subject === 'naif-502' ? 'Europa' : undefined)
		);
		expect(galleries[0].title).toBe('Europa');
		expect(galleries[0].subjectId).toBe('naif-502');
	});

	// The localized bundle can lag the global one; an unnamed shelf still has
	// to render, and its key is the least-wrong thing to show.
	it('falls back to the key when the subject has no name yet', () => {
		const galleries = buildGalleries(
			{ galleries: [{ key: 'naif-502', subject: 'naif-502', images: [image('e.jpg')] }] },
			'Ring Systems'
		);
		expect(galleries[0].title).toBe('naif-502');
	});

	it('drops an empty shelf rather than rendering a heading over nothing', () => {
		const galleries = buildGalleries(
			{ images: [image('a.jpg')], galleries: [{ key: 'moons', images: [] }] },
			'Jupiter'
		);
		expect(galleries).toHaveLength(1);
	});
});

describe('withGalaxyHero', () => {
	const hero = { ...image('hero/7.webp'), url: 'https://tiles/v1/gximg/hero/7.webp?v=t' };
	const survey = (file: string): ObjectImage => ({ ...image(file), survey: true });

	it('puts the survey picture after the photographs and before the survey cutouts', () => {
		const images = [survey('sdss.jpg'), image('a.jpg'), survey('dss.jpg'), image('b.jpg')];
		expect(withGalaxyHero(images, hero)?.map((i) => i.file)).toEqual([
			'a.jpg',
			'b.jpg',
			'hero/7.webp',
			'sdss.jpg',
			'dss.jpg'
		]);
	});

	it('leads with the survey picture where there is no photograph', () => {
		expect(withGalaxyHero([survey('sdss.jpg')], hero)?.[0]).toBe(hero);
		expect(withGalaxyHero(undefined, hero)).toEqual([hero]);
		expect(withGalaxyHero([], hero)).toEqual([hero]);
	});

	it('leaves the pictures as they are without a survey picture', () => {
		const images = [survey('sdss.jpg'), image('a.jpg')];
		expect(withGalaxyHero(images, null)).toBe(images);
		expect(withGalaxyHero(undefined, null)).toBeUndefined();
	});
});

describe('imageTitle', () => {
	it('prefers the reading language over the exported base title', () => {
		const img = { ...image('a.jpg'), title: 'Jupiter in true color' };
		expect(imageTitle(img, { 'a.jpg': 'Jupiter en couleurs réelles' })).toBe(
			'Jupiter en couleurs réelles'
		);
	});

	it('falls back to the base title, then the subject, then the filename', () => {
		expect(imageTitle({ ...image('a.jpg'), title: 'Great Red Spot' })).toBe('Great Red Spot');
		expect(imageTitle(image('a.jpg', 'naif-502'), undefined, () => 'Europa')).toBe('Europa');
		expect(imageTitle(image('Jupiter_OPAL_2024.png'))).toBe('Jupiter OPAL 2024');
	});

	// A title says what the picture is; the subject only says whose shelf it is on.
	it('lets a picture with both keep its own title', () => {
		const img = { ...image('a.jpg', 'naif-502'), title: 'Europa transiting Jupiter' };
		expect(imageTitle(img, undefined, () => 'Europa')).toBe('Europa transiting Jupiter');
	});
});

describe('imageCount', () => {
	it('counts every shelf, not just the first', () => {
		const galleries = buildGalleries(
			{
				images: [image('a.jpg'), image('b.jpg')],
				ring_images: [image('r.jpg')],
				galleries: [{ key: 'moons', images: [image('m.jpg', 'naif-502')] }]
			},
			'Saturn'
		);
		expect(imageCount(galleries)).toBe(4);
	});

	// The exporter keeps pooled shelves clear of the object's own pictures, but
	// the ring selection can repeat one — counting it twice overstates the page.
	it('counts a picture on two shelves once', () => {
		const galleries = buildGalleries(
			{ images: [image('a.jpg')], ring_images: [image('a.jpg')] },
			'Saturn'
		);
		expect(imageCount(galleries)).toBe(1);
	});

	it('is zero for a page with no pictures', () => {
		expect(imageCount([])).toBe(0);
	});
});

describe('findGallery', () => {
	const galleries = buildGalleries({ images: [image('a.jpg')] }, 'Saturn');

	it('resolves a key to its shelf', () => {
		expect(findGallery(galleries, MAIN_GALLERY)?.key).toBe(MAIN_GALLERY);
	});

	// A stale or foreign `&gal=` must fall back to the index, not throw.
	it('returns nothing for an unknown key or none at all', () => {
		expect(findGallery(galleries, 'moons')).toBeUndefined();
		expect(findGallery(galleries, null)).toBeUndefined();
	});
});

describe('the chart of a figure', () => {
	const chart = { slug: 'culture-maya', figure: '003', load: () => Promise.reject() };

	it('leads the main shelf, before the images', () => {
		const [main] = buildGalleries({ images: [image('a.jpg')], star_chart: chart }, 'Turtle');
		expect(main).toMatchObject({ key: MAIN_GALLERY, chart });
		expect(main.images).toHaveLength(1);
	});

	it('makes a shelf on a page with no image, and counts as a picture', () => {
		const galleries = buildGalleries({ star_chart: chart }, 'Turtle');
		expect(galleries).toEqual([{ key: MAIN_GALLERY, title: 'Turtle', images: [], chart }]);
		expect(imageCount(galleries)).toBe(1);
		expect(shelfCount(galleries[0])).toBe(1);
	});
});

describe('the slides of the viewer', () => {
	const chart = { slug: 'culture-maya', figure: '003', load: () => Promise.reject() };
	const images = [image('a.jpg'), image('b.jpg')];

	it('puts the chart first and keeps the index of each image', () => {
		const shelf = { images, chart };
		expect(pictureSlide(shelf, CHART_PICTURE)).toBe(0);
		expect(pictureSlide(shelf, 0)).toBe(1);
		expect(pictureSlide(shelf, 1)).toBe(2);
		expect([0, 1, 2].map((slide) => slidePicture(shelf, slide))).toEqual([CHART_PICTURE, 0, 1]);
	});

	it('counts the images alone on a shelf with no chart', () => {
		const shelf = { images };
		expect(pictureSlide(shelf, 1)).toBe(1);
		expect(slidePicture(shelf, 1)).toBe(1);
	});

	it('has no slide for a picture that the shelf does not hold', () => {
		expect(pictureSlide({ images }, CHART_PICTURE)).toBeNull();
		expect(pictureSlide({ images, chart }, 2)).toBeNull();
		expect(pictureSlide({ images: [], chart }, 0)).toBeNull();
		expect(pictureSlide({ images: [], chart }, CHART_PICTURE)).toBe(0);
	});
});
