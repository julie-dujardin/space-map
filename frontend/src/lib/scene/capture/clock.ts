/**
 * The date over a tour, as pieces whose rate, in seconds of the sky per
 * second of video, runs smoothly on a log scale.
 */

export interface Piece {
	/** Seconds of video. */
	x0: number;
	x1: number;
	/** The dates the piece runs between. */
	jd0: number;
	jd1: number;
	/** The rates it starts and ends at. */
	r0: number;
	r1: number;
}

/** Days of the sky over `seconds` of video whose rate runs from `r0` to `r1`
 *  on a log scale: what a piece with no bump covers. */
export function daysOver(r0: number, r1: number, seconds: number): number {
	return (r0 === r1 ? r0 * seconds : (seconds * (r1 - r0)) / Math.log(r1 / r0)) / 86400;
}

/**
 * A clock made of pieces whose rate runs from `r0` to `r1`, with a bump in the
 * middle sized so that the piece lands on `jd1`. A piece that starts where the
 * last one did not end is a cut.
 */
export function pieceClock(pieces: Piece[]): (x: number) => number {
	const n = 400;
	const runs = pieces.map((p) => {
		const logRate = (s: number, bump: number) =>
			Math.log(p.r0) + (Math.log(p.r1) - Math.log(p.r0)) * s + bump * 4 * s * (1 - s);
		// The date at each of n steps through the piece, as days from jd0.
		const table = (bump: number) => {
			const out = [0];
			for (let i = 1; i <= n; i++) {
				const r = Math.exp(logRate((i - 0.5) / n, bump));
				out.push(out[i - 1] + (r * (p.x1 - p.x0)) / n / 86400);
			}
			return out;
		};
		let lo = -30;
		let hi = 30;
		for (let k = 0; k < 80; k++) {
			const mid = (lo + hi) / 2;
			if (table(mid)[n] < p.jd1 - p.jd0) lo = mid;
			else hi = mid;
		}
		const bump = (lo + hi) / 2;
		const days = table(bump);
		if (!(Math.abs(days[n] - (p.jd1 - p.jd0)) < 1e-6 * Math.max(p.jd1 - p.jd0, 1e-3))) {
			throw new Error(
				`[capture] no rate from ${p.r0} to ${p.r1} lands on jd ${p.jd1} at ${p.x1} s`
			);
		}
		return {
			x1: p.x1,
			jd: (x: number) => {
				const f = ((x - p.x0) / (p.x1 - p.x0)) * n;
				const i = Math.min(Math.max(Math.floor(f), 0), n - 1);
				return p.jd0 + days[i] + (days[i + 1] - days[i]) * (f - i);
			}
		};
	});
	return (x) => (runs.find((r) => x < r.x1) ?? runs[runs.length - 1]).jd(x);
}
