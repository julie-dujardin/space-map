/** The drawer's one detail fetch: whichever of the payload shapes this
 *  focusable takes, with stale-load guards. */

import { untrack } from 'svelte';
import {
	fetchObjectDetail,
	type ObjectDetailData,
	type ObjectImage
} from '#lib/fetch/objects/object-data.ts';
import { fetchGalaxyHero, isGalaxy } from '#lib/fetch/extrasolar/galaxies.ts';
import { extrasolarObjectId, planetObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { fetchFeatureDetail, type FeatureDetailData } from '#lib/fetch/nomenclature/details.ts';
import {
	fetchObservatories,
	type ObservatoryIndex
} from '#lib/fetch/nomenclature/observatories.ts';
import { OBSERVATORY_TYPE_SLUGS, OBSERVATORY_TYPES } from '#lib/format/feature-type.ts';
import { fetchFigureDetail } from '#lib/fetch/extrasolar/figures.ts';
import { fetchGroupDetail, type GroupDetailData } from '#lib/fetch/groups/details.ts';
import { figureKey } from '#lib/fetch/groups/registry.ts';
import type { Focusable } from '#lib/state/focusable.ts';
import { featureDetailToObjectData, groupDetailToObjectData } from '#lib/state/detail-adapters.ts';

/** Without the index a page still has what its own entry says. */
function observatoryIndex(): Promise<ObservatoryIndex | null> {
	return fetchObservatories().catch((err: unknown) => {
		console.warn('[observatories] no index:', err);
		return null;
	});
}

export interface DetailLoadDeps {
	focusable: () => Focusable;
	/** Stable key — focusable identity churns on every view reassignment
	 *  (camera/time/replaceFocusName) and would re-fetch. */
	focusableId: () => string;
}

export class DetailLoad {
	data = $state<ObjectDetailData | null>(null);
	featureDetail = $state<FeatureDetailData | null>(null);
	groupDetail = $state<GroupDetailData | null>(null);
	/** What observatories found, on the page of one, of a telescope or of their types. */
	observatories = $state.raw<ObservatoryIndex | null>(null);
	/** A galaxy's survey picture. Most galaxies have no object entry to hold it. */
	hero = $state.raw<ObjectImage | null>(null);
	loading = $state(true);
	// Set when the detail fetch rejects — drives an alert panel instead of an
	// empty drawer. `#retryNonce` re-triggers the load effect on a retry click.
	loadError = $state(false);
	#retryNonce = $state(0);

	retry = () => {
		this.#retryNonce++;
	};

	constructor(d: DetailLoadDeps) {
		$effect(() => {
			const key = d.focusableId();
			void this.#retryNonce; // re-run on retry
			const current = untrack(() => d.focusable());
			this.loading = true;
			this.loadError = false;
			this.data = null;
			this.featureDetail = null;
			this.groupDetail = null;
			this.observatories = null;
			this.hero = null;
			// Surface a rejected fetch as an alert panel; stale loads (key moved on)
			// are ignored so an old failure can't overwrite a newer focus.
			const onError = (err: unknown) => {
				if (d.focusableId() !== key) return;
				console.warn(`[detail] failed to load ${key}:`, err);
				this.loading = false;
				this.loadError = true;
			};
			// Never rejects. An entry waits for it, so its pictures don't reorder
			// under an open viewer.
			const hero =
				current.kind === 'star' && isGalaxy(current.record)
					? fetchGalaxyHero(current.record.id)
					: Promise.resolve(null);
			// A star's or a planet's records came with it; its text, when it has
			// any, is an object entry. Without the text the records still show.
			if (current.kind === 'star' || current.kind === 'planet') {
				const entry =
					current.kind === 'star'
						? current.record.metadata.object && extrasolarObjectId(current.record.id)
						: current.anchor.planet.object &&
							planetObjectId(current.anchor.planet.host, current.anchor.planet.number);
				if (!entry) {
					this.loading = false;
					void hero.then((image) => {
						if (d.focusableId() === key) this.hero = image;
					});
					return;
				}
				const detail = fetchObjectDetail(entry).catch((err: unknown) => {
					console.warn(`[detail] no object entry for ${key}:`, err);
					return null;
				});
				void Promise.all([detail, hero]).then(([result, image]) => {
					if (d.focusableId() !== key) return;
					this.data = result;
					this.hero = image;
					this.loading = false;
				});
				return;
			}
			if (current.kind === 'feature') {
				const f = current.feature;
				const index = OBSERVATORY_TYPES.has(f.typeCode) ? observatoryIndex() : null;
				Promise.all([fetchFeatureDetail(current.body.data.id, f.featureId), index])
					.then(([detail, observatories]) => {
						if (d.focusableId() !== key) return;
						this.featureDetail = detail;
						this.observatories = observatories;
						this.data = featureDetailToObjectData(detail, f);
						this.loading = false;
					})
					.catch(onError);
				return;
			}
			if (current.kind === 'group') {
				const { slug, figure } = current;
				Promise.all([
					figure ? fetchFigureDetail(slug, figure) : fetchGroupDetail(slug),
					slug in OBSERVATORY_TYPE_SLUGS ? observatoryIndex() : null
				])
					.then(([detail, observatories]) => {
						if (d.focusableId() !== key) return;
						this.groupDetail = detail;
						this.observatories = observatories;
						this.data = groupDetailToObjectData(detail, figure ? figureKey(slug, figure) : slug);
						this.loading = false;
					})
					.catch(onError);
				return;
			}
			const bodyId = current.body.data.id;
			const hasLocalized = current.body.data.hasLocalized;
			fetchObjectDetail(bodyId, hasLocalized)
				.then((result) => {
					if (d.focusableId() === key) {
						this.data = result;
						this.loading = false;
					}
				})
				.catch(onError);
		});
	}
}
