import { type CanvasTexture, type Points, type PointsMaterial, type Scene } from 'three';
import { resolveBodyColor } from '#lib/body-color.ts';
import { BODY_COLORS } from '#lib/constants.ts';
import { ObjectType, isExtrasolar, type PositionedBody } from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { BodyObjects } from '../../types';
import { asteroidPointSize, makePointCloud, setMoonPositions } from '../pointcloud';
import { makeTrail } from '../trail/builder';
import { isMeshUpgradable } from './lifecycle';
import { partitionForWorkers } from '#lib/math/orbit/partition.ts';
import { drawnSpacecraft } from '#lib/scene/layers.ts';

function excludePromoted(
	bodies: Iterable<PositionedBody>,
	promotedIds?: Set<string>
): PositionedBody[] {
	if (!promotedIds || promotedIds.size === 0) return [...bodies];
	const out: PositionedBody[] = [];
	for (const b of bodies) {
		if (!promotedIds.has(b.data.id)) out.push(b);
	}
	return out;
}

/** Per-body trail width in pixels: 4px for planets to read against the busy
 *  minor-body field, 3px for named moons (a {@link BODY_COLORS} entry) to
 *  stand out from unnamed satellites, 1px otherwise. */
function trailWidthFor(body: PositionedBody): number {
	if (body.data.objectType === ObjectType.PLANET) return 4;
	if (
		(body.data.objectType === ObjectType.MOON ||
			body.data.objectType === ObjectType.DWARF_PLANET) &&
		BODY_COLORS[body.data.id]
	)
		return 3;
	return 1;
}

export function buildTrails(
	bodyObjects: Map<string, BodyObjects>,
	scene: Scene,
	basisPos: [number, number, number] = [0, 0, 0],
	jd?: number
): void {
	for (const [, bo] of bodyObjects) {
		if (bo.trail !== null) continue;
		const { body } = bo;
		// A star has a line only on a drawn orbit. A mesh-upgradable body waits for
		// its mesh: an eager build costs ~512 Kepler solves per body. The gate is
		// `focusUpgraded`, because a body with no measured size never gets a mesh.
		// A barycentre, a Lagrange point and a probe have a line with no mesh, but
		// a minor-promoted probe waits for the focus.
		if (body.data.objectType === ObjectType.STAR) continue;
		if (isExtrasolar(body) && !body.orbitElements) continue;
		const isProbe = body.data.orbitalSource === OrbitalSource.SPICE_PROBE;
		if (isProbe) {
			if (bo.isMinor && !bo.mesh) continue;
		} else if (!bo.mesh && !bo.focusUpgraded && isMeshUpgradable(body)) {
			continue;
		}
		// Probes with null elements at processProbes time (GMs not yet landed)
		// carry a rederive callback — retry it here so the trail self-heals once
		// GMs populate. Needed because refreshTrail only runs once `bo.trail` exists.
		if (!body.orbitElements && body.rederiveElements && jd !== undefined) {
			const fresh = body.rederiveElements(jd);
			if (fresh) body.orbitElements = fresh;
		}
		// Skip bodies with no trail source. Buffer-backed probes have no
		// `orbitElements` — the buffer takes over the trail entirely.
		if (!body.orbitElements && !body.trailBuffer) continue;
		const color = resolveBodyColor(body.data);
		const line = makeTrail(body, color, basisPos, jd, trailWidthFor(body));
		scene.add(line);
		bo.trail = line;
	}
}

export function buildPointClouds(
	ctx: ContextManager,
	scene: Scene,
	circleTexture: CanvasTexture,
	basisPos: [number, number, number] = [0, 0, 0],
	promotedIds: Set<string> | undefined,
	workerCount: number
): {
	asteroidPoints: Map<string, Points>;
	spacecraftPoints: Map<string, Points>;
	moonPoints: Map<string, Points>;
} {
	const asteroidPoints = new Map<string, Points>();
	const spacecraftPoints = new Map<string, Points>();
	const moonPoints = new Map<string, Points>();

	// Each zone hash-partitioned via partitionForWorkers: big zones split into
	// K=workerCount subgroups (`${zone}#${i}`) riding separate workers, small
	// zones stay a single bucket.
	const asteroidSize = asteroidPointSize();
	for (const [zone, byId] of ctx.bodies.asteroidBodiesByZone) {
		const filtered = excludePromoted(byId.values(), promotedIds);
		if (filtered.length === 0) continue;
		const color = resolveBodyColor(filtered[0].data);
		const { buckets } = partitionForWorkers(zone, filtered, workerCount);
		for (let i = 0; i < buckets.length; i++) {
			const bucket = buckets[i];
			if (bucket.length === 0) continue;
			const pts = makePointCloud(bucket, circleTexture, color, basisPos, asteroidSize);
			pts.userData.groupId = `asteroid:${zone}#${i}`;
			pts.userData.parentVec = [0, 0, 0];
			asteroidPoints.set(`${zone}#${i}`, pts);
			scene.add(pts);
		}
	}

	// Same hash-partition as asteroids. Per-vertex colors so DEBRIS + SPACECRAFT
	// mixed under one parentId don't all paint as bodies[0]'s type.
	for (const [groupParentId, byId] of ctx.bodies.spacecraftByParent.entries()) {
		const filtered = drawnSpacecraft(
			ctx.layers,
			groupParentId,
			excludePromoted(byId.values(), promotedIds)
		);
		if (filtered.length === 0) continue;
		const { buckets } = partitionForWorkers(groupParentId, filtered, workerCount);
		for (let i = 0; i < buckets.length; i++) {
			const bucket = buckets[i];
			if (bucket.length === 0) continue;
			const points = makePointCloud(bucket, circleTexture, '#ffffff', basisPos, undefined, (b) =>
				resolveBodyColor(b.data)
			);
			points.userData.groupId = `spacecraft:${groupParentId}#${i}`;
			points.userData.parentBodyId = groupParentId;
			points.userData.parentVec = [0, 0, 0];
			spacecraftPoints.set(`${groupParentId}#${i}`, points);
			scene.add(points);
		}
	}

	// Moon point clouds (one per parent body, initially hidden)
	const moonsByParent = new Map<string, PositionedBody[]>();
	for (const body of ctx.bodies.majorBodies) {
		if (body.data.objectType === ObjectType.MOON) {
			const list = moonsByParent.get(body.data.parentId) ?? [];
			list.push(body);
			moonsByParent.set(body.data.parentId, list);
		}
	}
	for (const [parentId, moons] of moonsByParent) {
		const pts = makePointCloud(moons, circleTexture, resolveBodyColor(moons[0].data), basisPos);
		setMoonPositions(pts, moons, basisPos);
		const mat = pts.material as PointsMaterial;
		// Opaque pass + alpha-tested cutout: lets the depth test occlude the dot
		// behind its own mesh once close enough to fill the sprite footprint —
		// the transparent pass would punch through at center.
		mat.transparent = false;
		mat.alphaTest = 0.5;
		mat.depthTest = true;
		mat.depthWrite = true;
		pts.visible = false;
		moonPoints.set(parentId, pts);
		scene.add(pts);
	}

	return { asteroidPoints, spacecraftPoints, moonPoints };
}
