/** The map pill of a spacecraft in focus: the default, or a map that it made. */

import GlobeIcon from '@lucide/svelte/icons/globe';
import SatelliteIcon from '@lucide/svelte/icons/satellite';
import type { MappedWorld, SurfaceMapEntry } from '#lib/fetch/surface-maps.ts';
import { chosenMap } from '#lib/fetch/surface-maps.ts';
import { layerHint } from '#lib/format/surface-map.ts';
import * as m from '#lib/paraglide/messages.js';
import type { PillOption } from '../map-pill/pill-option';
import { mapName, type ChosenMaps, type NameOf } from './map-list';

/** A map on a world. */
export interface PlacedMap {
	world: MappedWorld;
	map: SurfaceMapEntry;
}

/** The maps that the craft observed, but for the defaults. */
export function mapsOfCraft(worlds: readonly MappedWorld[], craftId: string): PlacedMap[] {
	return worlds.flatMap((world) =>
		world.choices
			.filter((map) => map.observers?.some((observer) => observer.id === craftId))
			.map((map) => ({ world, map }))
	);
}

/** Undefined stands for the default. */
export type CraftPick = PlacedMap | undefined;

export interface CraftPill {
	label: string;
	options: PillOption<CraftPick | 'other'>[];
	value: CraftPick | 'other';
}

/**
 * The pill of `maps`, the maps of one craft. Its second segment names the map
 * on show; with several maps it opens a menu of them. The value is `other`
 * while a world has a map that another craft made. `craft` is the name of the
 * craft, and `short` the one for a phone.
 */
export function craftPill(
	maps: readonly PlacedMap[],
	{ craft, short = craft }: { craft: string; short?: string },
	chosen: ChosenMaps,
	nameOf: NameOf
): CraftPill {
	const worlds = [...new Set(maps.map(({ world }) => world))];
	const shown = maps.find(({ world, map }) => chosenMap(world, chosen) === map);
	const named = shown ?? (maps.length === 1 ? maps[0] : undefined);
	const name = named && mapName(named.world, named.map);
	const standard: PillOption<CraftPick | 'other'> = {
		value: undefined,
		label: m.surface_maps_default(),
		description: m.surface_maps_default(),
		Icon: GlobeIcon
	};
	const long = [craft, name].filter(Boolean).join(' · ');
	const hint = named?.map.name && layerHint(named.map.name);
	return {
		label: (worlds.length === 1 && nameOf(worlds[0].bodyId)) || m.surface_maps_title(),
		options: [
			standard,
			{
				value: named ?? maps[0],
				label: long,
				shortLabel: name ?? short,
				description: hint ? `${long}: ${hint}` : long,
				Icon: SatelliteIcon,
				menu:
					maps.length < 2
						? undefined
						: worlds.map((world) => ({
								label: worlds.length > 1 ? nameOf(world.bodyId) : undefined,
								items: maps
									.filter((placed) => placed.world === world)
									.map((placed) => ({
										value: placed,
										label: mapName(world, placed.map),
										selected: chosenMap(world, chosen) === placed.map
									}))
							}))
			}
		],
		value: shown ?? (worlds.some((world) => chosenMap(world, chosen)) ? 'other' : undefined)
	};
}
