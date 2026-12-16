/**
 * The main-sequence star of a mass, by the dwarf sequence of Pecaut & Mamajek
 * (2013, ApJS 208, 9), table version 2022.04.16
 * (https://www.pas.rochester.edu/~emamajek/EEM_dwarf_UBVIJHK_colors_Teff.txt),
 * linear in mass between its rows. A mass outside the table takes its nearest
 * end.
 */

/** (mass in M☉, Teff in K, absolute G), O3V to L2V. The table has no G above
 *  B3V: there its V plus its G−V stands in, and above B1.5V, which has the
 *  hottest G−V, that of B1.5V (−0.021), a few hundredths from the true one.
 *  A4V, A5V and A8V are left out: their masses are above those of the hotter
 *  rows, and the mass must fall down the table. */
const DWARFS: readonly (readonly [number, number, number])[] = [
	[59, 44900, -5.821],
	[48, 42900, -5.521],
	[43, 41400, -5.371],
	[38, 40500, -5.221],
	[35, 39500, -5.121],
	[31, 38300, -4.971],
	[28, 37100, -4.821],
	[26, 36100, -4.671],
	[23.6, 35100, -4.521],
	[21.9, 34300, -4.371],
	[20.2, 33300, -4.221],
	[18.7, 31900, -4.071],
	[17.7, 31400, -3.921],
	[14.8, 29000, -3.521],
	[11.8, 26000, -3.021],
	[9.9, 24500, -2.621],
	[7.3, 20600, -1.808],
	[6.1, 18500, -1.503],
	[5.4, 17000, -1.19],
	[5.1, 16400, -0.99],
	[4.7, 15700, -0.84],
	[4.3, 14500, -0.54],
	[3.92, 14000, -0.39],
	[3.38, 12300, -0.01],
	[2.75, 10700, 0.515],
	[2.68, 10400, 0.615],
	[2.18, 9700, 1],
	[2.05, 9300, 1.16],
	[1.98, 8800, 1.345],
	[1.86, 8600, 1.69],
	[1.83, 7910, 2.09],
	[1.77, 7760, 2.19],
	[1.75, 7400, 2.37],
	[1.61, 7220, 2.51],
	[1.5, 7020, 2.69],
	[1.46, 6820, 2.89],
	[1.44, 6750, 2.99],
	[1.38, 6670, 3.1],
	[1.33, 6550, 3.26],
	[1.25, 6350, 3.56],
	[1.21, 6280, 3.66],
	[1.18, 6180, 3.9],
	[1.13, 6050, 4.105],
	[1.08, 5990, 4.195],
	[1.06, 5930, 4.325],
	[1.03, 5860, 4.462],
	[1, 5770, 4.635],
	[0.99, 5720, 4.703],
	[0.985, 5680, 4.757],
	[0.98, 5660, 4.801],
	[0.97, 5600, 4.914],
	[0.95, 5550, 5.006],
	[0.94, 5480, 5.098],
	[0.9, 5380, 5.34],
	[0.88, 5270, 5.553],
	[0.86, 5170, 5.65],
	[0.82, 5100, 5.83],
	[0.78, 4830, 6.2],
	[0.73, 4600, 6.53],
	[0.7, 4440, 6.83],
	[0.69, 4300, 7.02],
	[0.64, 4100, 7.57],
	[0.62, 3990, 7.74],
	[0.59, 3930, 8.03],
	[0.57, 3850, 8.16],
	[0.54, 3770, 8.44],
	[0.5, 3660, 8.82],
	[0.47, 3620, 8.98],
	[0.44, 3560, 9.29],
	[0.4, 3470, 9.67],
	[0.37, 3430, 10.05],
	[0.27, 3270, 10.87],
	[0.23, 3210, 11.21],
	[0.184, 3110, 12.04],
	[0.162, 3060, 12.45],
	[0.123, 2930, 13.35],
	[0.102, 2810, 14.26],
	[0.093, 2740, 14.4],
	[0.09, 2680, 14.72],
	[0.088, 2630, 15.2],
	[0.085, 2570, 15.2],
	[0.08, 2420, 15.9],
	[0.079, 2380, 16.2],
	[0.078, 2350, 16.4],
	[0.077, 2270, 16.6],
	[0.076, 2160, 16.9],
	[0.075, 2060, 17.3]
];

const TEFF = DWARFS.map(([mass, teff]) => [mass, teff] as const);
const ABS_G = DWARFS.map(([mass, , absG]) => [mass, absG] as const);

/** The value of `table`, heaviest row first, at `mass`. */
function along(table: readonly (readonly [number, number])[], mass: number): number {
	if (mass >= table[0][0]) return table[0][1];
	const last = table[table.length - 1];
	if (mass <= last[0]) return last[1];
	let lo = 0;
	let hi = table.length - 1;
	while (hi - lo > 1) {
		const mid = (lo + hi) >> 1;
		if (table[mid][0] >= mass) lo = mid;
		else hi = mid;
	}
	const [m0, v0] = table[lo];
	const [m1, v1] = table[hi];
	return v0 + ((mass - m0) / (m1 - m0)) * (v1 - v0);
}

/** The effective temperature (K) and absolute G of a dwarf of `mass` (M☉). */
export function dwarfOfMass(mass: number): { teff: number; absG: number } {
	return { teff: along(TEFF, mass), absG: along(ABS_G, mass) };
}
