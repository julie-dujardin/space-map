/** A redeploy is told once, and not to a page that has left. */

import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const { versions } = vi.hoisted(() => ({ versions: { live: { a: '1' } } }));
vi.mock('#lib/fetch/data-base.ts', () => ({
	dataBase: () => '',
	getDataVersions: () => versions.live
}));

import { watchDataVersion } from './version-check';

const page = Object.assign(new EventTarget(), { visibilityState: 'visible' });
const refocus = () => page.dispatchEvent(new Event('visibilitychange'));
const settled = () => new Promise((resolve) => setTimeout(resolve));

beforeEach(() => {
	vi.stubGlobal('document', page);
	vi.stubGlobal('fetch', async () => Response.json({ versions: { a: '2' } }));
});
afterEach(() => vi.unstubAllGlobals());

it('tells of a redeploy once', async () => {
	const onStale = vi.fn();
	const stop = watchDataVersion(onStale);
	refocus();
	refocus();
	await settled();
	refocus();
	await settled();
	expect(onStale).toHaveBeenCalledTimes(1);
	stop();
});

it('tells nothing when the watch stops during a check', async () => {
	const onStale = vi.fn();
	const stop = watchDataVersion(onStale);
	refocus();
	stop();
	await settled();
	expect(onStale).not.toHaveBeenCalled();
});
