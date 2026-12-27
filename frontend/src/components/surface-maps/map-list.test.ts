import { describe, expect, it } from 'vitest';
import type { MappedWorld, SurfaceMapEntry } from '#lib/fetch/surface-maps.ts';
import { craftPill, mapsOfCraft } from './craft-maps';
import {
	groupWorlds,
	mapName,
	mapsByKind,
	mapsLine,
	matchWorld,
	observerLine,
	worldInView
} from './map-list';

const NAMES: Record<string, string> = {
	'naif-299': 'Venus',
	'naif-499': 'Mars',
	'naif-501': 'Io',
	'naif-599': 'Jupiter',
	'spkid-1': 'Ceres',
	'x-1-b-1': 'Planet b',
	'probe-1': 'Magellan',
	'group:sentinel': 'Sentinel'
};
const nameOf = (subject: string) => NAMES[subject] ?? '';

const standard = (id: string): SurfaceMapEntry => ({ id, role: 'default' });
const observers = [{ id: 'probe-1', instrument: 'SAR' }];
const usgs: SurfaceMapEntry = { id: 'usgs', role: 'alternate', observers };
const emissivity: SurfaceMapEntry = {
	id: 'emissivity',
	role: 'layer',
	kind: 'fields',
	name: 'emissivity',
	observers: [{ id: 'probe-1' }]
};
const elevation: SurfaceMapEntry = {
	id: 'elevation',
	role: 'layer',
	kind: 'relief',
	name: 'elevation',
	observers: [{ group: 'sentinel', partial: true }, { id: 'probe-1' }]
};
const venus: MappedWorld = {
	bodyId: 'naif-299',
	standard: standard('naif-299'),
	choices: [emissivity, usgs]
};
const mars: MappedWorld = {
	bodyId: 'naif-499',
	standard: standard('naif-499'),
	choices: [elevation]
};
const world = (bodyId: string): MappedWorld => ({
	bodyId,
	standard: standard(bodyId),
	choices: [{ id: 'other', role: 'alternate' }]
});

describe('the names of maps', () => {
	it('names the default, an alternate and a layer', () => {
		expect(mapName(venus, venus.standard!)).toBe('Default');
		expect(mapName(venus, usgs)).toBe('Alternative');
		expect(mapName(venus, emissivity)).toBe('Emissivity');
	});

	it('names a layer that this build does not know by its slug', () => {
		const map: SurfaceMapEntry = { id: 'new', role: 'layer', kind: 'new', name: 'crater-age' };
		const newer = { ...venus, choices: [map] };
		expect(mapName(newer, map)).toBe('Crater age');
		expect(mapsByKind(newer).flatMap((group) => group.maps)).toContain(map);
	});

	it('numbers maps of one name', () => {
		const second: SurfaceMapEntry = { id: 'second', role: 'alternate' };
		const both = { ...venus, choices: [usgs, second] };
		expect(both.choices.map((map) => mapName(both, map))).toEqual([
			'Alternative 1',
			'Alternative 2'
		]);
	});

	it('names the craft and its instrument, a partial one last', () => {
		expect(observerLine(usgs, nameOf)).toBe('Magellan · SAR');
		expect(observerLine(elevation, nameOf)).toBe('Magellan, Sentinel');
	});
});

describe('the lists', () => {
	it('puts the default and its alternates before the kinds', () => {
		expect(mapsByKind(venus).map(({ label, maps }) => [label, maps.length])).toEqual([
			['', 2],
			['Physical fields', 1]
		]);
	});

	it('groups worlds by system', () => {
		const worlds = [world('x-1-b-1'), world('spkid-1'), world('naif-501'), mars, venus];
		const groups = groupWorlds(worlds, nameOf, 'en');
		expect(groups.map((group) => [group.label, group.worlds.length])).toEqual([
			['Inner planets', 2],
			['Jupiter', 1],
			['Dwarf planets and asteroids', 1],
			['Exoplanets', 1]
		]);
	});

	it('finds the world that a craft is at', () => {
		const parents: Record<string, string> = { 'probe-1': 'naif-4', 'naif-4': 'naif-10' };
		expect(worldInView([venus, mars], 'probe-1', (id) => parents[id])).toBe(mars);
		expect(worldInView([venus, mars], 'naif-10', (id) => parents[id])).toBeUndefined();
	});

	it('finds a world by its name or by that of a map', () => {
		expect(matchWorld(mars, 'mar', nameOf)).toBe(true);
		expect(matchWorld(mars, 'elev', nameOf)).toBe(true);
		expect(matchWorld(mars, 'venus', nameOf)).toBe(false);
	});

	it('names the changed map in view, else counts', () => {
		const chosen = { 'naif-499': 'elevation' };
		expect(mapsLine([venus, mars], mars, chosen, nameOf)).toBe('Mars · Elevation');
		expect(mapsLine([venus, mars], venus, chosen, nameOf)).toBe('1 changed');
		expect(mapsLine([venus, mars], venus, {}, nameOf)).toBe('2 worlds');
	});
});

describe('craftPill', () => {
	const one = mapsOfCraft([mars], 'probe-1');
	const several = mapsOfCraft([venus], 'probe-1');

	it('gives a craft with no map to choose nothing', () => {
		expect(mapsOfCraft([venus, mars], 'probe-2')).toEqual([]);
	});

	it('has two plain segments for one map', () => {
		const pill = craftPill(one, { craft: 'Magellan' }, {}, nameOf);
		expect(pill.label).toBe('Mars');
		expect(pill.options.map((option) => option.label)).toEqual(['Default', 'Magellan · Elevation']);
		expect(pill.options[1].menu).toBeUndefined();
		expect(pill.value).toBeUndefined();
	});

	it('opens the maps where there are several, and names the one on show', () => {
		const idle = craftPill(several, { craft: 'Magellan' }, {}, nameOf).options[1];
		expect(idle.label).toBe('Magellan');
		expect(idle.menu).toHaveLength(1);
		const short = craftPill(several, { craft: 'Magellan', short: 'VRM' }, {}, nameOf).options[1];
		expect([short.label, short.shortLabel]).toEqual(['Magellan', 'VRM']);
		const pill = craftPill(several, { craft: 'Magellan' }, { 'naif-299': 'usgs' }, nameOf);
		expect(pill.options[1].shortLabel).toBe('Alternative');
		expect(pill.value).toBe(pill.options[1].value);
		expect(pill.options[1].menu![0].items.map((item) => item.selected)).toEqual([false, true]);
	});

	it('groups the maps of several worlds', () => {
		const pill = craftPill(
			mapsOfCraft([venus, mars], 'probe-1'),
			{ craft: 'Magellan' },
			{},
			nameOf
		);
		expect(pill.label).toBe('Surface maps');
		expect(pill.options[1].menu!.map((group) => group.label)).toEqual(['Venus', 'Mars']);
	});

	it('presses neither segment on a map of another craft', () => {
		const foreign = { ...mars, choices: [elevation, { ...usgs, observers: undefined }] };
		const maps = mapsOfCraft([foreign], 'probe-1');
		expect(craftPill(maps, { craft: 'Magellan' }, { 'naif-499': 'usgs' }, nameOf).value).toBe(
			'other'
		);
	});
});
