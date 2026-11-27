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
import { fetchGlowArms, type GlowArms } from './arms';
import { checkModel, fetchModelVolume, type GlowModel, type ModelVolume } from './model';

export const GLOW_FORMAT = 2;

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
}

/** One tier of the glow in memory. */
export interface GlowVolume {
	model: ModelVolume;
	/** Boxes of the Magellanic Clouds in the model, where the march takes steps
	 *  of its own. */
	clouds: CloudBox[];
	/** The dust past the nest's box, read where the model widens the first span. */
	far: FarDust | null;
	emission: EmissionVolume | null;
	/** The young arms' map, for the look from outside the disc. */
	arms: GlowArms | null;
}

/** The glow's metadata with its model, or null where this host has no model or
 *  may not draw it. */
export async function fetchGlowMetadata(): Promise<GlowMetadata | null> {
	const meta = await fetchStoredMetadata<GlowMetadata>('glow', GLOW_FORMAT);
	// An export with no model holds nothing the glow draws.
	if (!meta?.model) return null;
	// A block the march cannot read is a format error, so the load ends here.
	checkModel(meta.model);
	if (meta.emission) checkEmission(meta.emission);
	return meta;
}

export async function fetchGlowVolume(meta: GlowMetadata, tier: GlowTier): Promise<GlowVolume> {
	const [model, far, emission, arms] = await Promise.all([
		fetchModelVolume(meta.token, meta.model, tier),
		fetchFarDust(tier),
		meta.emission ? fetchEmission(meta.token, meta.emission, tier) : null,
		fetchGlowArms()
	]);
	return { model, clouds: cloudBoxes(meta.model, model), far, emission, arms };
}
