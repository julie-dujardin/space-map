/**
 * Per-body nomenclature loader: the SMNF positions, the labels in one language
 * and, for a body that has them, the slugs. Line i of a text file belongs to
 * record i of the positions. Callers should gate on
 * `objectGlobal.has_nomenclature` first, since a body with no features ships
 * no files; a 404 here still degrades to an empty array.
 */

import { getLocale } from '#lib/host.ts';
import { versionedUrl } from '#lib/fetch/data-base.ts';
import { gunzip } from '#lib/fetch/gz.ts';
import { fetchMetadata } from '#lib/fetch/metadata.ts';
import { parseFeatureId, type FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { parseNomenclature, type NomenclatureRecord } from '#lib/fetch/nomenclature/parse.ts';

export interface NomenclatureFeature extends NomenclatureRecord {
	featureId: FeatureId;
	name: string;
}

const cache = new Map<string, Promise<NomenclatureFeature[]>>();

async function fetchFile(path: string): Promise<Response | null> {
	const url = versionedUrl(`/v1/nomenclature/${path}`, 'nomenclature');
	const res = await fetch(url);
	if (res.status === 404) return null;
	if (!res.ok) throw new Error(`fetchNomenclature: ${url} returned ${res.status}`);
	return res;
}

/** The features of a body in the order of the export. `file` reads a path under
 *  `nomenclature/`, and gives null for one that is not there. */
export async function loadNomenclature(
	bodyId: string,
	lang: string,
	file: (path: string) => Promise<Response | null>
): Promise<NomenclatureFeature[]> {
	const lines = async (path: string): Promise<string[]> => {
		const res = await file(path);
		return res ? (await gunzip(res).text()).split('\n') : [];
	};
	const [positions, labels] = await Promise.all([
		file(`positions/${bodyId}.bin.gz`),
		lines(`labels/${lang}/${bodyId}.txt.gz`)
	]);
	if (!positions) return [];
	const records = parseNomenclature(await gunzip(positions).arrayBuffer());
	const slugs = records.some((rec) => rec.number === 0)
		? await lines(`slugs/${bodyId}.txt.gz`)
		: [];
	return records.map((rec, i) => {
		const featureId = parseFeatureId(slugs[i] ?? '') ?? rec.number;
		return { ...rec, featureId, name: labels[i] ?? `Feature ${featureId}` };
	});
}

export function fetchBodyNomenclature(
	bodyId: string,
	lang: string = getLocale()
): Promise<NomenclatureFeature[]> {
	const key = `${bodyId}:${lang}`;
	let p = cache.get(key);
	if (!p) {
		// The version tokens of the URLs come with the metadata: a page that opens
		// on a feature asks for its name before the scene has read it.
		p = fetchMetadata().then(() => loadNomenclature(bodyId, lang, fetchFile));
		cache.set(key, p);
		// Evict on rejection so a transient failure doesn't leave the body's
		// features missing for the session.
		p.catch(() => {
			if (cache.get(key) === p) cache.delete(key);
		});
	}
	return p;
}
