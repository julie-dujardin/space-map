/** The id of a surface feature: the IAU's number, or a slug for a feature of
 *  another source ("cape-canaveral-lc39a"). A slug is never digits only. */
export type FeatureId = number | string;

const IAU_NUMBER = /^[1-9]\d*$/;
const SLUG = /^(?=.*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*$/;

/** The feature id that a URL segment or an export key spells, or null. */
export function parseFeatureId(text: string): FeatureId | null {
	if (IAU_NUMBER.test(text)) return Number(text);
	return SLUG.test(text) ? text : null;
}

/** Whether the IAU's gazetteer lists the feature. Only there is the size of a
 *  feature a measured diameter: elsewhere it is the size of the label. */
export function isIauFeature(id: FeatureId): id is number {
	return typeof id === 'number';
}
