/**
 * The out-of-range notice clears the arrival toast that says the focused object
 * has no place at this date, once the date gives it one.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const { toast } = vi.hoisted(() => ({
	toast: { warning: vi.fn(), info: vi.fn(), dismiss: vi.fn() }
}));
vi.mock('svelte-sonner', () => ({ toast }));

import { UNPLACED_TOAST, dismissNotice, noticeDateJump, showNotice } from './notices';
import type { UncoveredBodies } from '#lib/scene/notice.ts';

const quiet = {
	topic: 'out-of-range' as const,
	satellites: null,
	majorBodies: null,
	bodies: [] as UncoveredBodies[]
};

describe('unplaced arrival toast', () => {
	beforeEach(() => vi.clearAllMocks());

	it('stays while the focused object is out of range', () => {
		showNotice({ ...quiet, focusedOutOfRange: 'naif-399' });
		expect(toast.dismiss).not.toHaveBeenCalledWith(UNPLACED_TOAST);
	});

	it('goes when only other groups are out of range', () => {
		showNotice({ ...quiet, focusedOutOfRange: null, majorBodies: { side: 'after', jd: 2470000 } });
		expect(toast.dismiss).toHaveBeenCalledWith(UNPLACED_TOAST);
	});

	it('goes when the out-of-range notice is dismissed', () => {
		dismissNotice('out-of-range');
		expect(toast.dismiss).toHaveBeenCalledWith(UNPLACED_TOAST);
	});

	it('is left alone by the coverage pause', () => {
		dismissNotice('coverage-pause');
		expect(toast.dismiss).not.toHaveBeenCalledWith(UNPLACED_TOAST);
	});
});

describe('closed out-of-range notice', () => {
	const bodies = (name: string): UncoveredBodies[] => [
		{ side: 'after', jd: 2470000, ids: [name], names: [name] }
	];

	it('returns for a new kind, not for another body', () => {
		dismissNotice('out-of-range');
		vi.clearAllMocks();
		showNotice({ ...quiet, focusedOutOfRange: null, bodies: bodies('Pan') });
		toast.warning.mock.lastCall![1].onDismiss();
		showNotice({ ...quiet, focusedOutOfRange: null, bodies: bodies('Atlas') });
		expect(toast.warning).toHaveBeenCalledTimes(1);
		showNotice({ ...quiet, focusedOutOfRange: 'naif-399', bodies: bodies('Atlas') });
		expect(toast.warning).toHaveBeenCalledTimes(2);
		dismissNotice('out-of-range');
	});

	it('returns for another selected body', () => {
		showNotice({ ...quiet, focusedOutOfRange: 'naif-715' });
		toast.warning.mock.lastCall![1].onDismiss();
		vi.clearAllMocks();
		showNotice({ ...quiet, focusedOutOfRange: 'naif-715', bodies: [] });
		expect(toast.warning).not.toHaveBeenCalled();
		showNotice({ ...quiet, focusedOutOfRange: 'naif-618' });
		expect(toast.warning).toHaveBeenCalledTimes(1);
		dismissNotice('out-of-range');
	});

	it('returns with the first report after the reader moved the date', () => {
		showNotice({ ...quiet, focusedOutOfRange: null, bodies: bodies('Pan') });
		toast.warning.mock.lastCall![1].onDismiss();
		vi.clearAllMocks();
		noticeDateJump();
		showNotice({ ...quiet, focusedOutOfRange: null, bodies: bodies('Atlas') });
		expect(toast.warning).toHaveBeenCalledTimes(1);
		dismissNotice('out-of-range');
	});

	it('returns on a jump past the other end of the data', () => {
		showNotice({ ...quiet, focusedOutOfRange: null, majorBodies: { side: 'after', jd: 2470000 } });
		toast.warning.mock.lastCall![1].onDismiss();
		vi.clearAllMocks();
		showNotice({
			...quiet,
			focusedOutOfRange: null,
			majorBodies: { side: 'before', jd: 2400000 }
		});
		expect(toast.warning).toHaveBeenCalledTimes(1);
		dismissNotice('out-of-range');
	});
});

/** The lines name the bodies whose own kernels end, and stay short. */
describe('out-of-range lines', () => {
	beforeEach(() => vi.clearAllMocks());
	// Noon UTC, Jan 1, 2050: the day printed stays put across most time zones.
	const jd = 2469808;
	const shown = (): string => toast.warning.mock.calls[0][1].description;

	it('names the bodies past their kernels, by edge', () => {
		showNotice({
			...quiet,
			focusedOutOfRange: null,
			bodies: [{ side: 'after', jd, ids: ['naif-715', 'naif-999'], names: ['Puck', 'Pluto'] }]
		});
		expect(shown()).toBe('Puck and Pluto: no data after Jan 1, 2050');
	});

	it('counts the names past the first three', () => {
		const names = ['Pan', 'Daphnis', 'Atlas', 'Prometheus', 'Pandora'];
		showNotice({
			...quiet,
			focusedOutOfRange: null,
			bodies: [{ side: 'outside', ids: names, names }]
		});
		expect(shown()).toBe('Pan, Daphnis, Atlas, and 2 more: no data at this time');
	});

	it('says the whole ephemeris ends before the bodies with edges of their own', () => {
		showNotice({
			...quiet,
			focusedOutOfRange: null,
			majorBodies: { side: 'before', jd },
			bodies: [{ side: 'after', jd, ids: ['naif-999'], names: ['Pluto'] }]
		});
		expect(shown().split('\n')).toEqual([
			'Planets and moons: no data before Jan 1, 2050',
			'Pluto: no data after Jan 1, 2050'
		]);
	});
});

describe('coverage pause', () => {
	beforeEach(() => vi.clearAllMocks());
	const edge = {
		topic: 'coverage-pause',
		name: 'Earth',
		direction: 'forward',
		jd: 2469808
	} as const;

	it('says where the data ends when playback ran into the edge', () => {
		showNotice(edge);
		expect(toast.info.mock.calls[0][0]).toBe('Reached end of available data');
	});

	it('says that the date changed when a date past the edge was asked for', () => {
		showNotice({ ...edge, asked: 2469808 + 365 });
		expect(toast.info.mock.calls[0][0]).toBe('Date changed');
		expect(toast.info.mock.calls[0][1].description).toBe(
			'Earth has no position data at Jan 1, 2051. The map now shows Jan 1, 2050.'
		);
	});
});
