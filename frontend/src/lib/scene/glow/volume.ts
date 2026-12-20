/**
 * The glow's data (`docs/export-format/glow.md`): the model light of the whole
 * Galaxy and the light that is not starlight, seen through the dust. Nothing in
 * it follows the catalogue's reach, so the glow looks the same where the
 * catalogue is deep and where it is thin.
 */

import { fetchStoredMetadata } from '#lib/scene/dust/nest.ts';
import { checkEmission, fetchEmission, type EmissionVolume, type GlowEmission } from './emission';
import { fetchFarDust, type FarDust } from './far-dust';
import { cloudBoxes, type CloudBox } from './clouds';
import {
	checkCloudMaps,
	fetchCloudMaps,
	halfCloud,
	type Cloud,
	type CloudMapEntries
} from './cloud-maps';
import { fetchGlowArms, type GlowArms } from './arms';
import { checkModel, fetchModelVolume, type GlowModel, type ModelVolume } from './model';

/** Format 3 adds the Magellanic Clouds' maps and takes them out of the
 *  model; format 2 holds them in the model, and deployed exports serve it. */
export const GLOW_FORMATS = [2, 3] as const;

export type GlowTier = 'high' | 'low';

export interface GlowMetadata {
	format: number;
	token: string;
	/** Token of the nest the catalogue grid was made through. The export serves
	 *  only an emission made through the same nest, so it is the emission's too. */
	inputs: { dust: string };
	distribution: string;
	/** Model light of the whole Galaxy; a host without it draws no glow. */
	model: GlowModel;
	/** Light that is not starlight; a host without it draws starlight alone. */
	emission?: GlowEmission;
	/** The Magellanic Clouds' maps, in format 3 only. */
	clouds?: CloudMapEntries;
}

/** One tier of the glow in memory. */
export interface GlowVolume {
	model: ModelVolume;
	/** Boxes of the Magellanic Clouds in the model, where the march takes steps
	 *  of its own: format 2 only. */
	clouds: CloudBox[];
	/** The Clouds' maps, format 3; the low tier holds them at half size. */
	cloudMaps: Cloud[];
	/** The dust past the nest's box, read where the model widens the first span. */
	far: FarDust | null;
	emission: EmissionVolume | null;
	/** The young arms' map, for the look from outside the disc. */
	arms: GlowArms | null;
}

/** The glow's metadata with its model, or null where this host has no model or
 *  may not draw it. */
export async function fetchGlowMetadata(): Promise<GlowMetadata | null> {
	const meta = await fetchStoredMetadata<GlowMetadata>('glow', GLOW_FORMATS);
	// An export with no model holds nothing the glow draws.
	if (!meta?.model) return null;
	// A block the march cannot read is a format error, so the load ends here.
	checkModel(meta.model);
	if (meta.emission) checkEmission(meta.emission);
	if (meta.format === 3) checkCloudMaps(meta.clouds ?? {});
	return meta;
}

export async function fetchGlowVolume(meta: GlowMetadata, tier: GlowTier): Promise<GlowVolume> {
	const [model, far, emission, arms, maps] = await Promise.all([
		fetchModelVolume(meta.token, meta.model, tier),
		fetchFarDust(tier),
		meta.emission ? fetchEmission(meta.token, meta.emission, tier) : null,
		fetchGlowArms(),
		meta.format === 3 ? fetchCloudMaps(meta.token, meta.clouds!) : []
	]);
	return {
		model,
		clouds: meta.format === 3 ? [] : cloudBoxes(meta.model, model),
		cloudMaps: tier === 'low' ? maps.map(halfCloud) : maps,
		far,
		emission,
		arms
	};
}
