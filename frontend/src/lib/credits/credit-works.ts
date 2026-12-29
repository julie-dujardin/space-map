/**
 * The works behind one layer. Apart from `imagery-layers.ts`, whose labels are
 * the app's translations, so that the SDK can load it.
 */

/** One work and who gave it. */
export interface CreditWork {
	source: string;
	organisation: string;
	license?: string;
	attribution?: string;
}

/** A name on a credit line, and its page. */
export interface CreditSource {
	href: string;
	name?: string;
}

/** The works of a layer: those it lists, or the one its own fields state. */
export function creditWorks<T extends CreditWork>(
	layer: T & { credits?: readonly CreditWork[] }
): readonly CreditWork[] {
	return layer.credits?.length ? layer.credits : [layer];
}

/** Tells a work from another one of its organisation. */
export function workKey({ source, organisation }: CreditWork): string {
	return `${source}\u0000${organisation}`;
}

/** The names of a credit line, each organisation once. */
export function creditSources(works: readonly CreditWork[]): CreditSource[] {
	const byName = new Map<string, CreditSource>();
	for (const { organisation, source } of works)
		if (!byName.has(organisation)) byName.set(organisation, { href: source, name: organisation });
	return [...byName.values()];
}
