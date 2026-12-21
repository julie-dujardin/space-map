import type { Scenario } from '../scenario';

/** Every scenario a recording can name, loaded on demand. */
export const scenarios: Record<string, () => Promise<{ default: Scenario }>> = {
	'earth-moon': () => import('./earth-moon'),
	'earth-orbit': () => import('./earth-orbit'),
	earthrise: () => import('./earthrise'),
	'eclipse-2024': () => import('./eclipse-2024'),
	'eclipse-2027': () => import('./eclipse-2027'),
	'grand-finale': () => import('./grand-finale'),
	'iss-dawn': () => import('./iss-dawn'),
	tour: () => import('./tour'),
	'tour-short': () => import('./tour-short'),
	voyager2: () => import('./voyager2')
};
