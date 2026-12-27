<script lang="ts">
	import PaginatedMemberList from '../members/PaginatedMemberList.svelte';
	import SourcesFooter from '../sections/SourcesFooter.svelte';
	import type { MembersState } from '../state/members-state.svelte';
	import type { LineupHero } from '../charts/lineup-hero.svelte';
	import type { GroupDetailData } from '#lib/fetch/groups/details.ts';
	import type { PositionedBody } from '#lib/types/objects.ts';

	interface Props {
		isGroupMode: boolean;
		groupDetail: GroupDetailData | null;
		body: PositionedBody | null;
		members: MembersState;
		lineup: LineupHero;
	}

	let { isGroupMode, groupDetail, body, members, lineup }: Props = $props();
</script>

<div class="flex flex-col gap-4">
	{#if isGroupMode && groupDetail?.global}
		<PaginatedMemberList
			source={groupDetail.global.type === 'sky_constellation'
				? { kind: 'list', key: groupDetail.global.slug }
				: { kind: 'group', slug: groupDetail.global.slug }}
			totalCount={members.memberTotal}
			localizedNames={members.memberNames}
			localizedDescriptions={members.memberDescriptions}
			fallback={members.notableMembers ?? []}
		/>
	{:else if body && members.notableMembers && members.notableMembers.length > 0}
		<PaginatedMemberList
			source={{ kind: 'parent', parentId: body.data.id }}
			totalCount={members.memberTotal}
			localizedNames={members.memberNames}
			fallback={members.notableMembers}
		/>
	{/if}
	<!-- Credits for the lineup this tab draws. -->
	{#if lineup.isMoonLineup || lineup.membersLineup}
		<SourcesFooter
			global={null}
			pck={lineup.pck}
			works={lineup.shapeWorks}
			lightcurvePole={lineup.lightcurvePole}
			wikidata={lineup.wikidata}
			sbdb={lineup.sbdb}
			imagery={lineup.imagery}
		/>
	{/if}
</div>
