/**
 * The star system of the focused body. Every point of the system draws as an
 * exact star while the focus is in the system, because the float32 place of a
 * row moves in steps when the camera is near it.
 *
 * Each drawn pair of the system puts its two members on its orbit about the
 * pair's body, as a planet orbits its star. The star bodies keep their IDs, so
 * focus, labels, trails and picks take them by the paths of the planets. A
 * star takes its orbit once the focus is in its system. It leaves it once the
 * focus has left, the camera is out of the lens range of each black hole on a
 * drawn pair, and the orbit has faded out: till then a hole that shows keeps
 * its place, its companion and its disk's share of the light.
 *
 * The body of the root is the centre of the system, as the Sun is the centre of
 * the solar system. It carries the halo and name of the system while the focus
 * is in the system, with no threshold of its own. Every other point on no
 * drawn orbit takes the tiers of a planet, by its distance from the centre. A
 * star on the barycentre of the pair that a node frames takes over the node:
 * the star carries the halo, and the node draws none, also on its own page. A
 * held star that hosts planets takes over its point the same way, and draws in
 * its stead.
 *
 * A focused galaxy, star cluster or group of galaxies is a system of the
 * members that its row lists, with no pairs: it is the centre, and its members
 * take the tiers of stars on no orbit.
 */

import { ExtrasolarStaleError } from '#lib/fetch/extrasolar/files.ts';
import { extrasolarObjectId, tableOf } from '#lib/fetch/extrasolar/ids.ts';
import {
	GALAXY_GROUP_SLUG,
	ULX_SLUG,
	extrasolarLookup,
	homeRow,
	isPlace,
	memberIds,
	placeRoot,
	type ExtrasolarLookup,
	type ExtrasolarRecord
} from '#lib/fetch/extrasolar/lookup.ts';
import type { PlanetIndex } from '#lib/fetch/extrasolar/planets.ts';
import {
	loadSystemNodes,
	orbitPlacement,
	systemPointIds,
	systemRoot,
	type HeldStarValues,
	type SystemNode
} from '#lib/fetch/extrasolar/systems.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { AU_SCALE, kmToScene } from '#lib/math/units.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { isRemnantClass, lensRsKm, neutronStar } from '#lib/scene/black-hole/compact.ts';
import { lensRange } from '#lib/scene/black-hole/hole.ts';
import { putOnOrbit, takeOffOrbit } from '#lib/scene/position/placement.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import { bpRpFromTeff, starCssColour } from '#lib/scene/starfield/colour.ts';
import { dwarfOfMass } from '#lib/scene/starfield/dwarf.ts';
import { colourBv, gEstimate, starRadiusKm } from '#lib/scene/starfield/record.ts';
import { EXTRASOLAR_KEPT } from '#lib/scene/state/bodies.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { pxPerRad, systemShown } from '#lib/scene/visibility/system-fade.ts';
import type { PositionedBody, StarAnchor } from '#lib/types/objects.ts';
import {
	drawnPairs,
	framedPair,
	haloCarrier,
	heldHosts,
	keptLight,
	lightFaintCompanions,
	nodePlace,
	pairElements,
	pairLight,
	splitLight,
	starsShare,
	type DrawnPair
} from './pair-orbits';
import type { SystemsFrame } from './systems';

/** Two bodies nearer than this (scene units) sit at one spot. */
const SAME_PLACE_SCENE = 1e-6;

/** What a star system draws up close, from its System rows. */
export interface StarSystemPlan {
	root: number;
	nodes: ReadonlyMap<number, SystemNode>;
	/** The IDs with a point of their own. */
	points: readonly number[];
	/** The pairs that draw, outermost first. */
	pairs: readonly DrawnPair[];
	/** The held host that took over each point, by point ID: the one source
	 *  of that link (see {@link heldHosts}). */
	heldHosts: ReadonlyMap<number, number>;
	/** The share of its light that each point of a drawn pair keeps, by point
	 *  ID. It is the light of its stars on no orbit (see {@link keptLight}). */
	keptLight: ReadonlyMap<number, number>;
	/** Every ID that needs a body: the root, the points, the drawn pairs and
	 *  members, and the held hosts. */
	ids: readonly number[];
}

/** One drawn pair in the scene. */
interface PairState {
	pair: DrawnPair;
	/** Its orbit is wide enough on screen to show. */
	shown: boolean;
	fade: SwitchFade;
	/** The share of the light of its point that its two stars draw. */
	handed: number;
	/** The share of the light of its point that stays with the point. */
	kept: number;
}

/** A system whose stars are on their orbits. */
interface DrawnSystem {
	plan: StarSystemPlan;
	pairs: PairState[];
	/** The members with light of their own. A resolved node has none. */
	stars: number[];
}

/** Members of a place that draw with it at most, in the order of its row.
 *  Each is a body with a label. The plan's bodies are pinned only once all
 *  of them are in, so they must fit the body LRU together, or the first
 *  ones, the place itself among them, are gone by then. */
export const PLACE_MEMBERS = EXTRASOLAR_KEPT / 2;

/** The rows of the system of `root` and the pairs in them. A galaxy, a
 *  cluster or a group is a system of its members, with no pairs. The galaxy
 *  of the Sun draws no members. The view is inside it, and its clusters draw
 *  already. A ULX candidate has no light, so it is not a drawn member. The
 *  rows come from `lookup`: the page's by default. */
export async function loadStarSystem(
	root: number,
	lookup: Pick<
		ExtrasolarLookup,
		'lookup' | 'live' | 'homeGalaxy' | 'tableNumber'
	> = extrasolarLookup
): Promise<StarSystemPlan> {
	const found = await lookup.lookup(root);
	if (found.kind === 'live' && isPlace(found.record)) {
		if ((await lookup.homeGalaxy()) === root) return placePlan(found.record, []);
		const ulx = await lookup.tableNumber(ULX_SLUG);
		const lit = memberIds(found.record).filter((id) => tableOf(id) !== ulx);
		return placePlan(found.record, lit.slice(0, PLACE_MEMBERS));
	}
	const rows = await loadSystemNodes(root, lookup);
	const nodes = new Map(rows.map((node) => [node.id, node]));
	const points = systemPointIds(rows[0]?.tree ?? [], rows);
	const pairs = drawnPairs(nodes);
	const members = pairs.flatMap(({ node, first, second }) => [node.id, first, second]);
	const ids = [...new Set([root, ...points, ...members])];
	return { root, nodes, points, pairs, heldHosts: new Map(), keptLight: new Map(), ids };
}

function placePlan(record: ExtrasolarRecord, members: number[]): StarSystemPlan {
	// A group has no point: its members are its light.
	const own = record.home === GALAXY_GROUP_SLUG ? [] : [record.id];
	return {
		root: record.id,
		nodes: new Map(),
		points: [...own, ...members],
		pairs: [],
		heldHosts: new Map(),
		keptLight: new Map(),
		ids: [record.id, ...members]
	};
}

/** The points of a system on no drawn orbit, or their held hosts, but for
 *  those on its centre. A point whose own pair draws is one of them: its pair
 *  is too tight to show from afar. */
function wideStars({ root, nodes, pairs, points, heldHosts }: StarSystemPlan): number[] {
	const taken = new Set(pairs.flatMap(({ first, second }) => [first, second]));
	const framed = framedPair(root, nodes, pairs);
	for (const id of [root, haloCarrier(root, nodes, pairs), framed?.node.id]) {
		if (id !== undefined) taken.add(id);
	}
	return points.filter((id) => !taken.has(id)).map((id) => heldHosts.get(id) ?? id);
}

/** A resolved node has no point, so its stars draw and it does not. */
function isResolved(plan: StarSystemPlan, id: number): boolean {
	const node = plan.nodes.get(id);
	return node !== undefined && node.members.length > 0 && !node.point;
}

function samePlace(a: Readonly<Vec3>, b: Readonly<Vec3>): boolean {
	return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) < SAME_PLACE_SCENE;
}

/**
 * Hold the bodies of a plan from the records of `lookup` (the page's by
 * default), and give them what a page and a drawn star need from the System
 * rows. A drawn pair with a member that has no body or no place leaves the
 * plan, and so does a held host with no body or whose point has no row.
 * `index` names the hosts. Each call gives the values again, because a body
 * that left the LRU comes back with the values of its record.
 */
export async function holdStarSystem(
	ctx: ContextManager,
	plan: StarSystemPlan,
	index: Pick<PlanetIndex, 'host'> | null = null,
	lookup?: Pick<ExtrasolarLookup, 'lookup' | 'live' | 'homeGalaxy'>
): Promise<StarSystemPlan> {
	await Promise.all(
		plan.ids.map((id) => ensureExtrasolarBody(ctx, extrasolarObjectId(id), lookup))
	);
	const anchor = (id: number) => ctx.getBody(extrasolarObjectId(id))?.extrasolar;
	for (const node of plan.nodes.values()) {
		const star = node.star && node.parent !== null ? anchor(node.id) : undefined;
		if (!star?.neutronStar) continue;
		// A held neutron star's Pulsar timing row is on its point.
		star.neutronStar = neutronStar(star.record, plan.nodes.get(node.parent!)?.timing ?? null);
		star.lensRsKm = lensRsKm(star.record, star.neutronStar);
	}
	const placeOf = (id: number): Vec3 | null =>
		nodePlace(id, plan.pairs, (at) => anchor(at)?.scene ?? null);
	const pairs = plan.pairs.filter(
		({ node, first, second }) =>
			placeOf(node.id) !== null && anchor(first) !== undefined && anchor(second) !== undefined
	);
	const insidePoints = new Map<number, number | null>();
	const keptLight = new Map<number, number>();
	for (const pair of pairs) {
		const star = anchor(pair.node.id);
		if (star && !pair.node.point) star.scene = placeOf(pair.node.id);
		const kept = describeMembers(ctx, plan, pair, insidePoints);
		if (kept > 0) keptLight.set(pair.node.id, kept);
	}
	// A node with no drawn orbit of its own sits at the pair it frames.
	for (const id of plan.nodes.keys()) {
		const framed = pairs.some((p) => p.node.id === id) ? null : framedPair(id, plan.nodes, pairs);
		const star = anchor(id);
		const at = framed && anchor(framed.node.id)?.scene;
		if (star && at) star.scene = at;
	}
	const named = heldHosts(plan.nodes, pairs, (id) => index?.host(id) !== undefined);
	await Promise.all(
		[...named.values()].map((id) => ensureExtrasolarBody(ctx, extrasolarObjectId(id), lookup))
	);
	const hosts = new Map<number, number>();
	for (const [point, host] of named) {
		const [from, star] = [anchor(point), ctx.getBody(extrasolarObjectId(host))];
		if (!from?.tree || !star?.extrasolar) continue;
		takeOver(star, from, plan.nodes.get(host)?.star ?? null);
		hosts.set(point, host);
	}
	const ids = [...new Set([...plan.ids, ...hosts.values()])];
	return { ...plan, pairs, heldHosts: hosts, keptLight, ids };
}

/** A held host draws at its point's place and row with its point's light, in
 *  its own colour and size. The point's anchor stays as it is: whatever draws
 *  the point asks the plan for its host. */
function takeOver(star: PositionedBody, point: StarAnchor, values: HeldStarValues | null): void {
	const host = star.extrasolar!;
	host.scene = point.scene;
	host.tree = point.tree;
	drawHeld(star, point.absMag, values?.teff ?? null, point.colour);
	star.data.starColor = starCssColour(host.teff, host.colour);
}

/** A held star that draws on its own: `absMag` of light, the colour of
 *  `teff`, else `colour`, and its sphere. It takes its radius only here, so
 *  the camera never frames a sphere that does not draw. A black hole has no
 *  sphere. */
function drawHeld(
	star: PositionedBody,
	absMag: number | null,
	teff: number | null,
	colour: number | null
): void {
	const anchor = star.extrasolar!;
	anchor.absMag = absMag;
	anchor.teff = teff;
	anchor.colour = teff === null ? colour : bpRpFromTeff(teff);
	anchor.radiusKm = anchor.lensRsKm === undefined ? starRadiusKm(anchor.record.metadata) : null;
	star.data.radiusKm = anchor.radiusKm ?? NaN;
}

/** An apparent magnitude as absolute G at the distance of the node. */
function absoluteAt(node: SystemNode, apparent: number | null): number | null {
	if (apparent === null || node.distance === null) return null;
	return apparent - 5 * Math.log10(node.distance) + 5;
}

/** The light, colour and size of the two members of a pair. A point splits
 *  its light over all its stars but the dark ones and the lens bodies, which
 *  draw on their own: a black hole's mass would take all of it. A dark member
 *  that no remnant class names may be a faint star. It takes its share of its
 *  star's light by {@link lightFaintCompanions}, and with no temperature of
 *  its own that of a dwarf of its mass. The result is the share
 *  of a point's light that its stars on no orbit keep. `insidePoints` holds
 *  the absolute G of each node inside a point, which its stars split. */
function describeMembers(
	ctx: ContextManager,
	plan: StarSystemPlan,
	pair: DrawnPair,
	insidePoints: Map<number, number | null>
): number {
	const { node, orbit } = pair;
	const body = (id: number) => ctx.getBody(extrasolarObjectId(id));
	const primary = body(node.primary!)?.extrasolar;
	const { members } = node;
	const values = members.map((m) => (m.id === null ? null : (plan.nodes.get(m.id)?.star ?? null)));
	const home = primary && homeRow(primary.record);
	const inPoint = node.point || insidePoints.has(node.id);
	const bv = inPoint && home ? colourBv(home) : null;
	const magnitudes = members.map((m) => {
		const v = inPoint ? gEstimate(m.vMag, bv, null) : m.vMag;
		return absoluteAt(node, m.gMag ?? v);
	});
	const total = node.point ? (primary?.absMag ?? null) : (insidePoints.get(node.id) ?? null);
	const masses = members.map((m, i) => values[i]?.mass ?? m.mass);
	const anchor = (id: number | null) => (id === null ? undefined : body(id)?.extrasolar);
	const lit = members.flatMap((m, i) =>
		values[i]?.dark || anchor(m.id)?.lensRsKm !== undefined ? [] : [i]
	);
	const split = inPoint
		? splitLight(
				total,
				lit.map((i) => magnitudes[i]),
				lit.map((i) => masses[i])
			)
		: lit.map((i) => magnitudes[i]);
	const light: (number | null)[] = members.map(() => null);
	lit.forEach((i, k) => (light[i] = split[k]));
	const faint = members.map(
		(m, i) =>
			values[i]?.dark === true &&
			values[i]?.classBasis === null &&
			!isRemnantClass(anchor(m.id)?.record.metadata.class ?? null) &&
			anchor(m.id)?.lensRsKm === undefined
	);
	lightFaintCompanions(light, masses, faint);
	for (const i of [orbit.first, orbit.second]) {
		const member = members[i];
		if (inPoint && member.kind === 'system') insidePoints.set(member.id!, light[i]);
		const star = body(member.id!);
		const anchor = star?.extrasolar;
		if (!star || !anchor) continue;
		const held = values[i];
		const dwarf = faint[i] && light[i] !== null ? dwarfOfMass(masses[i]!).teff : null;
		if (held) drawHeld(star, light[i], held.teff ?? dwarf, primary?.colour ?? null);
		const inner = plan.nodes.get(member.id!)?.primary;
		const look = inner ? body(inner)?.extrasolar : anchor;
		star.data.starColor = starCssColour(look?.teff ?? null, look?.colour ?? null);
	}
	return node.point ? keptLight(total, light, orbit) : 0;
}

export class FocusedStarSystem {
	private root: number | null = null;
	/** The plan of `root`, once its rows and bodies are in. */
	private plan: StarSystemPlan | null = null;
	/** The stars of `plan` on no drawn orbit and off its centre. */
	private wide: readonly number[] = [];
	/** The focused system and the ones that fade out, by root. */
	private readonly drawn = new Map<number, DrawnSystem>();
	private near: StarAnchor[] = [];
	private centreShares: ReadonlyMap<string, number> = new Map();
	private asked = false;
	/** Failed loads wait before they are asked for again. */
	private readonly retries: RetryBackoff<number>;

	constructor(
		private readonly ctx: ContextManager,
		/** Called when a load lands that the next frame should draw. */
		private readonly onChange: () => void
	) {
		this.retries = new RetryBackoff(onChange);
	}

	/** The IDs of the bodies to hold. */
	get ids(): readonly number[] {
		const plans = [this.plan, ...[...this.drawn.values()].map((system) => system.plan)];
		return [...new Set(plans.flatMap((plan) => plan?.ids ?? []))];
	}

	/** The stars whose records are in, nearest the camera first. */
	get stars(): readonly StarAnchor[] {
		return this.near;
	}

	/** The root of the focused system while its stars are on their orbits. */
	get drawnRoot(): number | undefined {
		return this.root !== null && this.drawn.has(this.root) ? this.root : undefined;
	}

	/** True while a drawn orbit fades in or out. */
	get fading(): boolean {
		for (const { pairs } of this.drawn.values()) {
			if (pairs.some(({ fade }) => fade.fading)) return true;
		}
		return false;
	}

	/** The share of each body on a drawn orbit that shows its halo, name and
	 *  line, by object ID, and 1 for a star on no orbit. A body with no share
	 *  is not in the map. */
	get shares(): ReadonlyMap<string, number> {
		const shares = new Map<string, number>();
		for (const id of this.wide) shares.set(extrasolarObjectId(id), 1);
		for (const { plan, pairs } of this.drawn.values()) {
			for (const { pair, fade } of pairs) {
				if (fade.share === 0) continue;
				shares.set(extrasolarObjectId(pair.first), fade.share);
				shares.set(extrasolarObjectId(pair.second), fade.share);
				// A star that takes over a wide node shares its place, so one halo
				// hands over to the other.
				const node = extrasolarObjectId(pair.node.id);
				const { nodes, pairs: all, heldHosts } = plan;
				const taken = haloCarrier(pair.node.id, nodes, all, heldHosts) !== pair.node.id;
				if (taken && this.wide.includes(pair.node.id)) {
					if (fade.share < 1) shares.set(node, 1 - fade.share);
					else shares.delete(node);
				}
			}
		}
		return shares;
	}

	/** The largest share of a drawn orbit. A star on no orbit shows from far
	 *  outside its system, so it does not make the sky that system's. */
	get orbitShare(): number {
		let largest = 0;
		for (const { pairs } of this.drawn.values()) {
			for (const { fade } of pairs) largest = Math.max(largest, fade.share);
		}
		return largest;
	}

	/** The most visible pair with an assumed placement. */
	get placementInView(): number | null {
		let found: number | null = null;
		let largest = 0;
		for (const { pairs } of this.drawn.values()) {
			for (const { pair, fade } of pairs) {
				if (fade.share <= largest || orbitPlacement(pair.orbit) === 'measured') continue;
				[found, largest] = [pair.node.id, fade.share];
			}
		}
		return found;
	}

	/** The share of the centre of each system in view that shows, by object ID:
	 *  1, or 0 while the focused body sits on it and its ring stands for both.
	 *  A node that a star takes over has 0, and its star 1. */
	/** The ID whose halo stands for `id`: the star that takes over a node, or
	 *  the root at the node's place, which shows one halo for both. */
	haloOf(id: number): number {
		if (!this.plan) return id;
		const { root, nodes, pairs, heldHosts } = this.plan;
		const own = haloCarrier(id, nodes, pairs, heldHosts);
		const centre = haloCarrier(root, nodes, pairs, heldHosts);
		const [at, centreAt] = [this.star(own)?.scene, this.star(centre)?.scene];
		return at && centreAt && samePlace(at, centreAt) ? centre : own;
	}

	get centres(): ReadonlyMap<string, number> {
		return this.centreShares;
	}

	/** Follow the focus. Call this after the bodies moved for the frame. */
	update(frame: SystemsFrame): void {
		const root = this.rootOf(frame.focused);
		if (root !== this.root) {
			this.root = root;
			this.plan = null;
			this.setWide([]);
			// A body that went past the LRU loads again on the way back.
			this.asked = false;
		}
		if (root !== null) this.ask(root);
		const plan = this.plan;
		if (plan && plan.pairs.length > 0 && !this.drawn.has(plan.root)) this.draw(plan);
		if (plan && this.wide.length === 0) this.setWide(wideStars(plan));
		for (const system of this.drawn.values()) this.step(system, frame);
		this.near = this.nearStars(frame.camera);
		this.centreShares = this.findCentres(frame);
	}

	/** A centre leaves with the last orbit of its system. */
	private findCentres({ focused, jd }: SystemsFrame): ReadonlyMap<string, number> {
		const plans = [...this.drawn.values()].map(({ plan }) => plan);
		if (this.plan && !this.drawn.has(this.plan.root)) plans.push(this.plan);
		const focusId = focused?.extrasolar?.id;
		const centres = new Map<string, number>();
		for (const { root, nodes, pairs, heldHosts } of plans) {
			const carrier = (id: number) => haloCarrier(id, nodes, pairs, heldHosts);
			const centre = this.body(carrier(root));
			const at = centre ? this.ctx.place(centre, jd) : null;
			if (!centre || !at) continue;
			const shown = focusId === undefined ? focused : this.body(carrier(focusId));
			const focus = shown && shown !== centre ? this.ctx.place(shown, jd) : null;
			centres.set(centre.data.id, focus && samePlace(focus, at) ? 0 : 1);
			// A node that a star takes over draws no halo, also as the focus.
			for (const id of focusId === undefined ? [root] : [root, focusId]) {
				if (carrier(id) === id) continue;
				centres.set(extrasolarObjectId(id), 0);
				centres.set(extrasolarObjectId(carrier(id)), 1);
			}
		}
		return centres;
	}

	/** The stars to draw at their exact place, nearest first. A held host
	 *  draws in its point's stead. */
	private nearStars([cx, cy, cz]: Readonly<Vec3>): StarAnchor[] {
		const ids = new Set<number>();
		const add = (plan: StarSystemPlan, id: number) => ids.add(plan.heldHosts.get(id) ?? id);
		if (this.plan) for (const id of this.plan.points) add(this.plan, id);
		// A point draws its share of the light until its orbit has faded out.
		for (const { plan, stars } of this.drawn.values()) {
			for (const id of [...plan.points, ...stars]) add(plan, id);
		}
		const distance = ({ drawnAt, scene }: StarAnchor): number => {
			const at = drawnAt ?? scene;
			return at ? Math.hypot(at[0] - cx, at[1] - cy, at[2] - cz) : Infinity;
		};
		return [...ids].flatMap((id) => this.star(id) ?? []).sort((a, b) => distance(a) - distance(b));
	}

	private body(id: number): PositionedBody | undefined {
		return this.ctx.getBody(extrasolarObjectId(id));
	}

	private star(id: number): StarAnchor | undefined {
		return this.body(id)?.extrasolar;
	}

	/** A star on no orbit takes its tiers by its distance from the centre. */
	private setWide(ids: readonly number[]): void {
		for (const id of this.wide) {
			const star = this.star(id);
			if (star) star.pairAxis = undefined;
		}
		const plan = this.plan;
		const centre =
			plan && this.star(haloCarrier(plan.root, plan.nodes, plan.pairs, plan.heldHosts));
		this.wide = ids.filter((id) => {
			const [star, from] = [this.star(id), centre?.scene];
			if (!star?.scene || !from) return false;
			star.pairAxis = Math.hypot(...star.scene.map((v, k) => v - from[k])) / AU_SCALE;
			return true;
		});
	}

	private draw(plan: StarSystemPlan): void {
		for (const { node, orbit, first, second } of plan.pairs) {
			const parentId = extrasolarObjectId(node.id);
			const [ofFirst, ofSecond] = pairElements(orbit);
			const onOrbit = [
				[this.body(first), ofFirst],
				[this.body(second), ofSecond]
			] as const;
			for (const [body, elements] of onOrbit) {
				if (!body?.extrasolar) continue;
				putOnOrbit(body, parentId, elements);
				body.extrasolar.pairAxis = orbit.a;
			}
		}
		const members = plan.pairs.flatMap(({ first, second }) => [first, second]);
		this.drawn.set(plan.root, {
			plan,
			pairs: plan.pairs.map((pair) => ({
				pair,
				shown: false,
				fade: new SwitchFade(false),
				handed: 0,
				kept: plan.keptLight.get(pair.node.id) ?? 0
			})),
			stars: members.filter((id) => !isResolved(plan, id))
		});
		// The next pass places them, also on a paused clock.
		this.ctx.bodies.notifyBodiesAdded();
	}

	private undraw({ plan, pairs, stars }: DrawnSystem): void {
		this.drawn.delete(plan.root);
		for (const { pair } of pairs) {
			for (const id of [pair.first, pair.second]) {
				const body = this.body(id);
				if (body) takeOffOrbit(body);
				if (body?.extrasolar) body.extrasolar.pairAxis = undefined;
			}
			const point = this.star(pair.node.id);
			if (point) point.light = undefined;
		}
		for (const id of stars) {
			const star = this.star(id);
			if (star) {
				star.drawnAt = undefined;
				star.light = undefined;
			}
		}
		this.ctx.bodies.notifyBodiesAdded();
	}

	/** Move the stars of a system and hand its light over for this frame. */
	private step(system: DrawnSystem, frame: SystemsFrame): void {
		const { camera, jd, dtMs, viewportPx, fovDeg, outside, lensPixel } = frame;
		const placeOf = (id: number): Readonly<Vec3> | null => {
			const body = this.body(id);
			return body ? this.ctx.place(body, jd) : null;
		};
		const lenses = (id: number): boolean => {
			const rsKm = this.star(id)?.lensRsKm;
			const at = rsKm ? placeOf(id) : null;
			if (!at) return false;
			const distance = Math.hypot(at[0] - camera[0], at[1] - camera[1], at[2] - camera[2]);
			return distance <= lensRange(kmToScene(rsKm!), lensPixel);
		};
		const wanted =
			system.plan.root === this.root ||
			system.pairs.some(({ pair }) => lenses(pair.first) || lenses(pair.second));
		for (const id of system.stars) {
			const star = this.star(id);
			if (star) star.drawnAt = placeOf(id) ?? undefined;
		}
		let done = !wanted;
		for (const state of system.pairs) {
			const { node, orbit, first, second } = state.pair;
			const at = placeOf(node.id);
			const distance = at
				? Math.hypot(at[0] - camera[0], at[1] - camera[1], at[2] - camera[2])
				: Infinity;
			state.shown = systemShown(distance, viewportPx, fovDeg, state.shown, orbit.a);
			state.fade.step(wanted && state.shown && outside > 0, dtMs);
			if (state.fade.share > 0) done = false;
			const a = placeOf(first);
			const b = placeOf(second);
			const apart = a && b ? Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]) : 0;
			const stars = starsShare((apart / distance) * pxPerRad(viewportPx, fovDeg));
			state.handed = stars * state.fade.share;
		}
		for (const [id, light] of pairLight(system.pairs)) {
			const star = this.star(id);
			if (star) star.light = light;
		}
		if (done) this.undraw(system);
	}

	/** The system of a focused star, node, held star or planet, or the place
	 *  of a focused galaxy, cluster or group. */
	private rootOf(body: PositionedBody | undefined): number | null {
		const host = body?.exoplanet?.host;
		const star = host === undefined ? body : this.ctx.getBody(extrasolarObjectId(host));
		const record = star?.extrasolar?.record;
		return record ? (systemRoot(record) ?? placeRoot(record)) : null;
	}

	private ask(root: number): void {
		if (this.asked || this.retries.waiting(root)) return;
		this.asked = true;
		this.ctx.exoplanets.ensureStarSystem(root).then(
			(plan) => {
				this.retries.clear(root);
				if (root !== this.root) return;
				this.plan = plan;
				this.onChange();
			},
			(e) => {
				console.warn(`[systems] the system ${root} did not load:`, e);
				// Files from a newer export: the reload prompt is up, and nothing more loads.
				if (e instanceof ExtrasolarStaleError) return;
				if (root === this.root) this.asked = false;
				this.retries.fail(root);
			}
		);
	}
}
