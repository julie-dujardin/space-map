/**
 * When a failed load may be tried again, per key.
 *
 * For a loader that something polls (the frame loop, a clock tick): a poll
 * has no memory, so a file that fails is asked for again on every one.
 */

const FIRST_DELAY_MS = 2_000;
const MAX_DELAY_MS = 60_000;
/** Share of the delay it is spread by, so the clients of one outage do not
 *  all come back in the same second. */
const JITTER = 0.25;
/** Failures in a row after which a key is given up on: one or two are a
 *  dropped connection that the next try gets past. */
const GIVE_UP_AFTER = 3;
/** How long past its wait, with no try in flight, a failure nothing asked
 *  again for is kept. Giving up is about one outage: a key asked for after
 *  this is waited for anew, but one asked for on and off meanwhile keeps its
 *  backoff, and so does one whose next try takes longer than this to fail. */
const FORGET_AFTER_MS = MAX_DELAY_MS;

interface Failure {
	/** Failures in a row. */
	count: number;
	/** The last answer will not change on asking again. */
	lasting: boolean;
	/** Runs while the key waits, then until it is forgotten. */
	timer: ReturnType<typeof setTimeout> | undefined;
	waiting: boolean;
	/** A try of the key is in flight: its failure is not forgotten under it. */
	trying: boolean;
}

/** A load answered with an error status. */
export class StatusError extends Error {
	constructor(
		readonly status: number,
		message: string
	) {
		super(message);
	}
}

/** An answer that asking again will not change: the file is not there to be
 *  had. A timeout or a request turned away for now is asked for again. */
export function isLasting(e: unknown): boolean {
	return (
		e instanceof StatusError &&
		e.status >= 400 &&
		e.status < 500 &&
		e.status !== 408 &&
		e.status !== 429
	);
}

export class RetryBackoff<K> {
	private readonly failures = new Map<K, Failure>();

	/**
	 * `onDue` is told when the wait of a key ends. A poller that can stand
	 * still needs it: nothing else brings it back to the key.
	 */
	constructor(
		private readonly onDue: (key: K) => void = () => {},
		private readonly random: () => number = Math.random
	) {}

	/** Keys with a failure kept. */
	get size(): number {
		return this.failures.size;
	}

	/** True while `key` waits out its last failure. */
	waiting(key: K): boolean {
		return this.failures.get(key)?.waiting ?? false;
	}

	/** True when asking again is not expected to bring `key`, though it is
	 *  still asked for after its wait: its last answer was lasting, or it
	 *  failed {@link GIVE_UP_AFTER} times in a row. Whoever waits for it stops. */
	gaveUp(key: K): boolean {
		const failure = this.failures.get(key);
		return failure !== undefined && (failure.lasting || failure.count >= GIVE_UP_AFTER);
	}

	/** A load of `key` failed: the wait doubles with each failure in a row.
	 *  `lasting`: the answer will not change on asking again. */
	fail(key: K, lasting = false): void {
		const last = this.failures.get(key);
		clearTimeout(last?.timer);
		const count = (last?.count ?? 0) + 1;
		const failure: Failure = { count, lasting, timer: undefined, waiting: true, trying: false };
		const delay = Math.min(FIRST_DELAY_MS * 2 ** (count - 1), MAX_DELAY_MS);
		const spread = 1 + JITTER * (2 * this.random() - 1);
		failure.timer = setTimeout(() => {
			failure.waiting = false;
			if (!failure.trying) this.forgetLater(key, failure);
			this.onDue(key);
		}, delay * spread);
		this.failures.set(key, failure);
	}

	/** A try of `key` starts: while it is in flight its last failure is kept,
	 *  so one slower than the forget delay still counts towards giving up. */
	trying(key: K): void {
		const failure = this.failures.get(key);
		if (!failure) return;
		failure.trying = true;
		if (failure.waiting) return;
		clearTimeout(failure.timer);
		failure.timer = undefined;
	}

	private forgetLater(key: K, failure: Failure): void {
		failure.timer = setTimeout(() => {
			if (this.failures.get(key) === failure) this.failures.delete(key);
		}, FORGET_AFTER_MS);
	}

	/** A load of `key` succeeded, or its failures no longer matter. */
	clear(key: K): void {
		clearTimeout(this.failures.get(key)?.timer);
		this.failures.delete(key);
	}
}
