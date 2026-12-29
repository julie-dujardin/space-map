import {
	Box3,
	BufferAttribute,
	Frustum,
	Group,
	MathUtils,
	Matrix4,
	Mesh,
	MeshStandardMaterial,
	type PerspectiveCamera,
	Quaternion,
	Vector3,
	type WebGLRenderer
} from 'three';
import { EARTH_ID } from '#lib/constants.ts';
import { getAtmosphereParams } from '#lib/fetch/atmospheres.ts';
import { structureUrl, tilesBase } from '#lib/fetch/data-base.ts';
import { textureAllowed } from '#lib/host.ts';
import { kmToScene } from '#lib/math/units.ts';
import {
	type SiteFile,
	type SitePatch,
	type StructureTile,
	distanceTo,
	drawnTiles,
	nearestSite,
	planStructures,
	structureRoots
} from '#lib/scene/lod/structure-tiles.ts';
import {
	type Chart,
	chartColumns,
	chartPoint,
	chartRows,
	patchChart
} from '#lib/scene/lod/tile-window.ts';
import { structureShadowSize, structureTriangles } from '#lib/scene/render-tier.ts';
import { setDefine } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { disposeGltf, modelLoader } from '../body/model';
import { attachEclipseShadowToBody, getEclipseSceneUniforms } from './eclipse-shadow';
import { attachSurfacePhotometry } from './photometry';
import { SiteShadow, freeCasters, shadowCasters } from './site-shadow';
import {
	attachSunTransmittanceToBody,
	skyInDirect,
	type SunTransmittanceUniforms
} from './sun-transmittance';
import { pointUnderCamera } from './tile-chain';
import { type GroundPhoto, attachGroundPhoto, updateGroundPhoto } from './tile-overlay';

/** Distance from the camera under which a site's list of tiles loads. */
const LIST_KM = 200;
const EARTH_RADIUS_KM = 6371;
const MAX_INFLIGHT = 4;
/** Failed fetches in a row after which a site is given up, until the option is
 *  turned off or the camera goes to another site. */
const MAX_FAILURES = 4;
/** Wait before the list of tiles is asked for again. */
const RETRY_MS = 3000;
/** A host that hangs must count as failed. */
const FETCH_TIMEOUT_MS = 30_000;
/** Seconds a tile outlives the last frame that wanted it. */
const IDLE_FREE_S = 5;
const METRE = kmToScene(0.001);
/** Samplers of a fragment shader that every device has. */
const LEAST_SAMPLERS = 16;
/** Meshes that cast no shadow, by the name of their material. The photo has the
 *  shadows of trees (`photo`, with the roofs) and of what is in `frames`. A roof needs
 *  none of its own: the walls under it stop the same light. */
const SHADED_IN_PHOTO = new Set(['photo', 'frames']);

interface LoadedTile {
	group: Group;
	/** What of it casts a shadow. */
	casters: Mesh[];
	/** Those of this tile alone: its walls and models have pictures. */
	materials: MeshStandardMaterial[];
	tints: SunTransmittanceUniforms[];
	/** `performance.now()` of the last frame that wanted it. */
	used: number;
}

interface Lit {
	material: MeshStandardMaterial;
	tint?: SunTransmittanceUniforms;
}

/** The list of a site's tiles, and its origin as fractions of their chart. */
interface Listed {
	file: SiteFile;
	roots: StructureTile[];
	chart: Chart;
	place: { x: number; y: number };
}

/** The site the camera is at, and its fetches. */
interface Site {
	patch: SitePatch;
	abort: AbortController;
	list: Listed | null;
	loading: Set<StructureTile>;
	failed: Set<StructureTile>;
	/** Failed fetches in a row. */
	failures: number;
}

async function fetchFile({ patch, abort }: Site, name: string): Promise<Response> {
	const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(FETCH_TIMEOUT_MS)]);
	const response = await fetch(structureUrl(patch, name), { signal });
	if (!response.ok) throw new Error(`${response.status}`);
	return response;
}

/** Whether this embed may draw the ground that the sites are on, and no host has
 *  put a picture of its own there. */
function groundDrawn({ surfaceTiles, appearance }: BodyObjects): boolean {
	if (!surfaceTiles || tilesBase() === '' || appearance?.surfaceOwned) return false;
	return textureAllowed(surfaceTiles.distribution);
}

/** The buildings and trees of the nearest launch site, standing on the ground of Earth. */
export class SiteStructures {
	readonly #onLoad: () => void;
	#site: Site | null = null;
	#disposed = false;
	/** Whether tiles that this view needs are still on their way. */
	loading = false;
	readonly #group = new Group();
	readonly #tiles = new Map<StructureTile, LoadedTile>();
	/** Roofs and trees, in the ground's photo, and walls of one colour. */
	#photo: (Lit & { ground: GroundPhoto }) | null = null;
	#plain: Lit | null = null;
	/** The origin in body-fixed scene units, and the axes of the tiles there. */
	readonly #origin = new Vector3();
	readonly #axes = new Quaternion();
	readonly #eye = new Vector3();
	readonly #turn = new Quaternion();
	readonly #frame = new Frustum();
	readonly #world = new Matrix4();
	readonly #toFrame = new Matrix4();
	readonly #box = new Box3();
	readonly #shadow = new SiteShadow();
	readonly #sun = new Vector3();
	readonly #sky = new Vector3();

	constructor(onLoad: () => void) {
		this.#onLoad = onLoad;
		this.#group.scale.setScalar(METRE);
	}

	/** Place the site and pick its tiles for this frame, after the bodies, the
	 *  camera, the Sun and the ground's photo tiles moved, and draw the maps of
	 *  its shadows. `heightPx` is in device pixels. */
	update(
		earth: BodyObjects | undefined,
		camera: PerspectiveCamera,
		heightPx: number,
		renderer: WebGLRenderer
	): void {
		if (this.#disposed) return;
		const budget = structureTriangles();
		const drawn = budget && earth?.root.visible && groundDrawn(earth);
		if (!drawn || !earth.mesh || !earth.semiAxesScene) {
			this.#leave(earth);
			return;
		}
		this.#seek(earth, camera);
		const site = this.#site;
		this.loading = !!site && !site.list && site.failures < MAX_FAILURES;
		if (!site?.list || site.failures >= MAX_FAILURES) return;
		const { file, roots, chart, place } = site.list;
		this.#seat(file, earth.semiAxesScene);
		this.#group.position.copy(this.#origin).applyQuaternion(earth.mesh.quaternion);
		this.#group.quaternion.copy(earth.mesh.quaternion).multiply(this.#axes);
		this.#eye
			.copy(camera.position)
			.sub(earth.root.position)
			.sub(this.#group.position)
			.applyQuaternion(this.#turn.copy(this.#group.quaternion).invert())
			.divideScalar(METRE);

		const projScale = heightPx / (2 * Math.tan(MathUtils.degToRad(camera.fov) / 2));
		this.#aim(camera, earth);
		const { cut, want } = planStructures(roots, this.#eye, projScale, budget, (box) =>
			this.#sees(box)
		);
		const now = performance.now();
		for (const tile of want) {
			const loaded = this.#tiles.get(tile);
			if (loaded) loaded.used = now;
			else if (tile.triangles && !site.failed.has(tile)) {
				this.loading = true;
				if (site.loading.size < MAX_INFLIGHT && !site.loading.has(tile)) {
					void this.#load(site, tile, earth);
				}
			}
		}

		const shown = new Map<Group, { casters: Mesh[]; box: number[] }>();
		const top = want.filter((tile) => tile.level === file.top);
		const has = (tile: StructureTile) => !tile.triangles || this.#tiles.has(tile);
		for (const tile of drawnTiles(top, cut, has)) {
			const loaded = this.#tiles.get(tile);
			if (!loaded) continue;
			loaded.used = now;
			shown.set(loaded.group, { casters: loaded.casters, box: tile.box });
		}
		for (const child of [...this.#group.children]) {
			if (!shown.has(child as Group)) this.#group.remove(child);
		}
		for (const group of shown.keys()) if (group.parent !== this.#group) this.#group.add(group);
		for (const [tile, { used }] of this.#tiles) {
			if (now - used > IDLE_FREE_S * 1000) this.#free(tile, earth);
		}
		this.#publish(earth, site.patch);
		if (this.#photo) updateGroundPhoto(this.#photo.ground, earth, chart, place);
		this.#castShadows(earth, camera, renderer, [...shown.values()]);
	}

	#castShadows(
		earth: BodyObjects,
		camera: PerspectiveCamera,
		renderer: WebGLRenderer,
		tiles: { casters: Mesh[]; box: number[] }[]
	): void {
		const size = structureShadowSize();
		if (!size || !earth.structures) {
			this.#shadow.rest();
			return;
		}
		const ground = earth.mesh!.material as MeshStandardMaterial;
		const short = renderer.capabilities.maxTextures <= LEAST_SAMPLERS && !!earth.emissiveTiles;
		setDefine(ground, 'SAMPLERS_SHORT', short);
		const eye = this.#eye;
		const sun = this.#sun.copy(getEclipseSceneUniforms().uSunDir.value).applyQuaternion(this.#turn);
		const air = getAtmosphereParams(EARTH_ID);
		if (air && earth.atmosphere) {
			// Every patch of a body has the same flag.
			const tinted = !!earth.sunTint?.[0]?.uAtmoTEnable.value;
			skyInDirect(air, earth.atmosphere.surfaceRadiusKm, sun.y, tinted, this.#sky);
		} else this.#sky.set(0, 0, 0);
		this.#shadow.update(renderer, {
			size,
			site: this.#world,
			sun,
			eye,
			sky: this.#sky,
			camera,
			nearest: tiles.reduce(
				(least, { box }) => Math.min(least, distanceTo(box, eye)),
				Math.max(eye.y, 0)
			),
			tiles,
			materials: [ground, ...earth.structures.materials]
		});
	}

	/** Turn to the site nearest to the camera, once it is near enough. */
	#seek(earth: BodyObjects, camera: PerspectiveCamera): void {
		const patches = earth.surfaceTiles?.patches;
		if (!patches) return;
		const height = this.#eye.copy(camera.position).sub(earth.root.position).length();
		if (height - earth.radiusScene > kmToScene(LIST_KM)) return;
		const over = pointUnderCamera(earth.mesh!, camera);
		const nearest = nearestSite(patches, over);
		if (!nearest || nearest.rad * EARTH_RADIUS_KM > LIST_KM) return;
		if (nearest.patch === this.#site?.patch) return;
		this.#leave(earth);
		this.#site = {
			patch: nearest.patch,
			abort: new AbortController(),
			list: null,
			loading: new Set(),
			failed: new Set(),
			failures: 0
		};
		void this.#fetchList(this.#site);
	}

	/** Set the frame of the camera, in the site's metres. */
	#aim(camera: PerspectiveCamera, earth: BodyObjects): void {
		const { position, quaternion, scale } = this.#group;
		this.#world.compose(this.#box.min.copy(position).add(earth.root.position), quaternion, scale);
		this.#toFrame
			.multiplyMatrices(camera.matrixWorldInverse, this.#world)
			.premultiply(camera.projectionMatrix);
		this.#frame.setFromProjectionMatrix(this.#toFrame);
	}

	#sees(corners: number[]): boolean {
		const { min, max } = this.#box;
		min.fromArray(corners);
		max.fromArray(corners, 3);
		// Its sides alone: near and far do not bound what stands on the ground.
		return this.#frame.planes.every(({ normal, constant }, side) => {
			if (side > 3) return true;
			const x = normal.x > 0 ? max.x : min.x;
			const y = normal.y > 0 ? max.y : min.y;
			const z = normal.z > 0 ? max.z : min.z;
			return normal.x * x + normal.y * y + normal.z * z + constant >= 0;
		});
	}

	/** Tell the passes that shade and measure the ground what stands on it. */
	#publish(earth: BodyObjects, patch: SitePatch): void {
		if (!this.#tiles.size) {
			this.#group.removeFromParent();
			earth.structures = undefined;
			return;
		}
		if (this.#group.parent !== earth.root) earth.root.add(this.#group);
		const shared = [this.#photo, this.#plain].flatMap((lit) => lit?.material ?? []);
		const own = [...this.#tiles.values()].flatMap((tile) => tile.materials);
		earth.structures = { group: this.#group, materials: [...shared, ...own], patch };
	}

	async #fetchList(site: Site): Promise<void> {
		try {
			const response = await fetchFile(site, 'site.json');
			const file = (await response.json()) as SiteFile;
			const lat = MathUtils.degToRad(file.lat);
			const lon = MathUtils.degToRad(file.lon);
			const chart = patchChart(file);
			const place = chartPoint(
				chart,
				Math.cos(lat) * Math.cos(lon),
				Math.sin(lat),
				-Math.cos(lat) * Math.sin(lon)
			);
			if (site.abort.signal.aborted) return;
			site.failures = 0;
			site.list = { file, roots: structureRoots(file), chart, place };
		} catch (error) {
			if (site.abort.signal.aborted) return;
			console.warn(`The buildings of ${site.patch.id} did not load:`, error);
			if (++site.failures < MAX_FAILURES) {
				setTimeout(() => site.abort.signal.aborted || this.#fetchList(site), RETRY_MS);
			}
		}
		this.#onLoad();
	}

	#seat(file: SiteFile, [a, c, b]: [number, number, number]): void {
		const lat = MathUtils.degToRad(file.lat);
		const lon = MathUtils.degToRad(file.lon);
		const x = Math.cos(lat) * Math.cos(lon);
		const y = Math.sin(lat);
		const z = -Math.cos(lat) * Math.sin(lon);
		this.#origin.set(a * x, c * y, b * z);
		const up = new Vector3(x / a, y / c, z / b).normalize();
		const east = new Vector3(-Math.sin(lon), 0, -Math.cos(lon));
		this.#axes.setFromRotationMatrix(
			new Matrix4().makeBasis(east, up, new Vector3().crossVectors(east, up))
		);
	}

	async #load(site: Site, tile: StructureTile, earth: BodyObjects): Promise<void> {
		site.loading.add(tile);
		try {
			const response = await fetchFile(site, `${tile.key}.glb`);
			const group = (await modelLoader.parseAsync(await response.arrayBuffer(), '')).scene;
			if (site.abort.signal.aborted) {
				disposeGltf(group);
				return;
			}
			site.failures = 0;
			this.#tiles.set(tile, this.#dress(tile, group, earth));
		} catch (error) {
			if (site.abort.signal.aborted) return;
			console.warn(`Structure tile ${tile.key} did not load:`, error);
			site.failed.add(tile);
			if (++site.failures >= MAX_FAILURES) this.#clear(earth);
		} finally {
			site.loading.delete(tile);
			this.#onLoad();
		}
	}

	/** Give the meshes of a tile materials lit as the ground they stand on. */
	#dress(tile: StructureTile, group: Group, earth: BodyObjects): LoadedTile {
		const own = new Map<MeshStandardMaterial, Lit>();
		const sources = new Set<MeshStandardMaterial>();
		group.traverse((node) => {
			if (!(node instanceof Mesh)) return;
			const source = node.material as MeshStandardMaterial;
			sources.add(source);
			node.castShadow = !SHADED_IN_PHOTO.has(source.name);
			if (source.name === 'photo') {
				this.#placePhoto(node, tile);
				if (!this.#photo) {
					const material = new MeshStandardMaterial();
					const ground = attachGroundPhoto(material);
					this.#photo = { ...this.#light(material, earth, true), ground };
				}
				node.material = this.#photo.material;
			} else if (!source.map && source.vertexColors) {
				this.#plain ??= this.#light(new MeshStandardMaterial({ vertexColors: true }), earth);
				node.material = this.#plain.material;
			} else {
				let lit = own.get(source);
				if (!lit) {
					// The files' glass and sheen would each cost a pass of their own.
					const { color, map, vertexColors, side, transparent } = source;
					const alphaTest = source.alphaTest || (transparent ? 0.5 : 0);
					lit = this.#light(
						new MeshStandardMaterial({ color, map, vertexColors, side, alphaTest }),
						earth
					);
					own.set(source, lit);
				}
				node.material = lit.material;
			}
		});
		for (const source of sources) source.dispose();
		const lit = [...own.values()];
		return {
			group,
			casters: shadowCasters(group),
			materials: lit.map(({ material }) => material),
			tints: lit.flatMap(({ tint }) => tint ?? []),
			used: performance.now()
		};
	}

	/** Count the photo's places from the origin of the site, for one shared
	 *  material. The file has them in tiles, from -1 to 2 packed in 0 to 1. */
	#placePhoto(mesh: Mesh, tile: StructureTile): void {
		const { chart, place } = this.#site!.list!;
		const uv = mesh.geometry.getAttribute('uv');
		const photo = new Float32Array(uv.count * 2);
		const columns = chartColumns(chart, tile.level);
		const rows = chartRows(chart, tile.level);
		for (let i = 0; i < uv.count; i++) {
			photo[i * 2] = (tile.x + uv.getX(i) * 3 - 1) / columns - place.x;
			photo[i * 2 + 1] = (tile.y + uv.getY(i) * 3 - 1) / rows - place.y;
		}
		mesh.geometry.setAttribute('photo', new BufferAttribute(photo, 2));
		mesh.geometry.deleteAttribute('uv');
	}

	#light(material: MeshStandardMaterial, earth: BodyObjects, photo = false): Lit {
		earth.eclipseShadow = attachEclipseShadowToBody(material, earth.eclipseShadow ?? undefined);
		if (earth.photometry) {
			// The scale corrects the ground's map, so it is for the photo alone.
			const own = photo ? {} : { uAlbedoScale: { value: 1 } };
			attachSurfacePhotometry(material, EARTH_ID, { ...earth.photometry, ...own });
		}
		const air = getAtmosphereParams(EARTH_ID);
		if (!air || !earth.atmosphere) return { material };
		const { surfaceRadiusScene, surfaceRadiusKm } = earth.atmosphere;
		const tint = attachSunTransmittanceToBody(
			material,
			air,
			surfaceRadiusScene,
			surfaceRadiusKm,
			earth.eclipseShadow,
			earth.atmosphere,
			1,
			true
		);
		(earth.sunTint ??= []).push(tint);
		return { material, tint };
	}

	#dropTints(earth: BodyObjects | undefined, tints: SunTransmittanceUniforms[]): void {
		if (earth && tints.length) {
			earth.sunTint = earth.sunTint?.filter((tint) => !tints.includes(tint));
		}
	}

	#free(tile: StructureTile, earth: BodyObjects | undefined): void {
		const { group, casters, materials, tints } = this.#tiles.get(tile)!;
		freeCasters(casters);
		this.#tiles.delete(tile);
		group.removeFromParent();
		group.traverse((node) => {
			if (node instanceof Mesh) node.geometry.dispose();
		});
		for (const material of materials) {
			material.map?.dispose();
			material.dispose();
		}
		this.#dropTints(earth, tints);
	}

	/** Go from the site: stop its fetches and free its tiles. */
	#leave(earth: BodyObjects | undefined): void {
		this.#site?.abort.abort();
		this.#site = null;
		this.loading = false;
		this.#clear(earth);
	}

	#clear(earth: BodyObjects | undefined): void {
		for (const tile of [...this.#tiles.keys()]) this.#free(tile, earth);
		const shared = [this.#photo, this.#plain].flatMap((lit) => lit ?? []);
		this.#dropTints(
			earth,
			shared.flatMap(({ tint }) => tint ?? [])
		);
		for (const { material } of shared) material.dispose();
		this.#photo = this.#plain = null;
		this.#shadow.rest();
		this.#group.removeFromParent();
		if (earth) earth.structures = undefined;
	}

	/** The maps are empty in the new context; the next frame draws them. */
	handleContextRestored(): void {
		this.#shadow.rest();
	}

	dispose(earth: BodyObjects | undefined): void {
		this.#disposed = true;
		this.#leave(earth);
	}
}
