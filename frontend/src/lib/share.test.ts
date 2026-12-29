import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('svelte-sonner', () => ({ toast }));

import { shareUrl } from './share';

/** The browser's part: a share sheet that rejects with `sheet`, and a clipboard. */
function browser(sheet: string | null, clipboard: 'works' | 'refuses') {
	vi.stubGlobal('window', { location: { href: 'https://example.com/p/399' } });
	vi.stubGlobal('navigator', {
		share: sheet ? vi.fn().mockRejectedValue(new DOMException('no', sheet)) : undefined,
		clipboard: {
			writeText:
				clipboard === 'works'
					? vi.fn().mockResolvedValue(undefined)
					: vi.fn().mockRejectedValue(new DOMException('no', 'NotAllowedError'))
		}
	});
}

beforeEach(() => vi.spyOn(console, 'warn').mockImplementation(() => {}));
afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	toast.success.mockClear();
	toast.error.mockClear();
});

describe('shareUrl', () => {
	it('says nothing when the reader closes the sheet', async () => {
		browser('AbortError', 'works');
		await shareUrl('Earth');
		expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
		expect(toast.error).not.toHaveBeenCalled();
	});

	it('copies the link when the sheet fails', async () => {
		browser('NotAllowedError', 'works');
		await shareUrl('Earth');
		expect(navigator.clipboard.writeText).toHaveBeenCalledWith('https://example.com/p/399');
		expect(toast.success).toHaveBeenCalledOnce();
	});

	it('tells the reader when the link cannot be copied', async () => {
		browser(null, 'refuses');
		await shareUrl('Earth');
		expect(toast.error).toHaveBeenCalledOnce();
	});
});
