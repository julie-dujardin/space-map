/**
 * The scene reports coverage and estimated visuals so the host can supply
 * localized wording and choose how to display it.
 */

/** A coverage edge the clock has crossed, and where it lies. */
export interface CoverageEdge {
	side: 'before' | 'after';
	jd: number;
}

/** Planets and moons past their own kernels, which end before the ephemeris
 *  does. `outside`: the date is in a hole between two of their spans. */
export type UncoveredBodies = (CoverageEdge | { side: 'outside' }) & {
	ids: string[];
	/** Their names, in the order of `ids`. */
	names: string[];
};

/** Which groups lack data at the current time. */
export interface OutOfRangeNotice {
	topic: 'out-of-range';
	/** The focused body, when it has no data. */
	focusedOutOfRange: string | null;
	/** Zone-level satellite coverage: past the archive, or inside a hole. */
	satellites: { side: 'after'; jd: number } | { side: 'gap' } | null;
	/** The edge of the ephemeris itself, once the date is past it: no planet or
	 *  moon has data. */
	majorBodies: CoverageEdge | null;
	/** One entry per edge crossed, by date. Bodies on the side of a crossed
	 *  `majorBodies` edge are left out: that edge already says why. */
	bodies: UncoveredBodies[];
}

/** The clock stands at the edge of the data: of the focused probe's trajectory,
 *  or of the whole ephemeris. */
export interface CoveragePauseNotice {
	topic: 'coverage-pause';
	name: string;
	direction: 'forward' | 'backward';
	/** The edge. */
	jd: number;
	/** The date past the edge that was asked for. Left out when playback ran
	 *  into the edge. */
	asked?: number;
}

/** A sphere in view wears an artist's impression. */
export interface ArtistImpressionNotice {
	topic: 'artist-impression';
	/** The focused body, else the nearest sphere wearing an impression. */
	id: string;
}

/** A pair in view has an assumed orbital placement. */
export interface OrbitalPlacementNotice {
	topic: 'orbital-placement';
	/** The pair's system node. */
	id: string;
}

export type Impression = ArtistImpressionNotice | OrbitalPlacementNotice;

export type Notice =
	| OutOfRangeNotice
	| CoveragePauseNotice
	| ArtistImpressionNotice
	| OrbitalPlacementNotice;
export type NoticeTopic = Notice['topic'];

/** Where the scene sends them. One live notice per topic: a repeat replaces
 *  the previous one, and the topic is dismissed when the condition clears. */
export interface NoticeSink {
	notify(notice: Notice): void;
	dismiss(topic: NoticeTopic): void;
}
