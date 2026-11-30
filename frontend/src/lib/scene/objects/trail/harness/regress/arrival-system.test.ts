/**
 * A craft is in the planetary system its data puts it in on the dates its
 * cruise record no longer covers: the interplanetary chunk of an arrival year
 * still holds the cruise row, whose system intervals end at capture, and the
 * planet zone holds the orbit. The system decides what the visibility layer
 * shows from afar, so an orbiter on its own page would otherwise lose its
 * marker, name and trail for the rest of that year.
 *
 * The data: MRO and Mars Express in their arrival years, against a cruise date
 * of each.
 *
 * Invariant: system 4 (Mars) in orbit, none in cruise. Skipped without
 * `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { DIR, fixedBodies, fmtJd, init, names, openFor } from '../data-kit';
import type { FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const CASES: [name: string, jd: number, system: number | null][] = [
	['Mars Reconnaissance Orbiter', 2453705.5, null],
	['Mars Reconnaissance Orbiter', 2453805.625, 4],
	['Mars Reconnaissance Orbiter', 2453887.5, 4],
	['Mars Express', 2452913.5, null],
	['Mars Express', 2453022.54167, 4],
	['Mars Express', 2453157.5, 4]
];

describe.skipIf(!DIR)('the system an arriving craft is in', () => {
	let fixed: FixedBody[];
	const ids = new Map<string, string>();
	beforeAll(() => {
		init(gm);
		for (const [id, n] of names) {
			if (id.startsWith('probe-') && CASES.some(([name]) => n.name === name)) ids.set(n.name, id);
		}
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, jd, system] of CASES) {
		it(`${name} ${fmtJd(jd)}`, { timeout: 120_000 }, async () => {
			const id = ids.get(name);
			expect(id, name).toBeDefined();
			const { world } = await openFor(fixed, id!, jd, 'naif-4');
			const got = world.store.containingSystemAt(id!, jd);
			process.stdout.write(`[arrival-system] ${name} ${fmtJd(jd)}: system ${got}\n`);
			expect(got).toBe(system);
		});
	}
});
