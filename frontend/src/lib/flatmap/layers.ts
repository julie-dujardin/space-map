/**
 * What the flat map is made of. A layer is either a picture wrapped round the
 * body — the surface, the clouds over it, the lights on its night side — or a
 * set of lines drawn from coordinates, like the graticule and the named
 * features. Both kinds are listed and switched the same way, which is what
 * lets a host offer them as a row of checkboxes without knowing which is
 * which.
 */

import { isIauFeature } from '#lib/fetch/nomenclature/feature-id.ts';
import { fetchBodyNomenclature } from '#lib/fetch/nomenclature/fetch.ts';
import { graticule, pathFor, worldOutline } from './geometry';
import type { LayerFields, MapScale, SurfaceMapType } from '#lib/fetch/surface-maps.ts';
import type { BundleMeta } from './sources';
import type { Viewport } from './view';
import type { ReliefColours } from './relief-picture';

export const SVG_NS = 'http://www.w3.org/2000/svg';

/** Who a layer's imagery belongs to. Carried up to the credit line, which the
 *  data's terms require an embed to show. */
export interface LayerCredit {
	organisation: string;
	source: string;
	attribution?: string;
	/** The works of a layer made from several, each with its own credit. The
	 *  other fields then join them. */
	credits?: Omit<LayerCredit, 'credits'>[];
}

/** What the surface shows in place of the default map, for a legend. */
export interface SurfaceMapInfo extends SurfaceMapType {
	/** What its colours mean. Absent where the source does not say. */
	scale?: MapScale;
}

/** A layer as a host sees it. */
export interface LayerInfo {
	id: string;
	label: string;
	kind: 'raster' | 'vector';
	visible: boolean;
	credit?: LayerCredit;
	/** On the surface alone, while it draws a map of a type. */
	surfaceMap?: SurfaceMapInfo;
}

export interface RasterLayer {
	readonly kind: 'raster';
	id: string;
	label: string;
	visible: boolean;
	opacity: number;
	blend: 'normal' | 'add';
	credit?: LayerCredit;
	/** The picture to draw for a moment in time, at a resolution tier. Bundles
	 *  that do not change with either ignore both. */
	url(jd: number, tier: string): string;
	/** Tiers the bundle was actually written at. */
	tiers: readonly string[];
	/** Whether its picture at `jd` is a cloud tier with heights: drawn as white
	 *  with its opacity as the alpha. */
	cover?(jd: number): boolean;
	/** The colours of a picture that holds heights. */
	relief?: ReliefColours;
	/** The measured colour of the ground, for a greyscale map. */
	ground?: string;
	surfaceMap?: SurfaceMapInfo;
}

export interface VectorLayer {
	readonly kind: 'vector';
	id: string;
	label: string;
	visible: boolean;
	credit?: LayerCredit;
	/** Fill `group` with what this layer looks like in this view. The group is
	 *  emptied first, so a layer only ever adds. */
	render(viewport: Viewport, group: SVGGElement): void;
	/** Loading anything it needs. Re-rendered when it resolves. */
	prepare?(): Promise<void>;
	dispose?(): void;
}

export type Layer = RasterLayer | VectorLayer;

export function layerInfo(layer: Layer): LayerInfo {
	return {
		id: layer.id,
		label: layer.label,
		kind: layer.kind,
		visible: layer.visible,
		credit: layer.credit,
		...(layer.kind === 'raster' && layer.surfaceMap && { surfaceMap: layer.surfaceMap })
	};
}

/** Undefined for a map with no type: the default one, or one that stands in for it. */
export function surfaceMapInfo({
	map_type: type,
	kind,
	scale
}: Partial<LayerFields>): SurfaceMapInfo | undefined {
	return type && kind ? { type, kind, ...(scale && { scale }) } : undefined;
}

export function creditOf(bundle: BundleMeta): LayerCredit {
	return {
		organisation: bundle.organisation,
		source: bundle.source,
		attribution: bundle.attribution,
		credits: bundle.credits
	};
}

function pathElement(d: string, className: string): SVGPathElement {
	const path = document.createElementNS(SVG_NS, 'path');
	path.setAttribute('d', d);
	path.setAttribute('class', className);
	return path;
}

/** Meridians and parallels. Nothing else shows what a projection is doing to
 *  the world, so it is the one layer that earns its place on every body. */
export function graticuleLayer(label: string, stepDeg = 30): VectorLayer {
	return {
		kind: 'vector',
		id: 'graticule',
		label,
		visible: false,
		render(viewport, group) {
			for (const line of graticule(stepDeg)) {
				const d = pathFor(line, viewport, { stepDeg: 2 });
				if (d) group.append(pathElement(d, 'sm-flat__graticule'));
			}
			// The edge of the world: the limb on a globe, and on a flat map the
			// outline the projection actually fills, which is only a rectangle for
			// some of them.
			if (viewport.projection.azimuthal) {
				const centre = viewport.toScreen(0, 0);
				const edge = viewport.toScreen(viewport.projection.extent.maxX, 0);
				const circle = document.createElementNS(SVG_NS, 'circle');
				circle.setAttribute('cx', String(centre[0]));
				circle.setAttribute('cy', String(centre[1]));
				circle.setAttribute('r', String(Math.abs(edge[0] - centre[0])));
				circle.setAttribute('class', 'sm-flat__frame');
				group.append(circle);
			} else {
				const d = worldOutline(viewport);
				if (d) group.append(pathElement(d, 'sm-flat__frame'));
			}
		}
	};
}

/** How many named features to draw at once. The Moon has thousands; past a
 *  screenful the map is illegible and the labels are all overlapping anyway. */
const NOMENCLATURE_LIMIT = 120;

/** The IAU's names for what is on the surface — craters, maria, valleys —
 *  drawn largest first, so a zoomed-out map carries the ones worth reading. */
export function nomenclatureLayer(bodyId: string, label: string): VectorLayer {
	let features: { lon: number; lat: number; name: string; diameterM: number }[] = [];
	return {
		kind: 'vector',
		id: 'nomenclature',
		label,
		visible: false,
		credit: {
			organisation: 'IAU',
			source: 'https://planetarynames.wr.usgs.gov/'
		},
		async prepare() {
			if (features.length) return;
			const all = await fetchBodyNomenclature(bodyId);
			features = all
				.filter((f) => isIauFeature(f.featureId))
				.sort((a, b) => b.diameterM - a.diameterM)
				.slice(0, NOMENCLATURE_LIMIT);
		},
		render(viewport, group) {
			const shifts = viewport.repeatShifts;
			for (const feature of features) {
				const at = viewport.project(feature.lon, feature.lat);
				if (!at || at[1] < 0 || at[1] > viewport.height) continue;
				for (const shift of shifts) {
					const x = at[0] + shift;
					if (x < 0 || x > viewport.width) continue;
					const dot = document.createElementNS(SVG_NS, 'circle');
					dot.setAttribute('cx', x.toFixed(1));
					dot.setAttribute('cy', at[1].toFixed(1));
					dot.setAttribute('r', '1.6');
					dot.setAttribute('class', 'sm-flat__feature-dot');
					const text = document.createElementNS(SVG_NS, 'text');
					text.setAttribute('x', (x + 4).toFixed(1));
					text.setAttribute('y', (at[1] + 3).toFixed(1));
					text.setAttribute('class', 'sm-flat__feature-label');
					text.textContent = feature.name;
					group.append(dot, text);
				}
			}
		}
	};
}
