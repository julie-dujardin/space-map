/**
 * Says how far the sim clock may go for the current focus, and reports an edge
 * that it meets.
 *
 * In the Solar System the clock stays on the dates of the planets' ephemeris:
 * past it nothing there has a place. A spacecraft adds a wall for playback at
 * the edges of its own coverage, holes included, so that it stays on screen.
 */

import { coverageOf, ephemerisSpan, type CoverageWindow } from '#lib/fetch/coverage.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
import type { NoticeSink } from './notice';

/** Pull an edge inward by this much (JD days, ≈86 ms) so the clock lands
 *  inside the last sub-chunk, not on its half-open upper bound:
 *  `findSubChunkIndex` misses there and nothing has a place at the pause frame. */
const STOP_INSET_JD = 1e-6;

const OPEN: CoverageWindow = [-Infinity, Infinity];

function inset([start, end]: CoverageWindow): CoverageWindow {
	return [start + STOP_INSET_JD, end - STOP_INSET_JD];
}

export class CoverageWatch {
	/** The dates of the ephemeris. Open until the manifest is read. */
	private ephemeris: CoverageWindow = OPEN;
	private ephemerisAsked = false;
	private focusedId: string | undefined;
	/** The edge the live pause notice is about. */
	private noticeJd: number | null = null;
	/** Coverage windows per probe id. Absent key: not fetched yet. */
	private readonly coverage = new Map<string, CoverageWindow[]>();
	private readonly pending = new Set<string>();

	constructor(
		private readonly clock: SimClock,
		private readonly notices: NoticeSink
	) {}

	/** Per-frame entry point, before {@link SimClock.tick} so that the bounds hold
	 *  for the upcoming step. `anyDate`: what is shown does not depend on the
	 *  ephemeris. */
	sync(focused: PositionedBody | undefined, anyDate: boolean): void {
		this.readEphemeris();
		const id = focused?.data.id;
		if (id !== this.focusedId || this.clock.jd !== this.noticeJd) this.dismissNotice();
		this.focusedId = id;

		const range = anyDate ? OPEN : this.ephemeris;
		const own = this.windowOf(focused);
		const wall: CoverageWindow = own
			? [Math.max(own[0], range[0]), Math.min(own[1], range[1])]
			: range;
		this.clock.setBounds({
			range,
			wall,
			onEdge: (jd, asked) => {
				if (!focused) return;
				this.notices.notify({
					topic: 'coverage-pause',
					// Rarely null; the bare id then.
					name: focused.data.name ?? focused.data.id,
					direction: jd >= wall[1] ? 'forward' : 'backward',
					jd,
					asked
				});
				// A changed date stays news once the clock runs on.
				if (asked === undefined) this.noticeJd = jd;
			}
		});
	}

	private readEphemeris(): void {
		if (this.ephemerisAsked) return;
		this.ephemerisAsked = true;
		ephemerisSpan().then(
			(span) => (this.ephemeris = inset(span)),
			(e) => console.warn('[coverage] no ephemeris span to bound the clock with:', e)
		);
	}

	/** The window of a probe that the clock is in. Outside every window there is
	 *  no wall ahead. Undefined too until the windows are fetched. */
	private windowOf(body: PositionedBody | undefined): CoverageWindow | undefined {
		if (body?.data.orbitalSource !== OrbitalSource.SPICE_PROBE) return undefined;
		const { id } = body.data;
		const { jd } = this.clock;
		const window = this.coverage.get(id)?.find(([start, end]) => jd > start && jd < end);
		if (window) return inset(window);
		if (!this.coverage.has(id) && !this.pending.has(id)) {
			this.pending.add(id);
			coverageOf(id)
				.catch((e) => {
					console.warn(`[coverage] ${id}: no coverage to arm the clock with:`, e);
					return [];
				})
				.then((windows) => this.coverage.set(id, windows))
				.finally(() => this.pending.delete(id));
		}
		return undefined;
	}

	private dismissNotice(): void {
		if (this.noticeJd === null) return;
		this.notices.dismiss('coverage-pause');
		this.noticeJd = null;
	}
}
