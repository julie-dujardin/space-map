/** A toast the reader closed stays away while its state goes on, and comes back
 *  for something new. */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const { toast } = vi.hoisted(() => ({ toast: { warning: vi.fn(), dismiss: vi.fn() } }));
vi.mock('svelte-sonner', () => ({ toast }));

import { endLastingToast, showLastingToast } from './lasting-toast';

const show = (...about: string[]) => showLastingToast('warning', 'id', 'text', { about });
/** What Sonner calls when the reader closes the toast shown last. */
const close = () => toast.warning.mock.lastCall![1].onDismiss();

describe('lasting toast', () => {
	beforeEach(() => {
		endLastingToast('id');
		vi.clearAllMocks();
	});

	it('does not time out, and updates in place', () => {
		show();
		show();
		expect(toast.warning).toHaveBeenCalledTimes(2);
		expect(toast.warning).toHaveBeenLastCalledWith(
			'text',
			expect.objectContaining({ id: 'id', duration: Infinity })
		);
	});

	it('stays closed while the state goes on', () => {
		show('a', 'b');
		close();
		show('a', 'b');
		show('b');
		expect(toast.warning).toHaveBeenCalledTimes(1);
	});

	it('comes back for each report that does not say what it is about', () => {
		showLastingToast('warning', 'id', 'text');
		close();
		showLastingToast('warning', 'id', 'text');
		expect(toast.warning).toHaveBeenCalledTimes(2);
	});

	it('comes back for something new', () => {
		show('a');
		close();
		show('a', 'b');
		expect(toast.warning).toHaveBeenCalledTimes(2);
	});

	it('comes back for something that left and returned', () => {
		show('a', 'b');
		close();
		show('b');
		show('a', 'b');
		expect(toast.warning).toHaveBeenCalledTimes(2);
	});

	it('comes back once the state has ended, which is not the reader closing it', () => {
		show('a');
		const ended = toast.warning.mock.lastCall![1].onDismiss;
		endLastingToast('id');
		expect(toast.dismiss).toHaveBeenCalledWith('id');
		show('a');
		ended();
		show('a');
		expect(toast.warning).toHaveBeenCalledTimes(3);
	});
});
