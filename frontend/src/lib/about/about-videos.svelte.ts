/** The /about page's videos. Each has tiles for what is on screen and
 *  callouts for what the map does there, both by the video's time. */

import { bodyHref, featureHref, groupHref } from '#lib/state/page-href.ts';
import { CAT_DEBRIS, CAT_SATELLITES, CAT_SOLAR_SYSTEM } from '#lib/fetch/groups/registry.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { fetchFeatureDetail } from '#lib/fetch/nomenclature/details.ts';
import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
import { heroImage } from '#lib/fetch/objects/galleries.ts';
import { pickImageUrl } from '#lib/fetch/objects/images.ts';
import { activityFeed } from '#lib/state/activity.svelte.ts';
import { shortCount, type AboutFigures } from './about-figures.ts';
import orbitCounts from './orbit-counts.json';
import type { ObjectImage, ProbeEvent } from '#lib/fetch/objects/object-data.ts';

export interface Cue {
	/** Seconds into the video it shows from and until. */
	from: number;
	to: number;
	name: string;
	label: string;
	href: string;
	hero: () => Promise<string | undefined>;
}

export interface Callout {
	from: number;
	/** Long enough to read when left out. */
	to?: number;
	/** Undefined until the figures it quotes are in. Takes the video's time, for
	 *  a text that changes in place. */
	text: (time: number) => string | undefined;
}

export interface AboutVideo {
	title: string;
	/** The files are `/about/<file>-av1.mp4`, `-h264.mp4` and `-poster.webp`. */
	file: string;
	cues: Cue[];
	/** A callout starts a second after the one it replaces, or the fading one
	 *  makes a third for a moment. */
	callouts: Callout[];
}

const READ_SECONDS = 7;
/** The callouts' times keep to it; past it the newest win. */
const AT_ONCE = 2;

/** The callouts on screen at `time`, oldest first, with their text then. */
export function saidAt(video: AboutVideo, time: number): { callout: Callout; text: string }[] {
	return video.callouts
		.filter((c) => c.from <= time && time < (c.to ?? c.from + READ_SECONDS))
		.flatMap((callout) => {
			const text = callout.text(time);
			return text === undefined ? [] : [{ callout, text }];
		})
		.slice(-AT_ONCE);
}

const MARS = 'naif-499';
const VALLES_MARINERIS = 6288;
// Wikidata has no depth for it; NASA: https://science.nasa.gov/mars/valles-marineris/
const VALLES_MARINERIS_DEPTH_KM = 8;
const SATURN = 'naif-699';
const VOYAGER_2 = 'probe-49000448';
/** Flybys the probe's events do not list, from the kernels its computed figures use
 *  (Voyager_2.m05016u, jup365). */
const UNLISTED_FLYBYS_KM: Record<string, number> = { 'naif-502': 203_958 };
const SUN = 'naif-10';
const EARTH = 'naif-399';
const MOON = 'naif-301';
const OHM = 4417;
const RIMA_HADLEY = 5064;
const ARTEMIS_II = 'probe-121737217';
const FALCON = 'probe-39936001';
const JWST = 'probe-115347456';
const SOHO = 'probe-76357632';
const DSCOVR = 'probe-105070592';
const BREAKUPS = [
	'const-fengyun-1c-asat-debris',
	'const-iridium-33-debris',
	'const-cosmos-2251-debris',
	'const-cosmos-1408-debris'
] as const;
/** Satellites, debris and all objects catalogued so far, on each year's date
 *  in the Earth orbit video. Written by data/scripts/generate_orbit_counts.py. */
const ORBIT_YEARS = Object.entries(orbitCounts.years);
const YEAR_SECONDS = 1.5;
// The export has no eclipse figures; https://en.wikipedia.org/wiki/Solar_eclipse_of_August_2,_2027
const LONGEST_TOTALITY = '6 minutes 23 seconds';

type Span = [number, number];
const END = Infinity;

type Pictured = { images?: ObjectImage[]; galleries?: { images?: ObjectImage[] }[] };

async function lead(detail: Promise<{ global?: Pictured | null }>) {
	const img = heroImage((await detail).global);
	return img ? pickImageUrl(img, 300) : undefined;
}

const body = ([from, to]: Span, id: string, name: string, label: string): Cue => ({
	from,
	to,
	name,
	label,
	href: bodyHref(id, name),
	hero: () => lead(fetchObjectDetail(id))
});
const feature = (
	[from, to]: Span,
	bodyId: string,
	id: number,
	name: string,
	label: string
): Cue => ({
	from,
	to,
	name,
	label,
	href: featureHref(bodyId, id, name),
	hero: () => lead(fetchFeatureDetail(bodyId, id))
});
const group = ([from, to]: Span, slug: string, name: string, label: string): Cue => ({
	from,
	to,
	name,
	label,
	href: groupHref(slug, name),
	hero: () => lead(fetchGroupDetail(slug))
});

const n = (value: number | undefined) => (value === undefined ? undefined : shortCount(value));
const m = (value: number | undefined) =>
	value === undefined ? undefined : String(Number(value.toPrecision(2)));
const quote = (parts: TemplateStringsArray, ...values: (string | undefined)[]) =>
	values.every((v) => v !== undefined)
		? parts.reduce((out, part, i) => out + values[i - 1] + part)
		: undefined;
const km = (value: number | undefined) => value?.toLocaleString('en');
const plain = (text: string) => () => text;

const day = (iso: string | undefined) =>
	iso &&
	new Date(iso).toLocaleDateString('en-GB', {
		day: 'numeric',
		month: 'long',
		year: 'numeric',
		timeZone: 'UTC'
	});

/** The tour first. Call it in a component: it fetches the figures it quotes. */
export function aboutVideos(figures: () => AboutFigures | undefined): AboutVideo[] {
	return [tour(figures), voyager2(), earthMoon(), eclipse(), earthOrbit()];
}

/** From Curiosity's arm to outside the Milky Way. */
function tour(figures: () => AboutFigures | undefined): AboutVideo {
	let saturnMoons = $state<number>();
	fetchObjectDetail(SATURN).then((d) => (saturnMoons = d.global?.moon_count));

	let canyonWidth = $state<number>();
	fetchFeatureDetail(MARS, VALLES_MARINERIS).then(
		({ global }) => (canyonWidth = global?.wikidata?.width?.value)
	);

	return {
		title: 'From Curiosity to the Milky Way',
		file: 'tour',
		// Read off the render of `tour` (scenarios/tour.ts), whose legs set these
		// times; a new render of it needs them checked again. What holds the others
		// comes first.
		cues: [
			body([0, 66], MARS, 'Mars', 'Planet'),
			feature([0, 22], MARS, 2071, 'Gale', 'Crater'),
			body([0, 22], 'probe-100265984', 'Curiosity', 'Rover'),
			feature([42, 47], MARS, VALLES_MARINERIS, 'Valles Marineris', 'Canyon system'),
			body([47, 66], 'naif-401', 'Phobos', 'Moon'),
			group([68, 82], 'class-MBA', 'Main belt', 'Asteroids'),
			body([68, 73], 'spkid-20000004', '4 Vesta', 'Asteroid'),
			body([68, 79], 'naif-2000001', 'Ceres', 'Dwarf planet'),
			body([82, 100], SATURN, 'Saturn', 'Planet'),
			body([89, 100], 'naif-618', 'Pan', 'Moon'),
			body([100, 118], 'naif-999', 'Pluto', 'Dwarf planet'),
			body([102, 112], 'naif-901', 'Charon', 'Moon'),
			body([102, 118], 'probe-104804352', 'New Horizons', 'Probe'),
			body([134, END], 'x-74489380', 'Milky Way', 'Galaxy'),
			group([118, 139], CAT_SOLAR_SYSTEM, 'Solar System', 'Planetary system')
		],
		callouts: [
			{ from: 3.5, text: () => quote`${n(figures()?.craftModels)} spacecraft 3D models` },
			{
				from: 3.5,
				text: () => quote`Historical positions for ${n(figures()?.spacecraft)} spacecraft`
			},
			{
				from: 11.5,
				text: () =>
					quote`Imagery for landing sites: up to ${m(figures()?.siteColourM)}m per pixel (color), ${m(figures()?.siteHeightM)}m per pixel (height)`
			},
			{ from: 16, text: plain('Data-driven atmospheric rendering') },
			{ from: 21, to: 27, text: plain('Terrain self-shadowing') },
			{ from: 24, to: 28, text: plain('Smooth blend of imagery from ground level to space') },
			{
				from: 28,
				to: 34,
				text: () =>
					quote`${m(figures()?.marsDetailM)}m per pixel global Mars texture (MRO CTX) with level-of-detail streaming`
			},
			{ from: 29, to: 37, text: plain('Surface feature names from IAU') },
			{ from: 35, to: 47, text: plain('System-scale lighting with sunsets, eclipses, and more') },
			{
				from: 42,
				to: 48,
				text: () =>
					quote`Valles Marineris: one of the largest canyons in the solar system. Up to ${km(VALLES_MARINERIS_DEPTH_KM)}km deep, ${km(canyonWidth)}km across`
			},
			{ from: 54, text: plain("Mars's red light shines onto Phobos's night side") },
			{
				from: 57,
				text: () => quote`3D models for ${n(figures()?.shapedBodies)} moons, asteroids, and comets`
			},
			{
				from: 68,
				text: () => {
					const f = figures();
					return quote`${n(f && f.asteroids + f.comets)} asteroids and comets, all clickable and drawn in real time along their orbit`;
				}
			},
			{
				from: 83,
				text: () =>
					quote`${n(figures()?.moons)} moons in the solar system, including ${n(saturnMoons)} orbiting Saturn`
			},
			{
				from: 85,
				text: () => quote`${n(figures()?.ringedWorlds)} ring systems in the solar system`
			},
			{
				from: 91,
				to: 96,
				text: plain("Ringshine on Saturn's night side, ring shadows on the day side")
			},
			{ from: 94, text: plain("Saturn's moon Pan orbiting inside a gap in the rings") },
			{ from: 103, text: plain("New Horizons' 2015 Pluto flyby") },
			{ from: 113, to: 118, text: plain("Pluto's very faint atmosphere") },
			{
				from: 119,
				text: () =>
					quote`${n(figures()?.solarObjects)} objects in the solar system, in one continuous zoom`
			},
			{
				from: 129,
				to: 139,
				text: plain(
					'The edge of the solar system: Kuiper Belt, Pioneers, Voyagers, non-periodic comets'
				)
			},
			{
				from: 140,
				text: () =>
					quote`${n(figures()?.stars)} stars from Gaia DR4 & Hipparcos: also all clickable`
			},
			{
				from: 144,
				text: () => {
					const f = figures();
					return quote`${n(f && f.starSystems + f.starClusters)} star systems & star clusters`;
				}
			},
			{ from: 148, text: () => quote`${n(figures()?.nebulae)} dust clouds & nebulae` },
			{ from: 155, to: Infinity, text: plain('Volumetric 3D model of the Milky Way') }
		]
	};
}

/** Height over the cloud tops or the ground at a flyby of the target: the
 *  sources' figure, else the kernels', else `unlisted`. */
function closest(
	events: ProbeEvent[] | undefined,
	target: string,
	unlisted?: number
): number | undefined {
	const event = events?.find(
		(e) => e.type === 'flyby' && `${e.target?.primary_type}-${e.target?.primary_id}` === target
	);
	const value =
		event?.stated?.closest_approach_altitude_km ??
		event?.computed?.closest_approach_altitude_km ??
		unlisted;
	return typeof value === 'number' ? Number(value.toPrecision(3)) : undefined;
}

/** Launch to today, by Jupiter, Saturn, Uranus and Neptune. */
function voyager2(): AboutVideo {
	let flybys = $state<ProbeEvent[]>();
	fetchObjectDetail(VOYAGER_2).then((d) => (flybys = d.global?.events?.items));

	/** "Flyby" for moons, "gravity assist" for planets. */
	const pass = (what: string, id: string) => () =>
		quote`${what}, ${km(closest(flybys, id, UNLISTED_FLYBYS_KM[id]))}km away at the closest point`;

	return {
		title: 'Voyager 2 Grand Tour',
		file: 'voyager2',
		// Read off the render of `voyager2` (scenarios/voyager2.ts), whose legs set
		// these times. What holds the others comes first.
		cues: [
			body([0, END], VOYAGER_2, 'Voyager 2', 'Probe'),
			body([0, 8], EARTH, 'Earth', 'Planet'),
			body([19, 41], 'naif-599', 'Jupiter', 'Planet'),
			body([21, 26], 'naif-503', 'Ganymede', 'Moon'),
			body([27, 32], 'naif-502', 'Europa', 'Moon'),
			body([52, 71], SATURN, 'Saturn', 'Planet'),
			body([82, 101], 'naif-799', 'Uranus', 'Planet'),
			body([89, 94], 'naif-705', 'Miranda', 'Moon'),
			body([113, 129], 'naif-899', 'Neptune', 'Planet'),
			body([128, 135], 'naif-801', 'Triton', 'Moon'),
			group([136, 150], CAT_SOLAR_SYSTEM, 'Solar System', 'Planetary system'),
			body([150, END], SUN, 'Sun', 'Star')
		],
		callouts: [
			{ from: 1, text: plain('Leaving Earth after launch from a Titan III rocket') },
			{ from: 21, to: 27, text: pass('Ganymede flyby', 'naif-503') },
			{ from: 27, to: 33, text: pass('Europa flyby', 'naif-502') },
			{ from: 32, text: pass('Jupiter gravity assist', 'naif-599') },
			{ from: 60, text: pass('Saturn gravity assist', SATURN) },
			{ from: 73, text: plain('Only Voyager 2 continues on to Uranus & Neptune gravity assists') },
			{ from: 89, to: 95, text: pass('Miranda flyby', 'naif-705') },
			{ from: 93, text: pass('Uranus gravity assist', 'naif-799') },
			{ from: 119, text: pass('Neptune gravity assist', 'naif-899') },
			{ from: 128, text: pass('Triton flyby', 'naif-801') },
			// The HUD reaches 2012.
			{ from: 143, text: plain('Voyager 1 & 2 cross the heliopause') },
			{
				from: 152,
				to: END,
				text: () =>
					quote`Last Voyager 2 contact: ${day(activityFeed()?.objects[VOYAGER_2]?.last_contact)}`
			}
		]
	};
}

/** 6 April 2026: sunrise from orbit, the ISS, Artemis II's earthset, a pass
 *  over the Moon down to Apollo 15. */
function earthMoon(): AboutVideo {
	let orion = $state<ProbeEvent[]>();
	fetchObjectDetail(ARTEMIS_II).then((d) => (orion = d.global?.events?.items));
	let falcon = $state<ProbeEvent[]>();
	fetchObjectDetail(FALCON).then((d) => (falcon = d.global?.events?.items));

	return {
		title: 'Earth to the Moon, 6 April 2026',
		file: 'earth-moon',
		// Read off the render of `earth-moon` (scenarios/earth-moon.ts).
		cues: [
			body([0, 29], EARTH, 'Earth', 'Planet'),
			body([12, 25], 'norad_satcat-25544', 'International Space Station', 'Space station'),
			body([29, 50], ARTEMIS_II, 'Artemis II', 'Crewed mission'),
			body([28, END], MOON, 'Moon', 'Natural satellite'),
			body([50, 66], EARTH, 'Earth', 'Planet'),
			feature([50, 64], MOON, OHM, 'Ohm', 'Crater'),
			feature([100, 117], MOON, RIMA_HADLEY, 'Rima Hadley', 'Rille'),
			body([108, END], FALCON, 'Apollo 15 Falcon', 'Lunar module')
		],
		callouts: [
			{ from: 1, text: plain('Sunrise from low Earth orbit') },
			{
				from: 30,
				to: 37,
				text: () =>
					quote`Artemis II lunar flyby, ${km(closest(orion, MOON))}km away at the closest point`
			},
			{
				from: 51,
				to: 64,
				text: plain('Earthset over Ohm crater from Orion, as in NASA\'s "Peeking at Earth"')
			},
			{ from: 68, text: plain("One low pass over the Moon's near side") },
			{
				from: 110,
				to: END,
				text: () =>
					quote`Apollo 15's lunar module Falcon, landed on ${day(falcon?.find((e) => e.type === 'landing')?.date)}`
			}
		]
	};
}

/** The Moon's shadow from space, then over North Africa. */
function eclipse(): AboutVideo {
	return {
		title: 'Total solar eclipse, 2 August 2027',
		file: 'eclipse-2027',
		// Read off the render of `eclipse-2027` (scenarios/eclipse-2027.ts).
		cues: [
			body([0, END], EARTH, 'Earth', 'Planet'),
			body([0, END], MOON, 'Moon', 'Natural satellite'),
			body([0, 19], SUN, 'Sun', 'Star')
		],
		callouts: [
			{ from: 1, to: 12, text: plain("Sun, Moon, and Earth placed from JPL's DE440 ephemeris") },
			{ from: 13, to: 18, text: plain('Totality from 2,300km above the Atlantic') },
			{ from: 19, text: plain("The Moon's umbra reaches the Earth at 08:23 UTC") },
			{
				from: 33,
				text: plain(`Longest totality: ${LONGEST_TOTALITY}, near Luxor`)
			}
		]
	};
}

/** Satellites and debris on 4 October of each year from 1959, then out to L1 and L2. */
function earthOrbit(): AboutVideo {
	const members = $state<Record<string, number | undefined>>({});
	for (const slug of BREAKUPS)
		fetchGroupDetail(slug).then((d) => (members[slug] = d.global?.member_count));
	const [fengyun, iridium, cosmos2251, cosmos1408] = BREAKUPS;
	const pieces = (...slugs: string[]) =>
		slugs.every((s) => members[s] !== undefined)
			? km(slugs.reduce((sum, s) => sum + (members[s] ?? 0), 0))
			: undefined;

	return {
		title: 'Earth orbit, 1959 to today',
		file: 'earth-orbit',
		// Read off the render of `earth-orbit` (scenarios/earth-orbit.ts): one
		// year per 1.5 s, 1972 left out, 2026 from 99 s.
		cues: [
			body([0, 108], EARTH, 'Earth', 'Planet'),
			group([0, 107], CAT_SATELLITES, 'Satellites', 'Category'),
			group([0, 107], CAT_DEBRIS, 'Debris', 'Category'),
			body([109, END], JWST, 'JWST', 'Space telescope'),
			body([108, END], SOHO, 'SOHO', 'Solar observatory'),
			body([108, END], DSCOVR, 'DSCOVR', 'Earth observation')
		],
		callouts: [
			{
				from: 0.5,
				to: 103,
				text: (time) => {
					const at = Math.min(Math.floor(time / YEAR_SECONDS), ORBIT_YEARS.length - 1);
					const [year, [satellites, debris, total]] = ORBIT_YEARS[at];
					return `${year}: ${km(satellites)} satellites and ${km(debris)} pieces of debris in orbit, ${km(total)} catalogued in total`;
				}
			},
			// The count holds one of the two slots. Each box below holds two events, each in its year.
			{
				from: 70.5,
				to: 80,
				text: (time) =>
					time < 73.5
						? quote`January 2007: Fengyun-1C anti-satellite test, ${pieces(fengyun)} pieces of debris`
						: quote`February 2009: Iridium 33 and Cosmos 2251 collision, ${pieces(iridium, cosmos2251)} pieces of debris`
			},
			{
				from: 90,
				to: 98,
				text: (time) =>
					time < 93
						? `November 2019: first Starlink production launch, ${km(orbitCounts.starlink['2020'])} in orbit by October 2020`
						: quote`November 2021: Cosmos 1408 anti-satellite test, ${pieces(cosmos1408)} pieces of debris`
			},
			{
				from: 108,
				to: END,
				text: plain(
					'Orbit trails at the Earth–Sun L1 and L2 points, drawn in the rotating Earth–Sun frame'
				)
			}
		]
	};
}
