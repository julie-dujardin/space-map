/** The drawer's members model: the shared members tab (groups list notable
 *  members, bodies list moons), split-comet fragments, mission craft, and the
 *  overview strip each feeds. */

import { STRIP_CAPACITY } from '../members/MemberStrip.svelte';
import { CAT_PROBES, CAT_SATELLITES, fetchGroupIndex } from '#lib/fetch/groups/registry.ts';
import {
	localizeLink,
	type NotableMemberEntry,
	type ObjectDetailData
} from '#lib/fetch/objects/object-data.ts';
import type { GroupDetailData } from '#lib/fetch/groups/details.ts';
import { systemMemberNames } from '../members/member-link';
import type { AppState } from '#lib/state/app-state.svelte.ts';
import type { CategoryConfig } from '#lib/state/category-config.ts';
import { groupHref, tabHref } from '#lib/state/focus-link.ts';
import { localizeTargets, targetVisits, type TargetVisit } from '#lib/probes/target-list.ts';
import * as m from '#lib/paraglide/messages.js';

export interface MembersStateDeps {
	isGroupMode: () => boolean;
	cat: () => CategoryConfig;
	data: () => ObjectDetailData | null;
	groupDetail: () => GroupDetailData | null;
	appState: () => AppState;
}

/** An overview member strip (same card UI, different sources): body
 *  moons/sats, surface features, split-comet fragments, mission craft. Each
 *  model exposes its own; OverviewPanel orders and renders them. */
export interface OverviewStrip {
	members: NotableMemberEntry[];
	localizedNames?: Record<string, string>;
	localizedDescriptions?: Record<string, string>;
	totalCount: number;
	heading: string;
	seeAllHref?: string;
	onSeeAll: () => void;
	/** Show "See all" even when the strip holds every member — for a
	 *  destination that carries more than the list. */
	alwaysSeeAll?: boolean;
	focusMovesCamera?: boolean;
}

export class MembersState {
	// Earth folds its artificial satellites into the moons section: the Moon plus
	// curated featured sats (ISS, Hubble, Starlink), "+N more" → the group page.
	readonly satellitesGroup: string | undefined;
	readonly notableMembers: NotableMemberEntry[] | undefined;
	readonly memberNames: Record<string, string> | undefined;
	readonly memberDescriptions: Record<string, string> | undefined;
	readonly memberTotal: number;
	readonly membersHeading: string;
	readonly membersTabLabel: string;
	readonly showMembersTab: boolean;
	readonly seeAllMembersHref: string | undefined;

	// Split-comet fragments: a strip + tab on the intact parent comet, mirroring
	// moons. `fragmentOf` (the fragment side) drives the breadcrumb + a card.
	readonly notableFragments: NotableMemberEntry[] | undefined;
	readonly fragmentNames: Record<string, string> | undefined;
	readonly fragmentTotal: number;
	readonly fragmentOf: NonNullable<ObjectDetailData['global']>['fragment_of'] | undefined;
	readonly showFragmentsTab: boolean;

	// Probe mission: the mission cross-ref tile lives in SatCrossRefs; the
	// primary craft still shows a strip of its sibling craft.
	readonly missionMembers: NotableMemberEntry[] | undefined;

	// Probes whose events target this body, or any member of this collection:
	// a strip + tab, mirroring moons.
	readonly probes: NotableMemberEntry[] | undefined;
	readonly probeNames: Record<string, string> | undefined;
	readonly probeTargetNames: Record<string, string> | undefined;
	readonly probeTotal: number;
	readonly showProbesTab: boolean;

	// Asteroid/comet SBDB zones (orbit_class), distinct from earth_orbit_class
	// satellite zones; their overview drops the notable-members strip.
	readonly isSmallBodyZone: boolean;

	readonly membersStrip: OverviewStrip | null;
	readonly fragmentsStrip: OverviewStrip | null;
	readonly missionStrip: OverviewStrip | null;
	readonly probesStrip: OverviewStrip | null;
	readonly targetsStrip: OverviewStrip | null;

	// A probe's own destination list, read off its curated events — the body
	// side's probes list mirrored. One derivation feeds the strip, the
	// Targets tab and its badge, so they cannot disagree.
	readonly targetVisits: TargetVisit[];

	// "+N more" matches the Satellites group's categorized member total (group
	// index `n`), not Earth's raw satcat tally, which includes debris.
	#satelliteGroupCount = $state(0);

	readonly seeAllMembers: () => void;

	constructor(d: MembersStateDeps) {
		this.satellitesGroup = $derived(
			d.isGroupMode() ? undefined : d.data()?.global?.satellites_group
		);
		$effect(() => {
			const slug = this.satellitesGroup;
			if (!slug) return;
			fetchGroupIndex().then((idx) => (this.#satelliteGroupCount = idx[slug]?.n ?? 0));
		});
		// A rocket's members are its spent stages: its page lists what it launched,
		// unless none of that has a page.
		const listsPayloads = $derived(!!d.groupDetail()?.global?.payload_page_count);
		this.notableMembers = $derived(
			d.isGroupMode()
				? listsPayloads
					? d.groupDetail()?.global?.notable_payloads
					: d.groupDetail()?.global?.notable_members
				: this.satellitesGroup
					? [
							...(d.data()?.global?.notable_moons ?? []),
							...(d.data()?.global?.notable_satellites ?? [])
						]
					: d.data()?.global?.notable_moons
		);
		this.memberNames = $derived(
			d.isGroupMode()
				? d.cat().satelliteSystems
					? systemMemberNames(d.groupDetail()?.global?.notable_members, d.groupDetail()?.localized)
					: d.groupDetail()?.localized?.notable_member_names
				: this.satellitesGroup
					? {
							...d.data()?.localized?.notable_moon_names,
							...d.data()?.localized?.notable_satellite_names
						}
					: d.data()?.localized?.notable_moon_names
		);
		this.memberDescriptions = $derived(
			d.isGroupMode() ? d.groupDetail()?.localized?.notable_member_descriptions : undefined
		);
		const isFigure = $derived(d.groupDetail()?.global?.type === 'sky_constellation');
		const childCount = (slug: string) =>
			d.groupDetail()?.localized?.child_groups?.find((c) => c.primary_id === slug)?.n ?? 0;
		this.memberTotal = $derived(
			d.isGroupMode()
				? // Search has no figure stars, so a figure lists the stars it holds.
					isFigure
					? (this.notableMembers?.length ?? 0)
					: d.cat().spacecraft
						? childCount(CAT_SATELLITES) + childCount(CAT_PROBES)
						: ((listsPayloads
								? d.groupDetail()?.global?.payload_page_count
								: d.groupDetail()?.global?.member_count) ?? 0)
				: (d.data()?.global?.moon_count ?? 0) +
						(this.satellitesGroup ? this.#satelliteGroupCount : 0)
		);
		// A split-comet family group lists fragments; a mission group lists its craft.
		const isSplitCometGroup = $derived(d.groupDetail()?.global?.type === 'split_comet');
		const isMissionGroup = $derived(d.groupDetail()?.global?.type === 'mission');
		this.membersHeading = $derived(
			d.isGroupMode()
				? isSplitCometGroup
					? m.fragments_section()
					: isMissionGroup
						? m.mission_members_section()
						: isFigure
							? m.group_stat_stars()
							: listsPayloads
								? m.payloads_notable()
								: d.cat().spacecraft
									? m.probes_section()
									: m.members_notable()
				: this.satellitesGroup
					? m.satellites_section()
					: m.moons_section()
		);
		this.membersTabLabel = $derived(
			d.isGroupMode()
				? isSplitCometGroup
					? m.tab_fragments()
					: isMissionGroup
						? m.mission_members_section()
						: isFigure
							? m.group_stat_stars()
							: listsPayloads
								? m.group_stat_payloads()
								: d.cat().moons
									? m.tab_moons()
									: m.tab_members()
				: m.tab_moons()
		);
		const hasMembers = $derived(!!this.notableMembers && this.notableMembers.length > 0);
		// Tab only earns its place past the overview strip's capacity; ≤5 fit there.
		// Earth's Satellites strip sends "+N more" to the group, so no in-drawer tab.
		// A dwarf lineup is its own complete member list, so it needs none.
		this.showMembersTab = $derived(
			hasMembers &&
				!this.satellitesGroup &&
				this.memberTotal > STRIP_CAPACITY &&
				!d.cat().membersShownInFull
		);
		// Earth's satellites live on their own collection page rather than a tab here.
		// So is the Spacecraft page's sample of probes.
		const seeAllGroup = $derived(
			this.satellitesGroup ?? (d.cat().spacecraft ? CAT_PROBES : undefined)
		);
		this.seeAllMembersHref = $derived(
			seeAllGroup
				? groupHref(d.appState(), seeAllGroup, this.membersHeading)
				: tabHref(d.appState(), 'members')
		);
		this.seeAllMembers = () => {
			if (seeAllGroup) d.appState()?.setGroup(seeAllGroup, this.membersHeading);
			else d.appState().setTab('members');
		};

		this.notableFragments = $derived(d.isGroupMode() ? undefined : d.data()?.global?.fragments);
		this.fragmentNames = $derived(d.data()?.localized?.fragment_names);
		this.fragmentTotal = $derived(d.data()?.global?.fragment_count ?? 0);
		this.fragmentOf = $derived.by(() => {
			const link = d.isGroupMode() ? undefined : d.data()?.global?.fragment_of;
			return link && localizeLink(link, d.data()?.localized);
		});
		const hasFragments = $derived(!!this.notableFragments && this.notableFragments.length > 0);
		this.showFragmentsTab = $derived(hasFragments && this.fragmentTotal > STRIP_CAPACITY);

		this.missionMembers = $derived(d.isGroupMode() ? undefined : d.data()?.global?.mission_members);
		const missionMemberNames = $derived(d.data()?.localized?.mission_member_names);
		const missionMemberTotal = $derived(d.data()?.global?.mission_member_count ?? 0);
		const hasMissionMembers = $derived(!!this.missionMembers && this.missionMembers.length > 0);
		const missionLink = $derived.by(() => {
			const link = d.data()?.global?.mission;
			return link && localizeLink(link, d.data()?.localized);
		});
		const seeAllMissionMembersHref = $derived(
			missionLink ? groupHref(d.appState(), missionLink.primary_id, missionLink.name) : undefined
		);
		const seeAllMissionMembers = () => {
			if (missionLink) d.appState()?.setGroup(missionLink.primary_id, missionLink.name);
		};

		// A collection lists the probes sent to any of its members; a body lists
		// the ones sent to it. Same field names either side, same list UI.
		this.probes = $derived(
			d.isGroupMode() ? d.groupDetail()?.global?.probes : d.data()?.global?.probes
		);
		this.probeNames = $derived(
			d.isGroupMode() ? d.groupDetail()?.localized?.probe_names : d.data()?.localized?.probe_names
		);
		this.probeTotal = $derived(
			(d.isGroupMode() ? d.groupDetail()?.global?.probe_count : d.data()?.global?.probe_count) ?? 0
		);
		// Localized labels for the bodies a probe row names — the members of a
		// collection, or of a planetary system on its barycenter's page.
		this.probeTargetNames = $derived(
			d.isGroupMode() ? d.groupDetail()?.localized?.body_names : d.data()?.localized?.body_names
		);
		const hasProbes = $derived(!!this.probes && this.probes.length > 0);
		// Present from the first probe: the tab carries the exploration blurb the strip doesn't.
		this.showProbesTab = $derived(hasProbes);

		this.isSmallBodyZone = $derived(d.groupDetail()?.global?.type === 'orbit_class');

		// Lineup/small-body/Solar-System/ring/system pages route members through their own
		// hero or tiles, so they drop the plain members strip.
		this.membersStrip = $derived.by(() => {
			const cat = d.cat();
			if (
				!this.notableMembers?.length ||
				cat.lineup ||
				cat.solarSystem ||
				cat.ringSystems ||
				cat.satelliteSystems ||
				// A property collection lists every member below with its own drawing;
				// a strip of photographs above it would be the same bodies said worse.
				cat.property ||
				this.isSmallBodyZone ||
				cat.smallBody
			) {
				return null;
			}
			return {
				members: this.notableMembers,
				localizedNames: this.memberNames,
				localizedDescriptions: this.memberDescriptions,
				// The Spacecraft page's sample is of Probes, not of its own total.
				totalCount: cat.spacecraft ? childCount(CAT_PROBES) : this.memberTotal,
				heading: this.membersHeading,
				seeAllHref: this.seeAllMembersHref,
				onSeeAll: this.seeAllMembers,
				alwaysSeeAll: cat.spacecraft
			};
		});
		this.fragmentsStrip = $derived.by(() => {
			if (!hasFragments || !this.notableFragments) return null;
			return {
				members: this.notableFragments,
				localizedNames: this.fragmentNames,
				totalCount: this.fragmentTotal,
				heading: m.fragments_section(),
				seeAllHref: tabHref(d.appState(), 'fragments'),
				onSeeAll: () => d.appState().setTab('fragments'),
				focusMovesCamera: false
			};
		});
		this.missionStrip = $derived.by(() => {
			if (!hasMissionMembers || !this.missionMembers) return null;
			return {
				members: this.missionMembers,
				localizedNames: missionMemberNames,
				totalCount: missionMemberTotal,
				heading: m.mission_members_section(),
				seeAllHref: seeAllMissionMembersHref,
				onSeeAll: seeAllMissionMembers
			};
		});
		this.probesStrip = $derived.by(() => {
			if (!hasProbes || !this.probes) return null;
			return {
				members: this.probes,
				localizedNames: this.probeNames,
				totalCount: this.probeTotal,
				heading: m.probes_section(),
				seeAllHref: tabHref(d.appState(), 'probes'),
				onSeeAll: () => d.appState().setTab('probes'),
				// The tab exists from the first probe, and once promoted out of the bar
				// this link is the only way to reach it.
				alwaysSeeAll: true
			};
		});

		this.targetVisits = $derived(
			d.isGroupMode()
				? []
				: targetVisits(
						localizeTargets(d.data()?.global?.events?.items ?? [], d.data()?.localized?.link_names)
					)
		);
		this.targetsStrip = $derived.by(() => {
			if (this.targetVisits.length === 0) return null;
			return {
				members: this.targetVisits.map((v) => ({
					name: v.target.name,
					id: v.objectId,
					thumbnail: v.target.thumbnail
				})),
				totalCount: this.targetVisits.length,
				heading: m.tab_targets(),
				seeAllHref: tabHref(d.appState(), 'targets'),
				onSeeAll: () => d.appState().setTab('targets')
			};
		});
	}
}
