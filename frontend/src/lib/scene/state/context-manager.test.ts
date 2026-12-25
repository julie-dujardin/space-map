import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import type * as Registry from '#lib/fetch/groups/registry.ts';

const fetchEarthGroupMembers = vi.hoisted(() => vi.fn());
vi.mock('#lib/fetch/groups/membership.ts', () => ({ fetchEarthGroupMembers }));
vi.mock('#lib/fetch/groups/registry.ts', async (original) => ({
	...(await original<typeof Registry>()),
	fetchGroupIndex: async () => ({ leo: { applies_to: 'earth_sat', n: 1 } })
}));

import { CAT_SATELLITES } from '#lib/fetch/groups/registry.ts';
import { ContextManager } from './context-manager.svelte';

const sat = (id: string) =>
	({ data: { id, objectType: ObjectType.SPACECRAFT } }) as unknown as PositionedBody;

describe('ContextManager.isMemberOfActiveGroup', () => {
	beforeEach(() => {
		fetchEarthGroupMembers.mockReset();
	});

	it('answers undefined until the members are loaded', async () => {
		let land!: (ids: Set<string>) => void;
		fetchEarthGroupMembers.mockReturnValue(new Promise((resolve) => (land = resolve)));
		const ctx = new ContextManager();
		const job = ctx.applyGroupFilter('leo');
		expect(ctx.isMemberOfActiveGroup(sat('in'))).toBeUndefined();
		await vi.waitFor(() => expect(fetchEarthGroupMembers).toHaveBeenCalled());
		land(new Set(['in']));
		await job;
		expect(ctx.isMemberOfActiveGroup(sat('in'))).toBe(true);
		expect(ctx.isMemberOfActiveGroup(sat('out'))).toBe(false);
	});

	it('answers undefined after the members did not load', async () => {
		fetchEarthGroupMembers.mockRejectedValue(new Error('offline'));
		const ctx = new ContextManager();
		await expect(ctx.applyGroupFilter('leo')).rejects.toThrow('offline');
		expect(ctx.isMemberOfActiveGroup(sat('in'))).toBeUndefined();
	});

	it('knows a member by type while the filter has it out of the index', async () => {
		const ctx = new ContextManager();
		await ctx.applyGroupFilter(CAT_SATELLITES);
		expect(ctx.getBody('in')).toBeUndefined();
		expect(ctx.isMemberOfActiveGroup(sat('in'))).toBe(true);
	});
});
