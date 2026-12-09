import { describe, expect, it, vi } from 'vitest';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import { ensureExtrasolarBody } from './extrasolar';

const { lookup, loadStarBody } = vi.hoisted(() => ({
	lookup: vi.fn(),
	loadStarBody: vi.fn(async (record: { id: number }) => ({
		data: { id: `x-${record.id}` },
		extrasolar: { record }
	}))
}));
vi.mock('#lib/fetch/extrasolar/lookup.ts', () => ({
	extrasolarLookup: { lookup, homeGalaxy: async () => null }
}));
vi.mock('#lib/scene/focus/star-focus.ts', () => ({ loadStarBody }));

describe('ensureExtrasolarBody', () => {
	it('keeps one body for a star asked for twice at once', async () => {
		lookup.mockResolvedValue({ kind: 'live', record: { id: 7, metadata: {} } });
		const kept = new Map<string, PositionedBody>();
		const added: PositionedBody[] = [];
		const ctx = {
			getBody: (id: string) => kept.get(id),
			bodies: {
				addExtrasolar: (body: PositionedBody) => {
					added.push(body);
					kept.set(body.data.id, body);
				}
			}
		} as unknown as ContextManager;
		await Promise.all([ensureExtrasolarBody(ctx, 'x-7'), ensureExtrasolarBody(ctx, 'x-7')]);
		expect(loadStarBody).toHaveBeenCalledTimes(2);
		expect(added).toHaveLength(2);
		expect(added[1]).toBe(added[0]);
	});
});
