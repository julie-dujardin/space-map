import type { Stat } from '../kit/StatCard.svelte';
import { collectorOf } from '#lib/charts/telescope-plot.ts';
import type { ActivityFile } from '#lib/fetch/activity.ts';
import type { FeatureGlobalData } from '#lib/fetch/nomenclature/details.ts';
import type {
	DishSignals,
	ObservatoryIndex,
	ObservatoryPlace
} from '#lib/fetch/nomenclature/observatories.ts';
import { formatLastContact } from '#lib/format/contact.ts';
import { formatIsoDate, yearLabel } from '#lib/format/date.ts';
import { formatMoreCount, formatNumber, formatQuantity } from '#lib/format/quantities.ts';
import * as m from '#lib/paraglide/messages.js';

const MAX_CARDS = 3;
/** The largest lens ever used, at Yerkes [m]. Anything larger has a mirror. */
const LARGEST_LENS_M = 1.02;
const LIVE_DOT = 'bg-emerald-400';
const ENDED_DOT = 'bg-muted-foreground';
/** A pass older than this in the feed is over. */
const LIVE_MS = 20 * 60_000;

function apertureLabel(place: Pick<ObservatoryPlace, 'kind' | 'light'>, metres: number): string {
	const collector = collectorOf(place);
	if (collector === 'dish') return m.telescope_dish();
	if (collector === 'mirror' && metres > LARGEST_LENS_M) return m.telescope_mirror();
	return m.telescope_aperture();
}

/** The last time dish `id` heard each spacecraft, by the live feed. */
function heardBy(id: string, feed: ActivityFile | null) {
	return Object.entries(feed?.objects ?? {})
		.flatMap(([craft, { seen }]) =>
			(['dsn', 'dsn-bot'] as const).flatMap((network) => {
				const last = seen[network];
				return last?.dish === id ? [{ craft, network, at: last.last_contact }] : [];
			})
		)
		.sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}

function signalCards(
	id: string,
	signals: DishSignals,
	index: ObservatoryIndex,
	feed: ActivityFile | null
): Stat[] {
	const heard = heardBy(id, feed);
	const live = heard.filter(
		(h) => h.network === 'dsn' && Date.now() - Date.parse(h.at) < LIVE_MS && index.objects[h.craft]
	);
	const latest = heard[0];
	const last: Stat =
		live.length > 0
			? {
					label: m.dish_listening(),
					value: index.objects[live[0].craft],
					dot: LIVE_DOT,
					note: live.length > 1 ? formatMoreCount(live.length - 1) : undefined
				}
			: {
					label: m.dish_last_signal(),
					value: formatLastContact(
						latest && latest.at.slice(0, 10) >= signals.last
							? { last_contact: latest.at, precision: 'second' }
							: { last_contact: signals.last, precision: 'day' }
					)
				};
	const since = index.signals?.since.slice(0, 4);
	return [
		last,
		{
			label: m.category_name_spacecraft(),
			value: formatNumber(signals.spacecraft.length),
			note: since && m.dish_heard_since({ year: since })
		}
	];
}

/** The cards of an observatory, a ground station or a telescope. `index` is
 *  null with an export that has none; the size and dates then show alone. */
export function observatoryStats(
	id: string,
	detail: FeatureGlobalData,
	index: ObservatoryIndex | null,
	feed: ActivityFile | null
): Stat[] {
	const place = index?.places[id];
	const light = { kind: detail.kind, light: place?.light };
	const out: Stat[] = [];
	if (detail.aperture_m)
		out.push({
			label: apertureLabel(light, detail.aperture_m),
			value: formatQuantity({ value: detail.aperture_m, unit: 'metre' })
		});
	if (detail.first_light)
		out.push({
			label: m.telescope_first_light(),
			value: formatIsoDate(detail.first_light, 'short')
		});
	if (detail.ended)
		out.push({
			label: m.group_label_closed(),
			value: formatIsoDate(detail.ended, 'short'),
			dot: ENDED_DOT
		});
	if (!place || !index) return out;
	if (place.signals) out.push(...signalCards(id, place.signals, index, feed));

	const age: Stat | null = place.closed
		? {
				label: m.group_label_closed(),
				value: yearLabel(place.closed),
				dot: ENDED_DOT,
				note:
					place.opened !== undefined
						? m.observatory_opened_year({ year: yearLabel(place.opened) })
						: undefined
			}
		: place.opened !== undefined && !detail.first_light
			? { label: m.group_label_opened(), value: yearLabel(place.opened) }
			: null;
	// A count names its kind and says what it counts.
	const found: Stat[] = [];
	if (place.asteroids)
		found.push({
			label: m.category_name_asteroids(),
			value: formatNumber(place.asteroids.n),
			note: m.observatory_numbered()
		});
	const comets =
		place.comets && m.observatory_comets_named({ names: place.comets.names.join(', ') });
	if (place.comets)
		found.push({
			label: m.category_name_comets(),
			value: formatNumber(place.comets.n),
			note: comets,
			tooltip: comets
		});
	if (place.exoplanets)
		found.push({
			label: m.group_stat_exoplanets(),
			value: formatNumber(place.exoplanets.length),
			note: m.observatory_found_here()
		});
	const room = MAX_CARDS - out.length - (age ? 1 : 0);
	return [...out, ...found.slice(0, Math.max(0, room)), ...(age ? [age] : [])].slice(0, MAX_CARDS);
}

const TYPE_LABELS: Record<ObservatoryPlace['type'], () => string> = {
	observatory: m.observatories,
	'ground-station': m.group_stat_features,
	telescope: m.site_telescopes
};

/** The cards of the page of a type: how many places, in how many countries. */
export function observatoryTypeStats(
	type: ObservatoryPlace['type'],
	index: ObservatoryIndex
): Stat[] {
	const of = (wanted: ObservatoryPlace['type']) =>
		Object.values(index.places).filter((place) => place.type === wanted);
	const listed = of(type);
	// The country of a telescope at a site is that of the site.
	const countries = new Set(
		listed.map((p) => p.country ?? (p.parent && index.places[p.parent]?.country)).filter(Boolean)
	);
	const count = (label: string, n: number): Stat => ({ label, value: formatNumber(n) });
	return [
		count(TYPE_LABELS[type](), listed.length),
		count(m.group_type_plural_country(), countries.size),
		...(type === 'observatory' ? [count(m.site_telescopes(), of('telescope').length)] : [])
	];
}
