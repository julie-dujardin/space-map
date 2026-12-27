import { SvelteMap } from 'svelte/reactivity';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { fetchLabels } from '#lib/fetch/position/labels.ts';
import { fetchPageName } from '#lib/state/page-name.ts';

const names = new SvelteMap<string, string>();
const asked = new Set<string>();

/** The name of a body, or of a constellation as `group:<slug>`; empty until
 *  {@link askNames} has it. */
export function nameOf(subject: string): string {
	return names.get(subject) ?? '';
}

/**
 * The initials of the craft `id`, where its page gives them as a name of it:
 * "LRO". Undefined for a craft that nobody calls by them. `name` is its name
 * in English.
 */
export async function initialsOf(id: string, name: string): Promise<string | undefined> {
	const initials = name
		.split(/\s+/)
		.map((word) => word[0])
		.join('');
	const { localized } = await fetchObjectDetail(id);
	return localized?.aliases?.find((alias) => alias === initials);
}

/** The scene's label file names all but a few subjects. Each other one costs a
 *  bundle of some 100 KB. */
async function readName(subject: string): Promise<string> {
	const label = (await fetchLabels()).get(subject);
	if (label?.name) return label.name;
	const [, slug] = subject.split('group:');
	return fetchPageName(slug ? { kind: 'group', slug } : { kind: 'body', id: subject });
}

/** Read the names of `subjects` from the export, each one time. */
export function askNames(subjects: Iterable<string>): void {
	for (const subject of subjects) {
		if (asked.has(subject)) continue;
		asked.add(subject);
		readName(subject).then(
			(name) => names.set(subject, name),
			(err) => {
				asked.delete(subject);
				console.warn(`[surface maps] no name for ${subject}:`, err);
			}
		);
	}
}
