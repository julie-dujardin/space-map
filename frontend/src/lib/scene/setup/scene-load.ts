import { ObjectType, type PositionedBody } from '#lib/types/objects.ts';
import { ChunkLoader } from '#lib/fetch/position/chunk.ts';
import { fetchLabels } from '#lib/fetch/position/labels.ts';
import type { ElementColumns } from '#lib/fetch/position/elements/parse.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { loadAtmospheres } from '#lib/fetch/atmospheres.ts';
import { loadSystemsGlobal } from '#lib/fetch/systems-global.ts';
import {
	chebyshevZoneParams,
	chunkIndexForJd,
	fetchMetadata,
	flatZoom,
	isChunkIndexed,
	isDateSegmented,
	isParted,
	isProbeZone,
	isZoomedZone,
	partsForDate,
	probeZoneParams,
	snapshotDate,
	zoneLayers,
	type Metadata
} from '#lib/fetch/metadata.ts';
import { ChebyshevStore } from '#lib/fetch/position/chebyshev/store.ts';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';
import { ZoneRefresher } from '#lib/scene/zone-refresher.ts';
import { prefetchSkyboxTiers } from '#lib/scene/objects/sky/skybox.ts';
import { readLandingBodySpin } from '#lib/scene/objects/body/system.ts';
import { markEagerMinorsDone } from '#lib/scene/setup/load-gates.ts';
import { isLowEndDevice } from '#lib/device.ts';
import { createPlaceholderBody, routePlaceholders } from '#lib/scene/setup/placeholder.ts';
import { passengerFor, type PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { LayerSet } from '#lib/scene/layers.ts';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import { loadProgress } from '#lib/scene/state/load-progress.svelte.ts';
import { dateToJD } from '#lib/time/jd.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';

interface MinorChunkArg {
	zone: string;
	zoom: number | null;
	part: number;
	time: string | null;
	parentIdType: string;
}

/**
 * Parts are hash-bucketed shards, so the first N parts of a zoom bucket are a
 * representative sample. Parts past this cap in a zoom-1 bucket defer until
 * the eager wave finishes, so density lands before the long tail competes for
 * bandwidth. Only the main belt's unnamed asteroids (133 parts) exceed it.
 */
const EAGER_ZOOM1_PARTS = 13;

/**
 * Phase-2 chunk-fetch plan: eager wave (named + a representative sample of
 * unnamed) plus a deferred wave (the unnamed long tail). No prefetch warming
 * — firing every part up front would starve the phase-1 critical path on
 * bandwidth-bound links. Skips `major`/`moons` (phase 1), probe zones, chebyshev,
 * and every zone whose layer the host switched off before the map opened.
 */
function planMinorChunks(
	metadata: Metadata,
	date: Date,
	layers: LayerSet
): { eager: MinorChunkArg[]; deferred: MinorChunkArg[] } {
	const cap = sceneSettings().maxPartsPerZone;
	const eager: MinorChunkArg[] = [];
	const deferred: MinorChunkArg[] = [];
	for (const [zone, zoneData] of Object.entries(metadata.position.zones)) {
		if (zone === 'major' || zone === 'moons') continue;
		if (zone === 'spacecraft') continue;
		if (isProbeZone(zoneData)) continue;
		if (layers.skipsZone(zone)) continue;
		const parentIdType = zoneData.parent_id_type ?? 'naif';
		for (const { zoom, data: zoomData } of zoneLayers(zoneData)) {
			if (zoomData.shape === 'chunked') continue;
			// Date-segmented zones (earth): pick snapshot nearest the sim time so SGP4's window covers it.
			const time = isDateSegmented(zoomData) ? snapshotDate(zoomData, date) : null;
			const limit =
				isDateSegmented(zoomData) && time !== null
					? partsForDate(zoomData, time, cap)
					: cap > 0
						? Math.min(zoomData.parts, cap)
						: zoomData.parts;
			for (let part = 0; part < limit; part++) {
				const arg = { zone, zoom, part, time, parentIdType };
				if (zoom !== null && zoom >= 1 && part >= EAGER_ZOOM1_PARTS) deferred.push(arg);
				else eager.push(arg);
			}
		}
	}
	return { eager, deferred };
}

/** Build the probe ephemeris store from metadata, or null when no probe zones ship. */
async function buildProbeStore(
	metadata: Metadata,
	jd: number,
	layers: LayerSet
): Promise<ProbeStore | null> {
	const params = probeZoneParams(metadata);
	for (const zone of params.keys()) if (layers.skipsZone(zone)) params.delete(zone);
	if (params.size === 0) return null;
	console.log(
		`ProbeStore: ${params.size} zone(s) from metadata:\n` +
			Array.from(params)
				.map(
					([zone, p]) =>
						`  ${zone}: chunks=${p.chunks} chunk_days=${p.chunk_days} ` +
						`fit_center=naif-${p.fit_center_naif_id} float64=${p.float64_coeffs}`
				)
				.join('\n')
	);
	const missingCenter = Array.from(params).filter(([, p]) => p.fit_center_naif_id === undefined);
	if (missingCenter.length > 0) {
		console.warn(
			`ProbeStore: ${missingCenter.length} zone(s) missing fit_center_naif_id in metadata ` +
				`— re-export to refresh: ${missingCenter.map(([z]) => z).join(', ')}`
		);
	}
	const store = new ProbeStore(params);
	await store.load(jd);
	return store;
}

/**
 * Phase 1 majors: chebyshev first (Sun/planets/perturbers/whitelisted moons),
 * so a planet row finds the elements of its barycenter; then `major/1`,
 * `major/2`, `moons`.
 */
async function loadMajorBodies(
	ctx: ContextManager,
	loader: ChunkLoader,
	metadata: Metadata,
	date: Date,
	jd: number,
	passenger?: PassengerGraft
): Promise<PositionedBody[]> {
	const major: PositionedBody[] = [];
	let cachedLabels: Awaited<ReturnType<typeof fetchLabels>> | null = null;
	if (ctx.chebStore) {
		cachedLabels = await fetchLabels();
		major.push(...loader.processChebyshev(date, cachedLabels));
	}
	if (ctx.probeStore) {
		cachedLabels ??= await fetchLabels();
		// Registered before the pass: `probesAt` is what emits a riding craft,
		// which otherwise has no record of its own to come out of any chunk.
		if (passenger) ctx.probeStore.registerCarried(passenger);
		major.push(...loader.processProbes(ctx.probeStore, date, cachedLabels));
	}
	const majorZone = metadata.position.zones.major;
	if (majorZone && isZoomedZone(majorZone)) {
		for (const zoom of [1, 2] as const) {
			const zoomData = majorZone.zooms[String(zoom)];
			if (zoomData && isParted(zoomData)) {
				for (let p = 0; p < zoomData.parts; p++) {
					major.push(...(await loader.process('major', zoom, p)));
				}
			}
		}
	}
	const moonsZone = ctx.layers.skipsZone('moons') ? undefined : metadata.position.zones.moons;
	const moonsZoom = moonsZone ? flatZoom(moonsZone) : undefined;
	const moonsTime =
		moonsZoom && isChunkIndexed(moonsZoom) ? String(chunkIndexForJd(moonsZoom, jd)) : null;
	if (moonsZoom) {
		major.push(...(await loader.process('moons', null, 0, moonsTime)));
	}
	return dedupeById(major);
}

/** Keep the first record per id, in load order — so a body carrying both a
 *  SPICE fit and an SBDB fallback (the TNO dwarves) keeps the SPICE one.
 *  A repeat would otherwise reach `buildMajorBodies`, whose second pass
 *  overwrites the `bodyObjects` entry and strands the first body's sphere in
 *  the scene, unpositioned at the origin — which the focus-relative reposition
 *  then parks in front of whatever the camera is looking at. */
function dedupeById(bodies: PositionedBody[]): PositionedBody[] {
	const byId = new Map<string, PositionedBody>();
	const dropped: string[] = [];
	for (const body of bodies) {
		const id = body.data.id;
		if (byId.has(id)) dropped.push(id);
		else byId.set(id, body);
	}
	if (dropped.length > 0) {
		console.warn(`majors: ${dropped.length} duplicate id(s) in phase 1, kept first:`, dropped);
	}
	return [...byId.values()];
}

/**
 * Boot the scene's data layer, two-phase so first paint lands before tens of
 * thousands of asteroids do. Phase 1 (awaited): ephemeris stores + major/moon
 * chunks — once in `bodies.majorBodies`, the renderer can build the scene, and
 * `loading` flips false. Phase 2 (background): minor-body chunks, flushed into
 * `ctx.bodies` every 500ms so point clouds grow while the page stays interactive.
 *
 * Caller resets `loading` on a thrown error — this only clears it on success.
 */
export async function loadScene(ctx: ContextManager, date: Date, targetId?: string): Promise<void> {
	performance.mark('sm-load-start');
	loadProgress.reset();
	// The major-body pass fits each orbit with the GM of its centre.
	// Not waited for past this try: the renderer asks again while it shows,
	// and joins the nutation terms of the spins that came without them.
	const systemsGlobalPromise = loadSystemsGlobal().catch((e) =>
		console.warn('scene-load: systems-global (GMs/nutation) failed to load:', e)
	);
	// Awaited before majors land — scattering shells build synchronously with
	// each body mesh, so params must already be in the registry.
	const atmospheresPromise = loadAtmospheres().catch((e) =>
		console.warn('scene-load: atmospheres failed to load — rendering without shells:', e)
	);
	const jd = dateToJD(date);
	// Opened on another star, the map leaves what draws only in the solar system
	// till the camera comes back to it.
	const extrasolar = targetId !== undefined && isExtrasolarObjectId(targetId);
	if (!extrasolar) ctx.showSolarSystem();
	const metadataPromise = fetchMetadata();
	// Needed by the major-body pass; started here so it rides with the
	// metadata fetch instead of joining the queue once the chunks are in flight.
	fetchLabels().catch(() => {});

	// ZoneRefresher owns chunk-indexed moons prefetch; the flat-zone case (no
	// chunk index) is handled here as a one-shot HTTP warm.
	metadataPromise.then((metadata) => {
		const moons = metadata.position.zones.moons;
		if (!moons || ctx.layers.skipsZone('moons')) return;
		const moonsZoom = flatZoom(moons);
		if (moonsZoom && isParted(moonsZoom)) {
			ChunkLoader.prefetch('moons', null, 0, null);
		}
	});

	// Start fetching+decoding the skybox low tier as soon as the tier list is
	// known, rather than waiting for renderer init.
	Promise.all([metadataPromise, ctx.solarSystemShown]).then(([metadata]) => {
		if (metadata.skybox && !ctx.layers.skipped.has('stars')) prefetchSkyboxTiers(metadata.skybox);
	});

	const minorChunkArgsPromise = metadataPromise.then((metadata) =>
		planMinorChunks(metadata, date, ctx.layers)
	);

	// Chebyshev must be ready before major/moons: it supplies the only
	// positions for the bodies it covers, no fallback.
	const chebPromise = metadataPromise.then(async (metadata) => {
		const params = chebyshevZoneParams(metadata);
		for (const zone of params.keys()) if (ctx.layers.skipsZone(zone)) params.delete(zone);
		if (params.size === 0) return null;
		const store = new ChebyshevStore(params);
		// Without its record a body outside its kernels at boot is never built.
		// The strays are read from the manifest, so they load beside the date's chunks.
		await Promise.all([
			store.load(jd),
			store
				.loadStrays(jd)
				.catch((e) => console.warn('scene-load: bodies outside their kernels did not load:', e))
		]);
		return store;
	});
	const probePromise = metadataPromise.then((metadata) =>
		buildProbeStore(metadata, jd, ctx.layers)
	);
	// A craft still bolted to another has no record of its own to find. Started
	// here rather than at the probe pass so its bundle rides along with the
	// metadata and ephemeris fetches instead of adding a round trip to boot.
	const passengerPromise = passengerFor(targetId);
	// An extrasolar target is placed from its record, which rides along too, with
	// its planetary system: the map opens on it, not on the default view.
	const extrasolarTarget = extrasolar
		? ctx
				.ensureExtrasolar(targetId)
				.catch((e) => console.warn(`scene-load: ${targetId} did not load:`, e))
		: null;

	const metadata = await metadataPromise;
	loadProgress.reach('metadata');
	ctx.chebStore = await chebPromise;
	ctx.probeStore = await probePromise;
	loadProgress.reach('ephemeris');
	const loader = new ChunkLoader(ctx.chebStore);
	if (ctx.probeStore) {
		// A record fit to a stamped body (Moon, Ryugu, …) only surfaces while
		// that body is in the scene to anchor it. Until then the probe falls
		// through to its heliocentric fit.
		ctx.probeStore.fitCenterUsable = (id) =>
			(ctx.chebStore?.has(id) ?? false) || ctx.getBody(id) !== undefined;
	}

	await systemsGlobalPromise;
	const major = await loadMajorBodies(ctx, loader, metadata, date, jd, await passengerPromise);
	loadProgress.reach('majors');
	await atmospheresPromise;
	ctx.bodies.addBodies(major);
	ctx.credits.recordOrbitSources(major);
	// A lander is placed from the spin of the body it stands on. Read before
	// the scene shows, the map opens on the lander. A failure is the
	// navigation's to tell: it reads the spin again.
	const landingBodySpin = targetId
		? readLandingBodySpin(targetId, jd, ctx).catch(() => {})
		: undefined;

	// Awaited once so each MinorBucket can materialize names/flags on demand
	// without re-awaiting per chunk.
	const labels = await fetchLabels();
	loadProgress.reach('labels');

	// Set when a flush has new bodies to announce: the promotion registry
	// probes its own pending set on each notification, so no id list is kept.
	let addedSinceFlush = false;
	const noteAdded = () => {
		addedSinceFlush = true;
	};

	const flush = () => {
		const added = addedSinceFlush;
		addedSinceFlush = false;
		ctx.bodies.flushMinor(added);
	};

	// If the target wasn't in majors/moons, route it into the same per-zone
	// store its real chunk will land in, so phase 2 reconciles it in place.
	if (extrasolar) {
		await extrasolarTarget;
		// Not loaded, the map opens on the default view, in the solar system.
		if (!ctx.getBody(targetId)) ctx.showSolarSystem();
	} else if (targetId && !ctx.getBody(targetId)) {
		// Ancestors the scene does not hold get the same routing pass.
		const placeholders = await createPlaceholderBody(targetId, ctx);
		const added = routePlaceholders(ctx, placeholders, labels);
		if (added > 0) noteAdded();
		if (placeholders.length > 0) flush();
	}

	// Probes ride bodiesById (for getBody/URL-focus/routing) but stay out of
	// `majorBodies` so `buildScene` skips a sphere+trail per probe, and out of
	// `bodyObjects` (hot per-frame loops) until `ensureBodyObjects` builds
	// them on focus.
	ctx.bodies.majorBodies = major.filter(
		(b) =>
			b.data.objectType !== ObjectType.BARYCENTER &&
			b.data.objectType !== ObjectType.LAGRANGE_POINT &&
			b.data.orbitalSource !== OrbitalSource.SPICE_PROBE
	);
	// The refresher owns the time-segmented zones (the Earth satellites) from
	// here on, at boot and at every later date. It exists before the scene
	// shows, so a navigation can wait on it from the first frame.
	try {
		ctx.refresher = new ZoneRefresher(ctx, metadata, loader, date);
		if (targetId && !extrasolarTarget) ctx.refresher.want(targetId);
	} catch (e) {
		console.error('scene-load: ZoneRefresher init failed; time-segmented zones stay empty:', e);
	}
	await landingBodySpin;
	loadProgress.reach('done');
	ctx.loading = false;
	performance.mark('sm-majors-done');

	// Phase 2: minors, loaded in background, flushed to reactive state periodically.
	await ctx.solarSystemShown;
	const { eager: minorChunkArgs, deferred: deferredChunkArgs } = await minorChunkArgsPromise;

	const moonArgs = minorChunkArgs.filter((a) => a.zone === 'small_body_moons');
	const otherArgs = minorChunkArgs.filter((a) => a.zone !== 'small_body_moons');

	ctx.bodies.minorStreaming = true;
	const intervalId = setInterval(flush, 500);

	// Columnar ingest for the asteroid bulk: parsed columns go straight into a
	// MinorBucket, no per-row PositionedBody or throwaway Kepler solve. Bodies
	// that get promoted materialize on demand from these columns.
	const handleColumnChunk = async (zone: string, cols: ElementColumns, parentIdType: string) => {
		ctx.credits.recordOrbitSource(cols.source);
		if (cols.rowCount === 0) return;
		const added = await ctx.bodies.asteroidBucket(zone, labels).addChunk(cols, parentIdType);
		if (added > 0) noteAdded();
		ctx.bodies.dirtyAsteroidZones.add(zone);
	};

	// `small_body_moons` keep the AoS path: a tiny set, routed as loose bucket
	// entries so `getBody`/promotion still find them.
	const handleMoonChunk = (zone: string, chunk: PositionedBody[]) => {
		ctx.credits.recordOrbitSources(chunk);
		const bucket = ctx.bodies.asteroidBucket(zone, labels);
		for (const b of chunk) {
			bucket.addPlaceholder(b);
			noteAdded();
		}
		ctx.bodies.dirtyAsteroidZones.add(zone);
	};

	// Asteroid zones go columnar. The other elements zones are time-segmented
	// (Earth sats): the refresher loads them.
	const asteroidOtherArgs = otherArgs.filter((a) => a.zone.startsWith('small_bodies/'));

	// Per-chunk catch so one flaky part doesn't reject the wave.
	const onChunkFail = (zone: string, part: number) => (e: unknown) => {
		console.warn(`scene-load: ${zone} part ${part} failed (skipped):`, e);
	};

	try {
		await Promise.all([
			...asteroidOtherArgs.map(({ zone, zoom, part, time, parentIdType }) =>
				loader
					.fetchMinorColumns(zone, zoom, part, time)
					.then((cols) => handleColumnChunk(zone, cols, parentIdType))
					.catch(onChunkFail(zone, part))
			),
			// A few small files that put the cloud around the default landing
			// body. For the date the clock is at now: a navigation can have moved it.
			// The map is open: a zone that does not load now is asked for again
			// later, and costs it its cloud till then, not the page.
			ctx.refresher?.ready().then(noteAdded, (e) => {
				console.warn('scene-load: the data of the opening date is not all in:', e);
			})
		]);
		await Promise.all(
			moonArgs.map(({ zone, zoom, part, time, parentIdType }) =>
				loader
					.process(zone, zoom, part, time, parentIdType)
					.then((chunk) => handleMoonChunk(zone, chunk))
					.catch(onChunkFail(zone, part))
			)
		);
	} finally {
		clearInterval(intervalId);
		ctx.bodies.minorStreaming = false;
		flush();
		performance.mark('sm-minors-done');
		// Release the eager-minors gate (full-res skybox waits on it) even on
		// a thrown wave — a partial point cloud shouldn't block the upgrade.
		markEagerMinorsDone();
	}

	// Deferred wave: the unnamed main-belt long tail (~120 parts, 100 MB+ of
	// typed arrays), started after the eager wave so it never delays the
	// representative point cloud. Skipped on memory-constrained clients — it's
	// the single largest OOM contributor and purely additive density.
	if (deferredChunkArgs.length > 0 && isLowEndDevice()) {
		console.info(
			`Low-end device: skipping ${deferredChunkArgs.length} deferred minor-belt parts to conserve memory`
		);
	} else if (deferredChunkArgs.length > 0) {
		ctx.bodies.minorStreaming = true;
		const deferredInterval = setInterval(flush, 1000);
		try {
			await Promise.all(
				deferredChunkArgs.map(({ zone, zoom, part, time, parentIdType }) =>
					loader
						.fetchMinorColumns(zone, zoom, part, time, 'low')
						.then((cols) => handleColumnChunk(zone, cols, parentIdType))
						.catch(onChunkFail(zone, part))
				)
			);
		} finally {
			clearInterval(deferredInterval);
			ctx.bodies.minorStreaming = false;
			flush();
			performance.mark('sm-deferred-done');
		}
	}
}
