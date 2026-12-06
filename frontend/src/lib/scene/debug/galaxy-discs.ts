/**
 * Debug: a galaxy near enough to have a size on screen draws as a flat disc.
 *
 * A disc takes its galaxy's Redshift row: the major axis (`edgeAngle`), the
 * axis ratio and the position angle, tilted by the inclination (HECATE's,
 * else the one of a thin disc with that axis ratio). The data does not say
 * which side of the minor axis is near, so a hash of the ID picks it. The
 * centre is the gx row's place. The tree is comoving, so the edge's angle
 * from the barycentre gives the size there.
 *
 * Candidates are the brightest galaxy rows of the drawn gx nodes, seen from
 * the camera, within the distance where the largest disc can show. Their
 * shapes load from the Redshift table. A disc has its point's colour and its
 * point's core light at its centre, both redshifted from the camera as the
 * point's are (`galaxyLight`). It fades in as it grows past the point's dot, so
 * the point does not flash into a disc.
 */

import {
	AddEquation,
	CustomBlending,
	DoubleSide,
	Group,
	Matrix4,
	Mesh,
	OneFactor,
	OneMinusDstColorFactor,
	PlaneGeometry,
	ShaderMaterial,
	Vector3,
	type PerspectiveCamera,
	type Scene
} from 'three';
import { GALAXY_TREE, fetchExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
import { galaxyShape, type Shape } from '#lib/fetch/extrasolar/galaxies.ts';
import { REDSHIFT_SLUG, extrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { hashString } from '#lib/math/orbit/partition.ts';
import { clampToFarGlsl } from '#lib/scene/setup/depth-mode.ts';
import { planckianRgb } from '#lib/scene/starfield/colour.ts';
import { NO_REST_COLOUR, TYPICAL_REST_GR, galaxyLight } from '#lib/scene/starfield/galaxy-light.ts';
import { starCoreLight } from '#lib/scene/starfield/material.ts';
import { STAR_RENDER_ORDER, type StarfieldSystem } from '#lib/scene/starfield/starfield.ts';
import {
	boxDistance,
	sceneToTree,
	treeMatrixElements,
	type Vec3
} from '#lib/scene/starfield/tree.ts';

const MPC_PC = 1e6;
const DEG = Math.PI / 180;
const ARCMIN = DEG / 60;
/** Rescans of the drawn nodes for candidates. */
const SCAN_MS = 250;
const CANDIDATES = 48;
const MAX_DISCS = 32;
const LOADS_IN_FLIGHT = 8;
/** Shapes kept, loaded or known to be none. The one a scan wanted least recently goes first. */
const KEPT_SHAPES = 2048;
/** Screen radius (CSS px) where a disc starts to show: half the point's largest dot. */
const FROM_PX = 7;
/** Screen radius where it draws whole. */
const FULL_PX = 21;
/** Radius of the largest galaxy discs (Mpc). No row farther than it can show at `FROM_PX` loads a shape. */
const LARGEST_RADIUS_MPC = 0.1;
/** The D25 edge of an exponential disc is about 3 scale lengths out. */
const SCALE_LENGTHS = 3;
/** Half the light of an exponential disc lies within this many scale lengths: (1 + x) e^−x = 1/2. */
const HALF_LIGHT_SCALE_LENGTHS = 1.678;

/**
 * The angle (rad) from a disc's centre to its drawn edge. An isophotal
 * diameter ends there, and so does an LVG size below the Holmberg isophote,
 * for which no published relation gives a scale length. A half-light
 * diameter sets the scale length of the drawn exponential disc, so that its
 * half-light radius is the catalogue's.
 */
export function edgeAngle(shape: Pick<Shape, 'diameter' | 'definition'>): number {
	const half = (shape.diameter * ARCMIN) / 2;
	return shape.definition === 'half-light'
		? (half * SCALE_LENGTHS) / HALF_LIGHT_SCALE_LENGTHS
		: half;
}

/** Where a disc is and how it lies, in the tree's ICRS frame. */
export interface DiscAxes {
	/** The major axis. */
	major: Vector3;
	/** The other axis in the disc's plane. Its sky part is the minor axis. */
	minor: Vector3;
	normal: Vector3;
}

/** +1 when the `minor` axis of a galaxy's disc points away from the Sun, -1 when toward. */
export function farSide(id: number): 1 | -1 {
	// The string hash of a short ID leaves its top bits 0: MurmurHash3's finaliser spreads it.
	let h = hashString(String(id));
	h = Math.imul(h ^ (h >>> 16), 0x85ebca6b);
	h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
	return (h ^ (h >>> 16)) & 1 ? 1 : -1;
}

/**
 * The axes of a disc seen along `dir` (ICRS, from the barycentre). The major
 * axis lies at the position angle, east of north. The disc tilts about it by
 * the inclination, or by acos(b/a); no b/a gives a face-on disc.
 */
export function discAxes(
	dir: Vec3,
	shape: Pick<Shape, 'axisRatio' | 'positionAngle' | 'inclination'>,
	id: number
): DiscAxes {
	const sight = new Vector3(...dir).normalize();
	const north = new Vector3(0, 0, 1).addScaledVector(sight, -sight.z);
	if (north.lengthSq() < 1e-20) north.set(sight.z > 0 ? -1 : 1, 0, 0);
	north.normalize();
	const east = new Vector3().crossVectors(north, sight);
	const pa = (shape.positionAngle ?? 0) * DEG;
	const i =
		shape.inclination === null
			? Math.acos(Math.min(Math.max(shape.axisRatio ?? 1, 0), 1))
			: shape.inclination * DEG;
	const major = north.clone().multiplyScalar(Math.cos(pa)).addScaledVector(east, Math.sin(pa));
	const skyMinor = north.clone().multiplyScalar(-Math.sin(pa)).addScaledVector(east, Math.cos(pa));
	const minor = skyMinor
		.multiplyScalar(Math.cos(i))
		.addScaledVector(sight, farSide(id) * Math.sin(i));
	return { major, minor, normal: new Vector3().crossVectors(major, minor) };
}

/** A galaxy row that may draw a disc, from the last scan. */
interface Candidate {
	/** `node/row`. */
	key: string;
	node: string;
	row: number;
	/** Tree place (Mpc). */
	at: Vec3;
	/** Absolute magnitude, as the point draws it. */
	mag: number;
	/** Rank of its apparent magnitude from the camera at the scan. */
	seen: number;
	/** The point's colour at z = 0. */
	colour: Vector3;
	/** Rest g − r, NO_REST_COLOUR for none. */
	restColour: number;
}

interface Known {
	id: number;
	shape: Shape | null;
}

const LOADING = 'loading';
/** The retry key of the metadata; a candidate's key has a slash. */
const METADATA = 'metadata';

const VERTEX = (): string => /* glsl */ `
#include <common>
#include <logdepthbuf_pars_vertex>
varying vec2 vAt;
void main() {
	vAt = position.xy;
	gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
	// A galaxy past the far plane stays on it, as its point does.
	${clampToFarGlsl()}
	#include <logdepthbuf_vertex>
}
`;

const FRAGMENT = /* glsl */ `
#include <logdepthbuf_pars_fragment>
uniform vec3 uColour;
uniform float uLight;
varying vec2 vAt;
void main() {
	float r = length(vAt);
	if (r > 1.0) discard;
	float light = exp(-${SCALE_LENGTHS.toFixed(1)} * r) * (1.0 - smoothstep(0.85, 1.0, r));
	gl_FragColor = vec4(uColour * uLight * light, 1.0);
	#include <logdepthbuf_fragment>
}
`;

type Disc = Mesh<PlaneGeometry, ShaderMaterial>;

export class GalaxyDiscs {
	private readonly group = new Group();
	private readonly geometry = new PlaneGeometry(2, 2);
	private readonly matrix: number[] = [];
	private readonly discs = new Map<string, Disc>();
	private readonly shapes = new Map<string, Known | typeof LOADING>();
	private readonly retries: RetryBackoff<string>;
	private candidates: Candidate[] = [];
	/** The gx tree's class number of a galaxy: undefined until asked, null where it has none. */
	private galaxyClass: number | null | typeof LOADING | undefined;
	private lastScanMs = -Infinity;
	private loads = 0;
	private disposed = false;
	private readonly forward = new Vector3();
	private readonly rgb: [number, number, number] = [0, 0, 0];

	constructor(
		private readonly scene: Scene,
		private readonly starfield: StarfieldSystem,
		/** Asks for a frame: a shape or the metadata arrived, or a retry is due. */
		private readonly onChange: () => void
	) {
		this.group.name = 'galaxy-discs';
		this.group.matrixAutoUpdate = false;
		scene.add(this.group);
		this.retries = new RetryBackoff<string>(() => {
			if (!this.disposed) onChange();
		});
	}

	/** Per drawn frame, after the starfield's update. `focus` is the floating origin. */
	update(camera: PerspectiveCamera, focus: Vec3, viewportHeight: number, nowMs: number): void {
		this.group.matrix.fromArray(treeMatrixElements(focus, this.matrix, MPC_PC));
		this.group.matrixWorldNeedsUpdate = true;
		const p = camera.position;
		const cam = sceneToTree(p.x + focus[0], p.y + focus[1], p.z + focus[2], MPC_PC);
		const pxPerRad = viewportHeight / 2 / Math.tan((camera.fov * DEG) / 2);
		if (nowMs - this.lastScanMs >= SCAN_MS) {
			this.lastScanMs = nowMs;
			this.scan(cam, pxPerRad);
		}

		const d = camera.getWorldDirection(this.forward);
		const f = sceneToTree(d.x, d.y, d.z);
		const fLength = Math.hypot(f[0], f[1], f[2]);
		const shown: { candidate: Candidate; known: Known; px: number; distance: number }[] = [];
		for (const candidate of this.candidates) {
			const known = this.shapes.get(candidate.key);
			if (!known || known === LOADING || !known.shape) continue;
			const [x, y, z] = candidate.at;
			const radius = Math.hypot(x, y, z) * Math.tan(edgeAngle(known.shape));
			const depth = ((x - cam[0]) * f[0] + (y - cam[1]) * f[1] + (z - cam[2]) * f[2]) / fLength;
			// A disc wholly behind the camera would take the slot of one in view.
			if (depth < -radius) continue;
			const distance = Math.hypot(x - cam[0], y - cam[1], z - cam[2]);
			const px = (radius / Math.max(distance, 1e-12)) * pxPerRad;
			if (px > FROM_PX) shown.push({ candidate, known, px, distance });
		}
		shown.sort((a, b) => b.px - a.px);
		shown.length = Math.min(shown.length, MAX_DISCS);

		for (const disc of this.discs.values()) disc.visible = false;
		for (const { candidate, known, px, distance } of shown) {
			const view = this.starfield.node(candidate.node, GALAXY_TREE);
			// The tree's group hides at once when the stars go, while their gain fades out.
			if (!view?.points.parent?.visible) continue;
			const uniforms = (view.points.material as ShaderMaterial).uniforms;
			const own = candidate.restColour > NO_REST_COLOUR + 1;
			const { cct, dimming } = galaxyLight(own ? candidate.restColour : TYPICAL_REST_GR, distance);
			const mag = candidate.mag + 5 * Math.log10(distance * MPC_PC) - 5 + dimming;
			const t = Math.min(Math.max((px - FROM_PX) / (FULL_PX - FROM_PX), 0), 1);
			const light =
				starCoreLight(uniforms.uLimit.value - mag) *
				uniforms.uFade.value *
				uniforms.uGain.value *
				t *
				t *
				(3 - 2 * t);
			if (light <= 0) continue;
			const disc = this.discs.get(candidate.key) ?? this.makeDisc(candidate, known);
			disc.material.uniforms.uLight.value = light;
			const colour = disc.material.uniforms.uColour.value as Vector3;
			if (own) colour.fromArray(planckianRgb(cct, this.rgb));
			else colour.copy(candidate.colour);
			disc.visible = true;
		}
	}

	private makeDisc(candidate: Candidate, known: Known): Disc {
		const shape = known.shape!;
		const { major, minor, normal } = discAxes(candidate.at, shape, known.id);
		const [x, y, z] = candidate.at;
		const radius = Math.hypot(x, y, z) * Math.tan(edgeAngle(shape));
		const material = new ShaderMaterial({
			uniforms: { uColour: { value: new Vector3() }, uLight: { value: 0 } },
			vertexShader: VERTEX(),
			fragmentShader: FRAGMENT,
			// The stars' screen blending: a disc over its point brightens toward white, never past it.
			blending: CustomBlending,
			blendEquation: AddEquation,
			blendSrc: OneMinusDstColorFactor,
			blendDst: OneFactor,
			transparent: true,
			depthTest: true,
			depthWrite: false,
			side: DoubleSide
		});
		const disc = new Mesh(this.geometry, material);
		disc.name = `galaxy-disc-${known.id}`;
		disc.matrixAutoUpdate = false;
		disc.matrix.copy(
			new Matrix4()
				.makeBasis(major.multiplyScalar(radius), minor.multiplyScalar(radius), normal)
				.setPosition(x, y, z)
		);
		// Its box may be past the far plane, where the shader keeps it.
		disc.frustumCulled = false;
		disc.renderOrder = STAR_RENDER_ORDER;
		this.group.add(disc);
		this.discs.set(candidate.key, disc);
		return disc;
	}

	/** The brightest galaxy rows within reach of a disc, and their shapes' loads. */
	private scan(cam: Vec3, pxPerRad: number): void {
		const galaxy = this.galaxyClass;
		if (galaxy === undefined) this.askGalaxyClass();
		if (typeof galaxy !== 'number') return;
		const reach = (LARGEST_RADIUS_MPC * pxPerRad) / FROM_PX;
		const best: Candidate[] = [];
		for (const view of this.starfield.drawnNodes()) {
			if (view.tree !== GALAXY_TREE || !view.container.has('class')) continue;
			if (boxDistance(cam, view.info.centre, view.info.half) > reach) continue;
			const kind = view.container.uint8('class');
			const geometry = view.points.geometry;
			const at = geometry.getAttribute('position').array as Float32Array;
			const mags = geometry.getAttribute('mag').array as Float32Array;
			const colours = geometry.getAttribute('starColour').array as Uint8Array;
			const rest = geometry.getAttribute('restColour').array as Float32Array;
			const [ox, oy, oz] = view.origin;
			for (let row = 0; row < view.rows; row++) {
				if (kind[row] !== galaxy) continue;
				const x = ox + at[3 * row];
				const y = oy + at[3 * row + 1];
				const z = oz + at[3 * row + 2];
				const distance = Math.hypot(x - cam[0], y - cam[1], z - cam[2]);
				if (distance > reach) continue;
				// The rank leaves out the constant of the distance modulus.
				const seen = mags[row] + 5 * Math.log10(Math.max(distance, 1e-12));
				if (best.length === CANDIDATES && seen >= best[CANDIDATES - 1].seen) continue;
				const k = best.findIndex((c) => c.seen > seen);
				best.splice(k < 0 ? best.length : k, 0, {
					key: `${view.name}/${row}`,
					node: view.name,
					row,
					at: [x, y, z],
					mag: mags[row],
					seen,
					colour: new Vector3(
						colours[3 * row],
						colours[3 * row + 1],
						colours[3 * row + 2]
					).divideScalar(255),
					restColour: rest[row]
				});
				best.length = Math.min(best.length, CANDIDATES);
			}
		}
		this.candidates = best;
		const keys = new Set(best.map((c) => c.key));
		for (const [key, disc] of this.discs) {
			if (keys.has(key)) continue;
			this.group.remove(disc);
			disc.material.dispose();
			this.discs.delete(key);
		}
		for (const candidate of best) this.request(candidate);
	}

	private askGalaxyClass(): void {
		if (this.retries.waiting(METADATA)) return;
		this.galaxyClass = LOADING;
		void fetchExtrasolarMetadata()
			.then((meta) => {
				this.retries.clear(METADATA);
				this.galaxyClass = meta?.trees[GALAXY_TREE]?.classes.galaxy ?? null;
			})
			.catch((e: unknown) => {
				this.galaxyClass = undefined;
				this.retries.fail(METADATA);
				console.warn('[galaxy-discs] the extrasolar metadata did not load:', e);
			})
			.finally(() => {
				if (!this.disposed) this.onChange();
			});
	}

	/** The ID and shape of a candidate's row, at most `LOADS_IN_FLIGHT` at once. */
	private request(candidate: Candidate): void {
		const key = candidate.key;
		const kept = this.shapes.get(key);
		if (kept !== undefined && kept !== LOADING) {
			this.shapes.delete(key);
			this.shapes.set(key, kept);
		}
		if (kept !== undefined || this.loads >= LOADS_IN_FLIGHT || this.retries.waiting(key)) return;
		this.shapes.set(key, LOADING);
		this.loads++;
		this.retries.trying(key);
		void this.load(candidate)
			.then((known) => {
				this.retries.clear(key);
				this.keep(key, known);
			})
			.catch((e: unknown) => {
				this.shapes.delete(key);
				this.retries.fail(key);
				console.warn(`[galaxy-discs] the shape of ${key} did not load:`, e);
			})
			.finally(() => {
				this.loads--;
				if (!this.disposed) this.onChange();
			});
	}

	private async load({ node, row }: Candidate): Promise<Known> {
		const id = await this.starfield.starId({ tree: GALAXY_TREE, node, row });
		const redshift = await extrasolarLookup.row(REDSHIFT_SLUG, id);
		return { id, shape: redshift && galaxyShape(redshift) };
	}

	private keep(key: string, known: Known): void {
		this.shapes.delete(key);
		this.shapes.set(key, known);
		for (const old of this.shapes.keys()) {
			if (this.shapes.size <= KEPT_SHAPES) break;
			if (this.shapes.get(old) !== LOADING) this.shapes.delete(old);
		}
	}

	dispose(): void {
		this.disposed = true;
		for (const disc of this.discs.values()) disc.material.dispose();
		this.discs.clear();
		this.geometry.dispose();
		this.scene.remove(this.group);
	}
}
