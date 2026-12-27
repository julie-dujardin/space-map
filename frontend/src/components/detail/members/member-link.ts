/**
 * What a member row shows. Where it goes is the shared link routing in
 * `focus-link`, since the three lists carry the same group / feature / body
 * split every other drawer link does.
 */
import { memberEntryKey, type NotableMemberEntry } from '#lib/fetch/objects/object-data.ts';
import type { LocalizedGroupData } from '#lib/fetch/groups/details.ts';
import { yearLabel } from '#lib/format/date.ts';
import { diameterReading, type Reading } from '#lib/format/readings.ts';

/** The row's label: the locale's override, else the exported English name.
 *  Keyed the way the export writes the map — group slug, then feature, then id,
 *  with the name backstopping an entry that has no page of its own. */
export function memberDisplayName(
	entry: NotableMemberEntry,
	localizedNames?: Record<string, string>
): string {
	return localizedNames?.[memberEntryKey(entry)] ?? entry.name;
}

/** Where an entry is, for a feature that opens the page of a group: that page
 *  has another name. */
export function memberSite(
	entry: NotableMemberEntry,
	localizedDescriptions?: Record<string, string>
): string | undefined {
	if (entry.feature_id == null || !entry.group) return undefined;
	return localizedDescriptions?.[memberEntryKey(entry)];
}

/** The members of the Satellite Systems page by the names of their own pages
 *  ("Jupiter system"), as an override map over every entry: their `name` is
 *  the planet's, which older clients read, and English has no localized map.
 *  An export without system names leaves the planets' names. */
export function systemMemberNames(
	members: NotableMemberEntry[] | undefined,
	localized: LocalizedGroupData | null | undefined
): Record<string, string> | undefined {
	if (!members) return localized?.notable_member_names;
	return Object.fromEntries(
		members.map((entry) => {
			const key = memberEntryKey(entry);
			const name =
				localized?.member_system_names?.[key] ??
				entry.system_name ??
				localized?.notable_member_names?.[key] ??
				entry.name;
			return [key, name];
		})
	);
}

/** The right-hand column of a member row. */
export interface MemberFigures {
	diameter?: Reading;
	year?: string;
}

/** A diameter as the member lists write it, of the body `self`. A list mixes
 *  stars and planets, so it reads on the ladder of the lineup beside it. */
export function memberDiameter(km: number, self?: string): Reading {
	return diameterReading(km, { self });
}

/** The entry's diameter in km. With no diameter, twice the mean of its radii. */
export function entryDiameterKm(entry: NotableMemberEntry): number | undefined {
	if (entry.diameter_km != null) return entry.diameter_km;
	const r = entry.radii;
	return r ? (2 * (r.a + r.b + r.c)) / 3 : undefined;
}

/** The year of the entry's date, which deployed files still have as `first_obs`. */
export function entryYear(entry: NotableMemberEntry): string | undefined {
	const year = parseInt(entry.date ?? entry.first_obs ?? '', 10);
	return Number.isFinite(year) ? yearLabel(year) : undefined;
}

/** The entry's diameter and the year of its date. */
export function entryFigures(entry: NotableMemberEntry): MemberFigures {
	const km = entryDiameterKm(entry);
	return {
		diameter: km === undefined ? undefined : memberDiameter(km, entry.id),
		year: entryYear(entry)
	};
}
