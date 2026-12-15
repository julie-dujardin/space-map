/**
 * The planned trajectory, drawn on the map, and the ones it was chosen from.
 *
 * Vertices are centre-relative Float64, rebased into Float32 against the
 * focus like trails, but centred on whatever the transfer goes round rather
 * than the body's own parent.
 *
 * Markers are sprites, not geometry, so a burn stays the same screen size at
 * Earth or at Neptune.
 *
 * Hazards carry dates, never positions: the covered stretch is cut from the
 * arcs by date, and markers are placed from where the craft is on that date,
 * so the panel and the map can't disagree.
 */

import {
	CanvasTexture,
	Color,
	Group,
	Mesh,
	Scene,
	Sprite,
	SpriteMaterial,
	Vector3,
	type PerspectiveCamera,
	type ShaderMaterial
} from 'three';
import { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { attachCanvasForwarders } from '#lib/scene/label/forward.ts';
import { onTapNotDrag } from '#lib/scene/objects/tap-not-drag.ts';
import {
	acceptedBodyLabelRects,
	isScreenOccluded,
	reserveLabelRects,
	type AcceptedRect
} from '#lib/scene/label/culling.ts';
import { liveScreenOccluders } from '#lib/scene/visibility/update.ts';
import { projectVisible } from '#lib/scene/setup/depth-mode.ts';
import { HALO_RADIUS_PX } from '#lib/scene/types.ts';
import '#lib/scene/label/label.css';
// Deep imports, not the kernel's index: the index re-exports Lambert, the
// porkchop and the vehicle catalogue — a chunk only `/nav` should pull in,
// and this overlay is held by the renderer from the first frame. `path.ts`
// is types-only for the same reason; built-path reads live in `path-sample`.
import type { EndOrbitPath, PathArc, TrajectoryPath } from '#lib/math/travel/path.ts';
import type { Vec3 as TravelVec3 } from '#lib/math/travel/vec3.ts';
import type { PathEndLabel, PathStep, LabelledPath } from '#lib/travel/labelled-path.ts';
import { craftPositionAt, crossingWindow } from '#lib/math/travel/path-sample.ts';
import { eclipticToScene } from '#lib/math/travel/state.ts';
import { kmToScene } from '#lib/math/units.ts';
import { buildFatLineFromThin, writeFatTrailVertices } from '#lib/scene/objects/trail/geometry.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
// A coast is the plan itself; a drive held all the way is a different kind of
// flying and reads warm to say so. Shared with the timeline under the map.
import { ARC_COLORS } from '#lib/travel/arc-colors.ts';
import { HAZARD_COLORS } from '#lib/travel/hazard-colors.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { systemOf } from '#lib/state/nav-end.ts';
// Type only: `hazards.ts` reaches the trajectory kernel, and this module is held
// by the renderer from the first frame.
import type { HazardSeverity, LabelledHazard } from '#lib/travel/hazards.ts';
import './hazards.css';
import { keepOutOfMeter } from '#lib/scene/exposure/decorative.ts';

/** Wide enough to read against a trail crossing it, not so wide it hides one. */
const LINE_WIDTH = 3;

/**
 * Full strength, unlike the orbit trails it crosses: a trail is dimmed
 * furniture, but the plan is the thing being read.
 */
const LINE_BRIGHTNESS = 1;

/**
 * Trajectories still being chosen between: thinner and dimmer than the picked
 * one, so picking reads as it coming forward. Still well above the trails,
 * since half a dozen of these are the whole map content while undecided.
 */
const OPTION_WIDTH = 2;
const OPTION_BRIGHTNESS = 0.6;

/**
 * Trajectories once one has been taken: still drawn, so the plan can be read
 * against what it was chosen from, but under the orbit trails — no longer
 * anything to decide about.
 */
const FAINT_WIDTH = 1.5;
const FAINT_BRIGHTNESS = 0.3;

/**
 * The orbit at either end: thin, drawn only once near enough to read as a
 * ring rather than a speck. Threshold scales with the orbit's own radius —
 * a parking orbit is otherwise smaller than the planet's dot at system scale.
 */
const RING_WIDTH = 1.5;
const RING_BRIGHTNESS = 0.85;
const RING_VISIBLE_RADII = 60;

/** Screen sizes of the markers, in the units an unattenuated sprite scales by.
 *  A step is white like the craft that flies it, smaller — the trip has many
 *  of these and one craft. */
const STEP_SIZE = 0.018;
/** The craft is the one marker that moves, so it is the one that reads first. */
const CRAFT_SIZE = 0.026;
const CRAFT_COLOR = '#ffffff';

/** Drawn after trails so the plan sits on top of the orbits it crosses. */
const PATH_RENDER_ORDER = 4;

/** Between two systems every trajectory on offer runs along one line, so the
 *  alternatives draw under the plan there. */
const CROSSING_OPTION_RENDER_ORDER = PATH_RENDER_ORDER - 0.5;

/** The lit line draws over every other line, the plan included: the pointer is
 *  on it. */
const LIT_RENDER_ORDER = PATH_RENDER_ORDER + 0.5;

/** Each alternative draws one step under the one listed before it. At one
 *  render order three.js draws the nearest piece last, so where lines overlap
 *  the colour would change with the view. */
const OPTION_ORDER_STEP = 0.01;

/**
 * A surface end's ground stretch dips inside an atmosphere, whose shell
 * writes depth from outside — at the plan's own render order the shell would
 * erase it. Drawn after the opaque planet but before the shell instead, so
 * the glow composites over the line rather than the descent vanishing at its edge.
 */
const GROUND_RENDER_ORDER = 1.5;

/**
 * A hazard is a wide band laid *under* the plan, not a repaint of it — the
 * arc's own colours already say how each stretch is flown.
 */
const HAZARD_LINE_WIDTH = 9;
/** Full strength. These are the one thing on the map asking to be noticed. */
const HAZARD_BRIGHTNESS = 1;
/** Under the plan, over the trails. Worse hazards draw over milder ones, so a
 *  stretch that is several at once takes the colour of the worst of them. */
const HAZARD_RENDER_ORDER: Record<HazardSeverity, number> = {
	notice: PATH_RENDER_ORDER - 3,
	caution: PATH_RENDER_ORDER - 2,
	severe: PATH_RENDER_ORDER - 1
};
/** Order to build in, so the worst is added last and wins a depth-free tie
 *  against a band of the same tier belonging to another hazard. */
const SEVERITY_ORDER: HazardSeverity[] = ['notice', 'caution', 'severe'];

/** The warning marker's screen size, between a burn dot and the meeting ring. */
const HAZARD_MARKER_SIZE = 0.03;
/** The gap between a marker and its chip, px: the chip's margin in hazards.css. */
const HAZARD_CHIP_GAP_PX = 16;

/** How much of a crossing is given up to the fade at an end it cannot follow.
 *  Long enough to read as the line letting go rather than as it being cut. */
const FADE_FRACTION = 0.2;

/** A filled dot, for the points on the trip where something is spent. */
function dotTexture(color: string): CanvasTexture {
	const size = 64;
	const canvas = document.createElement('canvas');
	canvas.width = canvas.height = size;
	const ctx = canvas.getContext('2d')!;
	ctx.beginPath();
	ctx.arc(size / 2, size / 2, size / 2 - 10, 0, Math.PI * 2);
	ctx.fillStyle = color;
	ctx.fill();
	ctx.lineWidth = 6;
	// A dark rim keeps the dot readable against a bright planet behind it.
	ctx.strokeStyle = 'rgba(0,0,0,0.65)';
	ctx.stroke();
	return new CanvasTexture(canvas);
}

/**
 * A hazard's own marker: a filled triangle, the one shape on this overlay that
 * is not a dot.
 */
function warningTexture(color: string): CanvasTexture {
	const size = 64;
	const canvas = document.createElement('canvas');
	canvas.width = canvas.height = size;
	const ctx = canvas.getContext('2d')!;
	const inset = 8;
	ctx.beginPath();
	ctx.moveTo(size / 2, inset);
	ctx.lineTo(size - inset, size - inset);
	ctx.lineTo(inset, size - inset);
	ctx.closePath();
	ctx.fillStyle = color;
	ctx.fill();
	// The same dark rim the dots carry, for the same reason: a bright limb behind.
	ctx.lineWidth = 6;
	ctx.lineJoin = 'round';
	ctx.strokeStyle = 'rgba(0,0,0,0.65)';
	ctx.stroke();
	return new CanvasTexture(canvas);
}

/**
 * Samples of `arc` between two dates, within the drawn window. Uses the
 * arc's own vertices rather than a re-derived sub-arc — re-solving at a
 * different sampling would leave the band visibly beside the line on a tight
 * curve. A hazard shorter than the sample gap gets no band, just a marker.
 */
function spanPoints(
	arc: PathArc,
	startJd: number,
	endJd: number,
	window: { from: number; to: number }
): TravelVec3[] {
	const points: TravelVec3[] = [];
	for (let i = window.from; i < window.to; i++) {
		if (arc.jds[i] >= startJd && arc.jds[i] <= endJd) points.push(arc.points[i]);
	}
	return points;
}

function makeSprite(texture: CanvasTexture, scale: number): Sprite {
	const material = new SpriteMaterial({
		map: texture,
		transparent: true,
		sizeAttenuation: false,
		depthTest: false
	});
	keepOutOfMeter(material);
	const sprite = new Sprite(material);
	sprite.scale.setScalar(scale);
	sprite.renderOrder = PATH_RENDER_ORDER;
	return sprite;
}

/** One drawn arc: the line, plus the centre-relative vertices it is rebuilt from. */
interface DrawnArc {
	line: Mesh;
	/** The trajectory it belongs to, so hovering one can pick out its own arcs. */
	owner: string | null;
	/** What its vertices are measured from, when that is not the path's own
	 *  centre: a planet-frame end hangs off its body wherever the body is now. */
	anchorId: string | null;
	/** What it is drawn in when nothing is hovering it. */
	color: string;
	brightness: number;
	width: number;
	renderOrder: number;
	/** Scene units, relative to whatever `anchorId` names. */
	local: Float64Array;
	/** Scratch the rebase writes into before the fat line takes it. */
	positions: Float32Array;
	alphas: Float32Array;
	count: number;
}

/**
 * An end orbit's line, plus what decides whether it's worth drawing: centre
 * and radius, in scene units. Belongs to the trajectory like any other line
 * here, so it sits where the arc meets its body, not where the body is now.
 */
interface DrawnRing {
	arc: DrawnArc;
	/** The body's centre in scene units, in the arc's own frame. */
	local: Vec3;
	/** The orbit's own size, not the drawn line's — in the interplanetary frame
	 *  the line is smeared over millions of km and is still that same orbit. */
	radius: number;
	/** Where that centre is this frame, from the last {@link TravelPathOverlay.reposition}. */
	readonly world: Vector3;
}

/** A marker and where it sits, in scene units relative to {@link anchorId} — or
 *  to the path's centre body when that is null. */
interface DrawnMarker {
	sprite: Sprite;
	local: Vec3;
	anchorId: string | null;
}

/** A label on one end of an option, and where it sits, same units. */
interface DrawnLabel {
	object: CSS2DObject;
	local: Vec3;
	anchorId: string | null;
	/** The trajectory it names — see DrawnArc.owner. */
	owner: string | null;
	/** Measured once the element is laid out; 0 until then. */
	width: number;
	height: number;
	/** Whether it lost its slot to a nearer label and is down to its ring. Held so
	 *  the class is only written when it changes rather than every frame. */
	dimmed: boolean;
	/** An alternative's end once one trajectory has been taken: the ring alone, and
	 *  out of the cull — a ring is small enough not to be in anyone's way. */
	faint: boolean;
	/** A step of the trip: ranked under the end labels for screen space, and
	 *  hidden outright — dot and all — behind a body. */
	step?: boolean;
	/** A hazard's chip: ranked under the steps, and hidden when it loses. */
	hazard?: boolean;
	/** A chip's severity, 0 for the worst. Chips on one point (the gas and the
	 *  dust both peak at top speed) leave the text to the worst. */
	severityRank?: number;
	/** The step's own dot, shown and hidden with the label. */
	sprite?: Sprite;
	/** A step's date, which settles a tie with a label as far from the camera. */
	jd?: number;
	/** The body outside the solar system a step happens at: the step is at its
	 *  centre, which its far cap would otherwise hide. */
	centreOf?: string;
}

/**
 * The label an end of a trajectory or a step of the trip wears: name and date
 * beside a halo slot, anchored on the point.
 *
 * An end's halo is the ring every body wears, in the colour of the arc it
 * caps. A step's is an invisible hit area over its dot — the dot itself is the
 * marker — so a dimmed step is still pressable at the point.
 *
 * With `onSelect` it's a button, and gestures forward to the canvas so
 * grabbing it still drags the camera — the same treatment body and feature
 * labels get. Without one it's just a caption, and lets every gesture through.
 */
function makePathLabel(
	kind: 'end' | 'step',
	name: string,
	when: string,
	opts: {
		canvas: HTMLCanvasElement;
		/** The capped arc's colour. Absent for a step, whose halo is invisible. */
		color?: string;
		onSelect?: () => void;
		onHover?: (hovered: boolean) => void;
	}
): CSS2DObject {
	const { canvas, color, onSelect, onHover } = opts;
	const el = document.createElement(onSelect ? 'button' : 'div');
	if (el instanceof HTMLButtonElement) el.type = 'button';
	el.className =
		kind === 'step'
			? 'scene-path-label scene-path-label--step'
			: `scene-path-label${onSelect ? '' : ' scene-path-label--static'}`;
	el.setAttribute('aria-label', `${name} \u2014 ${when}`);

	const halo = document.createElement('span');
	halo.className = 'scene-path-label__halo';
	if (color) {
		halo.style.border = `2px solid ${color}`;
		halo.style.background = `${color}22`;
	}
	const text = document.createElement('span');
	text.className = 'scene-path-label__text';
	const nameEl = document.createElement('span');
	nameEl.className = 'scene-path-label__name';
	nameEl.dir = 'auto';
	nameEl.textContent = name;
	const whenEl = document.createElement('span');
	whenEl.className = 'scene-path-label__when';
	whenEl.dir = 'auto';
	whenEl.textContent = when;
	text.append(nameEl, whenEl);
	el.append(halo, text);

	// Only a pressable label takes the canvas gestures over; a static caption
	// lets them all through.
	if (onSelect) {
		attachCanvasForwarders(el, canvas);
		onTapNotDrag(el, onSelect);
	}
	if (onHover) {
		el.addEventListener('mouseenter', () => onHover(true));
		el.addEventListener('mouseleave', () => onHover(false));
	}

	const object = new CSS2DObject(el);
	// Anchored by the point, with the halo pulled back over it by its own radius,
	// so the ring straddles the place and the text runs off to the side.
	object.center.set(0, 0.5);
	return object;
}

/** Where a label stands for screen space: ends first, then steps, then chips. */
function rank(label: DrawnLabel): number {
	return label.hazard ? 2 : label.step ? 1 : 0;
}

/** Labels whose distances from the camera differ by less than this share are
 *  as near as each other. */
const DISTANCE_TIE = 0.01;

/** The nearer label first. Labels on one point, as a launch and the burn hours
 *  after it seen from another galaxy, are as near as each other up to a
 *  rounding that every camera move stirs, so the later step wins there. */
function nearerFirst(
	a: { label: DrawnLabel; distance: number },
	b: { label: DrawnLabel; distance: number }
): number {
	if (Math.abs(a.distance - b.distance) > DISTANCE_TIE * Math.min(a.distance, b.distance)) {
		return a.distance - b.distance;
	}
	return (b.label.jd ?? 0) - (a.label.jd ?? 0);
}

/** Whether a label box overlaps one of the first `count` of `rects`. */
function overlapsAny(
	rects: readonly AcceptedRect[],
	count: number,
	left: number,
	right: number,
	y: number,
	height: number
): boolean {
	for (let i = 0; i < count; i++) {
		const a = rects[i];
		if (left < a.right && right > a.left && Math.abs(y - a.y) < (height + a.h) / 2) return true;
	}
	return false;
}

/** `at` relative to the basis the scene is drawn from. Null with no place. */
function toOffset(at: Vec3 | null, basis: Vec3): Vec3 | null {
	return at && [at[0] - basis[0], at[1] - basis[1], at[2] - basis[2]];
}

export class TravelPathOverlay {
	private readonly group = new Group();
	/** What hangs off a body other than the centre of the path, by that body. */
	private readonly anchored = new Map<string, Group>();
	private arcs: DrawnArc[] = [];
	/** The end orbits, which are among `arcs` too — this is what gates them on how
	 *  close the camera is. */
	private rings: DrawnRing[] = [];
	private markers: DrawnMarker[] = [];
	/** The ends of the options, named and dated; empty once one is chosen. */
	private labels: DrawnLabel[] = [];
	/** The plan's drawn steps, for hazards about the same moment to ride. */
	private drawnSteps: { step: PathStep; label: DrawnLabel }[] = [];
	/** Where the craft is right now; hidden whenever it is not in flight. */
	private craft: DrawnMarker | null = null;
	private path: TrajectoryPath | null = null;
	/** What every vertex here is measured from — the chosen path's centre, or the
	 *  alternatives' when none has been chosen. They always agree: the centre falls
	 *  out of the pair of ends, which every trajectory on offer shares. */
	private center: string | null = null;
	/** The bodies the drawn trip leaves from and goes to. */
	private ends: readonly string[] = [];
	/** The drawn trip goes from one star system to another. */
	private crossing = false;
	private layer: number | null = null;
	private readonly offset = new Vector3();
	private readonly projected = new Vector3();
	/** Pooled screen rects handed to the label cull; never reallocated. */
	private readonly rects: AcceptedRect[] = [];
	/** Scratch for settling the labels against each other, nearest first. */
	private readonly order: {
		label: DrawnLabel;
		left: number;
		right: number;
		y: number;
		distance: number;
	}[] = [];
	/** Which trajectory the reader is pointing at, from either end of the link —
	 *  a label out here or its mark on the launch-window field. */
	private hovered: string | null = null;
	private readonly tint = new Color();

	constructor(
		private readonly scene: Scene,
		private readonly canvas: HTMLCanvasElement
	) {
		// The arcs carry their own world offsets, so the group never moves.
		this.group.frustumCulled = false;
		this.scene.add(this.group);
	}

	/** The body every vertex is measured from; null when nothing is drawn. */
	get centerId(): string | null {
		return this.center;
	}

	get isEmpty(): boolean {
		return this.center === null;
	}

	/** The bodies the drawn trip leaves from and goes to; empty when nothing is drawn. */
	get endIds(): readonly string[] {
		return this.ends;
	}

	/** The chosen trajectory, for reading the trip off — null while only
	 *  alternatives are drawn. */
	get plan(): TrajectoryPath | null {
		return this.path;
	}

	/** Hide the whole plan with the rest of the map furniture in immersive mode. */
	setLayer(layer: number): void {
		this.layer = layer;
		this.group.traverse((object) => object.layers.set(layer));
	}

	/**
	 * Draw `path` as the plan and `options` as what it was chosen from,
	 * replacing whatever was drawn before; both may be empty to clear it.
	 *
	 * Only the plan gets markers and a craft — an alternative is a shape, not
	 * an itinerary, and a half-dozen burn-dot sets would bury the one being
	 * read. Alternatives keep their labels only while the choice is open; once
	 * one is taken they drop to a faint ringed line, read against the plan.
	 *
	 * Vertices land centre-relative; `reposition` places them.
	 */
	set(
		plan: LabelledPath | null,
		options: readonly LabelledPath[] = [],
		hazards: readonly LabelledHazard[] = [],
		steps: readonly PathStep[] = []
	): void {
		this.clear();
		this.path = plan?.path ?? null;
		this.center = plan?.path.centerId ?? options[0]?.path.centerId ?? null;
		const stops = (plan?.path ?? options[0]?.path)?.stops ?? [];
		this.ends = stops
			.filter((stop) => stop.kind === 'departure' || stop.kind === 'arrival')
			.map((stop) => stop.bodyId);
		const [from, to] = this.ends;
		this.crossing = from !== undefined && to !== undefined && systemOf(from) !== systemOf(to);

		// Behind the plan, so a chosen trajectory running alongside one it beat is
		// the line drawn on top.
		const chosen = plan !== null;
		const optionOrder = this.crossing ? CROSSING_OPTION_RENDER_ORDER : PATH_RENDER_ORDER;
		options.forEach((option, index) => {
			this.addArcs(
				option.path,
				chosen ? FAINT_WIDTH : OPTION_WIDTH,
				chosen ? FAINT_BRIGHTNESS : OPTION_BRIGHTNESS,
				option.id,
				false,
				optionOrder - (index + 1) * OPTION_ORDER_STEP
			);
			this.addEndLabels(option, chosen);
		});
		if (plan) {
			this.addPlan(plan, steps);
			// After the plan, so its markers are already in the group and this only
			// adds its own. Hazards belong to the trajectory being read: an
			// alternative is a shape rather than an itinerary, and half a dozen sets
			// of warnings would bury the one being decided about.
			this.addHazards(plan.path, hazards);
		}
		// A rebuild throws away the styling, and the pointer has not moved.
		this.applyHover();

		if (this.layer !== null) this.setLayer(this.layer);
	}

	/**
	 * Lay each hazard's stretch under the plan, and mark it on the line.
	 *
	 * Hazards name dates, never places: the stretch is cut from the arcs by
	 * date, and the marker placed from where the craft is on that date. Inside
	 * one system the marker is where the hazard starts. Hazards start at
	 * different points of the arc, so every chip keeps its text. Between two
	 * systems all of them start at the departure: the marker is where the
	 * hazard peaks, and a chip gives way to the labels it would cover.
	 */
	private addHazards(path: TrajectoryPath, hazards: readonly LabelledHazard[]): void {
		const ordered = [...hazards].sort(
			(a, b) => SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity)
		);

		for (const hazard of ordered) {
			const color = HAZARD_COLORS[hazard.severity];
			// Painted tier by tier, so the arc reddens into the worst of it. A hazard
			// with no bands is one that holds for the whole crossing rather than for
			// a part of it, and says so by giving the map nothing to draw.
			for (const band of hazard.bands) {
				path.arcs.forEach((arc, index) => {
					// No owner: a band belongs to the plan, which the hover link does not
					// pick out. A band only ever lies on the crossing, so it takes the
					// centre's frame whichever frame the ends are drawn in.
					this.addLine(
						spanPoints(arc, band.startJd, band.endJd, crossingWindow(path, index)),
						HAZARD_COLORS[band.severity],
						HAZARD_LINE_WIDTH,
						HAZARD_BRIGHTNESS,
						null,
						{ renderOrder: HAZARD_RENDER_ORDER[band.severity] }
					);
				});
			}

			// A hazard about a step of the trip — the entry warning, a belt pass —
			// rides that step's label as one more line instead of chipping beside
			// it, where the two would sit on the same point and fight.
			if (this.mergeIntoStep(hazard, color)) continue;

			// An arrival hazard can start where the arc ends, and one whose geometry
			// was never rebuilt has nowhere to go at all: no point, no marker.
			const at = craftPositionAt(path, this.crossing ? hazard.peakJd : hazard.startJd);
			if (!at) continue;
			const local = eclipticToScene(at.r) as Vec3;
			const anchorId = at.centerId === path.centerId ? null : at.centerId;
			const sprite = makeSprite(warningTexture(color), HAZARD_MARKER_SIZE);
			this.parentOf(anchorId).add(sprite);
			this.markers.push({ sprite, local, anchorId });

			const element = document.createElement('div');
			element.className = 'scene-hazard-label';
			element.style.color = color;
			element.textContent = hazard.label;
			const object = new CSS2DObject(element);
			// Anchored on the point with the text running off to its side, the way an
			// end label is.
			object.center.set(0, 0.5);
			this.parentOf(anchorId).add(object);
			// A null owner keeps it out of the hover styling: a chip is not part of
			// the link with the launch-window field. Inside one system `faint` also
			// keeps it out of the cull.
			this.labels.push({
				object,
				local,
				anchorId,
				owner: null,
				width: 0,
				height: 0,
				dimmed: false,
				faint: !this.crossing,
				hazard: true,
				severityRank: SEVERITY_ORDER.length - 1 - SEVERITY_ORDER.indexOf(hazard.severity)
			});
		}
	}

	/**
	 * Hand `hazard` to the step it is about, where there is one: the entry
	 * warning to the aero pass, a belt pass to its swing-by. Everything else —
	 * cruise-long doses, conjunctions, lag — is about no step and keeps its
	 * chip. True when a step took it, as one more line on its label.
	 */
	private mergeIntoStep(hazard: LabelledHazard, color: string): boolean {
		const wanted =
			hazard.kind === 'aeroassist'
				? 'aero-pass'
				: hazard.kind === 'belt-crossing'
					? 'assist'
					: null;
		if (!wanted) return false;
		let best: DrawnLabel | null = null;
		let bestGap = Infinity;
		for (const { step, label } of this.drawnSteps) {
			if (step.kind !== wanted) continue;
			if (hazard.bodyId && step.bodyId !== hazard.bodyId) continue;
			// Nearest by date, for a trip that swings by the same body twice. The
			// dates are priced on one side and drawn on the other, so they need not
			// agree to the day — being about the same moment is what is matched.
			const gap = Math.abs(step.jd - hazard.peakJd);
			if (gap < bestGap) {
				bestGap = gap;
				best = label;
			}
		}
		if (!best) return false;
		const el = best.object.element;
		const line = document.createElement('span');
		line.className = 'scene-path-label__hazard';
		line.style.color = color;
		line.dir = 'auto';
		line.textContent = hazard.label;
		el.querySelector('.scene-path-label__text')?.append(line);
		el.setAttribute('aria-label', `${el.getAttribute('aria-label')} — ${hazard.label}`);
		return true;
	}

	/** The chosen trajectory: its arcs at full strength, its steps as pressable
	 *  dots, and the dot that rides it. No end labels of its own — the first and
	 *  last steps are the ends, named and dated by the timeline. */
	private addPlan(plan: LabelledPath, steps: readonly PathStep[]): void {
		const path = plan.path;
		this.addArcs(path, LINE_WIDTH, LINE_BRIGHTNESS, null, true);
		this.addEndOrbits(path);
		this.addSteps(path, steps);
		for (const marker of this.markers) this.parentOf(marker.anchorId).add(marker.sprite);

		// Added last so it draws over the burn it is sitting on when the two meet.
		this.craft = {
			sprite: makeSprite(dotTexture(CRAFT_COLOR), CRAFT_SIZE),
			local: [0, 0, 0],
			anchorId: null
		};
		this.craft.sprite.visible = false;
		this.group.add(this.craft.sprite);
	}

	/**
	 * The plan's instant steps — burns, passes — each a dot on the arc with a
	 * pressable label. Placed from where the craft is on the step's date, the
	 * same rule the hazard markers follow, so the dots sit on the drawn line.
	 */
	private addSteps(path: TrajectoryPath, steps: readonly PathStep[]): void {
		for (const step of steps) {
			const at = craftPositionAt(path, step.jd);
			if (!at) continue;
			const local = eclipticToScene(at.r) as Vec3;
			const anchorId = at.centerId === path.centerId ? null : at.centerId;
			const sprite = makeSprite(dotTexture(CRAFT_COLOR), STEP_SIZE);
			this.markers.push({ sprite, local, anchorId });
			const object = makePathLabel('step', step.name, step.when, {
				canvas: this.canvas,
				onSelect: step.onPick
			});
			this.parentOf(anchorId).add(object);
			this.labels.push({
				object,
				local,
				anchorId,
				// No owner: the plan is not part of the hover link with the field.
				owner: null,
				width: 0,
				height: 0,
				dimmed: false,
				faint: false,
				step: true,
				sprite,
				jd: step.jd,
				centreOf: step.bodyId && isExtrasolarObjectId(step.bodyId) ? step.bodyId : undefined
			});
			this.drawnSteps.push({ step, label: this.labels[this.labels.length - 1] });
		}
	}

	/**
	 * Label a trajectory at both ends.
	 *
	 * Only the alternatives wear these — the plan's ends are its first and
	 * last steps, named and dated by the timeline. Each label caps its own
	 * arc: the departure point, and the *meeting* point where the destination
	 * will be when the craft gets there. Those are dated places, so a set of
	 * offers spreads along the orbits instead of stacking on the bodies.
	 *
	 * Each end takes the colour of the arc it caps, so the two differ when a
	 * trajectory is flown differently at each end (e.g. boost then braking).
	 */
	private addEndLabels(trajectory: LabelledPath, faint = false): void {
		const { path, onSelect } = trajectory;
		const first = path.arcs[0];
		const last = path.arcs[path.arcs.length - 1];
		const departure = path.stops.find((stop) => stop.kind === 'departure');
		const ends: { local: Vec3; end: PathEndLabel; color: string }[] = [
			{
				local: eclipticToScene(path.meeting.r) as Vec3,
				end: trajectory.arrival,
				color: ARC_COLORS[last?.kind ?? 'cruise']
			}
		];
		if (departure) {
			ends.push({
				local: eclipticToScene(departure.r) as Vec3,
				end: trajectory.departure,
				color: ARC_COLORS[first?.kind ?? 'cruise']
			});
		}
		for (const { local, end, color } of ends) {
			if (!end.name) continue;
			const object = makePathLabel('end', end.name, end.when, {
				canvas: this.canvas,
				color,
				onSelect,
				onHover: trajectory.onHover
			});
			if (faint) object.element.classList.add('scene-path-label--faint');
			this.group.add(object);
			this.labels.push({
				object,
				local,
				anchorId: null,
				owner: onSelect ? trajectory.id : null,
				width: 0,
				height: 0,
				dimmed: false,
				faint
			});
		}
	}

	/**
	 * Pick one trajectory out of the rest, or none — the other half of the
	 * link with the launch-window field, where pointing at a mark there lights
	 * the arc here and vice versa. Nothing is rebuilt; colour and width are
	 * uniforms.
	 */
	setHovered(id: string | null): void {
		if (this.hovered === id) return;
		this.hovered = id;
		this.applyHover();
	}

	private applyHover(): void {
		for (const arc of this.arcs) {
			if (arc.owner === null) continue;
			const lit = arc.owner === this.hovered;
			const material = arc.line.material as ShaderMaterial;
			(material.uniforms.uColor.value as Color)
				.set(arc.color)
				.multiplyScalar(lit ? LINE_BRIGHTNESS : arc.brightness);
			material.uniforms.uLineWidth.value = lit ? LINE_WIDTH : arc.width;
			arc.line.renderOrder = lit ? LIT_RENDER_ORDER : arc.renderOrder;
		}
		for (const label of this.labels) {
			if (label.owner === null) continue;
			label.object.element.classList.toggle('scene-path-label--lit', label.owner === this.hovered);
		}
	}

	/**
	 * Lay one trajectory's arcs down, centre-relative and unplaced.
	 *
	 * An end with a passage hands its last stretch over: the arc stops at the
	 * SOI crossing and the passage continues, so those samples are left out
	 * here. Only the plan is patched this way — an option is a shape, not a
	 * body-scale detail, and keeps its whole arc.
	 */
	private addArcs(
		path: TrajectoryPath,
		width: number,
		brightness: number,
		owner: string | null = null,
		patched = false,
		renderOrder = PATH_RENDER_ORDER
	): void {
		// Planet-frame, the crossing and the end it runs into are in different
		// frames and no longer meet — the crossing is given up before the
		// handover point rather than drawn to a spot it visibly misses. A held stop
		// at a planet has no passage, but its ring rides the live planet just the same.
		const parts = patched && path.frame === 'planetary';
		const ends = (at: 'departure' | 'arrival') =>
			parts &&
			path.endOrbits.some(
				(orbit) =>
					orbit.at === at &&
					(orbit.approach.length > 1 ||
						(this.crossing &&
							orbit.anchorId !== path.centerId &&
							systemOf(orbit.bodyId) !== orbit.bodyId))
			);
		path.arcs.forEach((arc, index) => {
			const { from, to } = patched
				? crossingWindow(path, index)
				: { from: 0, to: arc.points.length };
			this.addLine(arc.points.slice(from, to), ARC_COLORS[arc.kind], width, brightness, owner, {
				fadeIn: index === 0 && ends('departure'),
				fadeOut: index === path.arcs.length - 1 && ends('arrival'),
				renderOrder
			});
		});
	}

	/**
	 * The orbits the trip starts and ends in, and the passages down to them.
	 *
	 * The passage draws at every zoom, in the crossing's frame — it's where
	 * the crossing stops. The orbit is body-scale (a few hundred km over a
	 * planet drawn system-scale), so it waits in its own list for the camera.
	 */
	private addEndOrbits(path: TrajectoryPath): void {
		for (const orbit of path.endOrbits) {
			const anchorId = this.anchorOf(path, orbit);
			// The stretches inside the atmosphere — the ground leg, an aero pass's
			// dips — go under its glow; the rest of the approach keeps the plan's
			// own place above the trails. Neighbouring pieces share a sample so the
			// whole run stays one line.
			const grounds = (orbit.ground ?? []).filter((range) => range.to > range.from);
			if (grounds.length > 0) {
				let at = 0;
				for (const range of grounds) {
					if (range.from > at) {
						this.addLine(
							orbit.approach.slice(Math.max(0, at - 1), range.from + 1),
							ARC_COLORS.cruise,
							LINE_WIDTH,
							LINE_BRIGHTNESS,
							null,
							{ anchorId }
						);
					}
					this.addLine(
						orbit.approach.slice(range.from, range.to),
						ARC_COLORS.cruise,
						LINE_WIDTH,
						LINE_BRIGHTNESS,
						null,
						{ anchorId, renderOrder: GROUND_RENDER_ORDER }
					);
					at = range.to;
				}
				if (at < orbit.approach.length) {
					this.addLine(
						orbit.approach.slice(Math.max(0, at - 1)),
						ARC_COLORS.cruise,
						LINE_WIDTH,
						LINE_BRIGHTNESS,
						null,
						{ anchorId }
					);
				}
			} else if (orbit.turn) {
				// The wait for the node is the orbit already, not the way in, so it
				// takes the ring's own weight: at the trip's it is the brighter of two
				// circles the same size and reads as the orbit the trip ends in.
				const { from, to } = orbit.turn;
				const before = orbit.approach.slice(0, from + 1);
				const after = orbit.approach.slice(to - 1);
				// The coast sits at one end or the other, so the stretch beyond it is
				// usually the single shared sample and nothing to draw.
				for (const part of [before, after]) {
					if (part.length < 2) continue;
					this.addLine(part, ARC_COLORS.cruise, LINE_WIDTH, LINE_BRIGHTNESS, null, { anchorId });
				}
				this.addLine(
					orbit.approach.slice(from > 0 ? from - 1 : 0, to),
					ARC_COLORS.cruise,
					RING_WIDTH,
					RING_BRIGHTNESS,
					null,
					{ anchorId }
				);
			} else {
				this.addLine(orbit.approach, ARC_COLORS.cruise, LINE_WIDTH, LINE_BRIGHTNESS, null, {
					anchorId
				});
			}
			const ring = this.addLine(
				orbit.points,
				ARC_COLORS.cruise,
				RING_WIDTH,
				RING_BRIGHTNESS,
				null,
				{
					anchorId
				}
			);
			if (!ring) continue;
			// Where the body sits inside the arc's own frame: at the origin when the
			// arc is measured off it, at the encounter otherwise.
			const local = (anchorId === null ? eclipticToScene(orbit.center) : [0, 0, 0]) as Vec3;
			ring.line.visible = false;
			this.rings.push({
				arc: ring,
				local,
				radius: kmToScene(orbit.radiusKm),
				world: new Vector3()
			});
		}
	}

	/** What an end's own lines hang off, or null for the path's centre. */
	private anchorOf(path: TrajectoryPath, orbit: EndOrbitPath): string | null {
		return orbit.anchorId === path.centerId ? null : orbit.anchorId;
	}

	/** One line of the overlay — an arc, an end orbit, a hazard band —
	 *  anchor-relative and unplaced. */
	private addLine(
		points: readonly TravelVec3[],
		color: string,
		width: number,
		brightness: number,
		owner: string | null,
		opts: {
			anchorId?: string | null;
			fadeIn?: boolean;
			fadeOut?: boolean;
			renderOrder?: number;
		} = {}
	): DrawnArc | null {
		const count = points.length;
		if (count < 2) return null;
		const local = new Float64Array(count * 3);
		for (let i = 0; i < count; i++) {
			const [x, y, z] = eclipticToScene(points[i]);
			local[i * 3] = x;
			local[i * 3 + 1] = y;
			local[i * 3 + 2] = z;
		}
		const positions = new Float32Array(count * 3);
		// A plan is not a trail: it is equally real along its whole length, so there
		// is no fade from a live head to an old tail. The one exception is an end the
		// crossing has to let go of — see {@link addArcs}.
		const alphas = new Float32Array(count).fill(1);
		const taper = Math.max(1, Math.round(count * FADE_FRACTION));
		for (let i = 0; i < taper; i++) {
			const along = (i + 1) / (taper + 1);
			if (opts.fadeIn) alphas[i] = along;
			if (opts.fadeOut) alphas[count - 1 - i] = along;
		}
		const line = buildFatLineFromThin(
			count,
			positions,
			alphas,
			alphas,
			count,
			color,
			width,
			brightness
		);
		line.frustumCulled = false;
		line.renderOrder = opts.renderOrder ?? PATH_RENDER_ORDER;
		this.parentOf(opts.anchorId ?? null).add(line);
		const arc: DrawnArc = {
			line,
			owner,
			anchorId: opts.anchorId ?? null,
			color,
			brightness,
			width,
			renderOrder: line.renderOrder,
			local,
			positions,
			alphas,
			count
		};
		this.arcs.push(arc);
		return arc;
	}

	/**
	 * Put the craft marker where the clock says the craft is.
	 *
	 * Call before {@link reposition}, which places it. Outside the trip the
	 * marker goes away rather than parking on an end — the craft hasn't left,
	 * or is no longer flying.
	 */
	setClock(jd: number): void {
		const craft = this.craft;
		if (!craft || !this.path) return;
		const at = craftPositionAt(this.path, jd);
		craft.sprite.visible = at !== null;
		if (!at) return;
		craft.local = eclipticToScene(at.r) as Vec3;
		// The craft rides whichever frame the stretch it is on is drawn in, which is
		// the whole point of asking the path rather than the arcs.
		craft.anchorId = at.centerId === this.path.centerId ? null : at.centerId;
	}

	/**
	 * Place the path against the scene as it currently stands. Call on every
	 * clock tick and every focus change.
	 *
	 * `centerScenePos` is the centre body's position this frame; `basis` is
	 * what the scene is drawn relative to, both in scene units. `bodyScenePos`
	 * answers for planet-frame ends, which hang off their own body rather than
	 * the transfer's centre. One whose body has no place is not drawn.
	 */
	reposition(centerScenePos: Vec3, basis: Vec3, bodyScenePos: (id: string) => Vec3 | null): void {
		if (this.center === null) return;
		const dx = centerScenePos[0] - basis[0];
		const dy = centerScenePos[1] - basis[1];
		const dz = centerScenePos[2] - basis[2];
		// One lookup per body rather than per line: both ends of a trip come through
		// here every frame, and each owns several.
		const centre: Vec3 = [dx, dy, dz];
		const offsets = new Map<string, Vec3 | null>();
		for (const [anchorId, parent] of this.anchored) {
			const at = bodyScenePos(anchorId);
			offsets.set(anchorId, toOffset(at, basis));
			parent.visible = at !== null;
		}
		// Null: the body it hangs off has no place, and its group is hidden.
		const offsetOf = (anchorId: string | null): Vec3 | null =>
			anchorId === null ? centre : (offsets.get(anchorId) ?? null);

		for (const arc of this.arcs) {
			const offset = offsetOf(arc.anchorId);
			if (!offset) continue;
			const [ax, ay, az] = offset;
			for (let i = 0; i < arc.count; i++) {
				arc.positions[i * 3] = arc.local[i * 3] + ax;
				arc.positions[i * 3 + 1] = arc.local[i * 3 + 1] + ay;
				arc.positions[i * 3 + 2] = arc.local[i * 3 + 2] + az;
			}
			writeFatTrailVertices(arc.line.geometry, arc.positions, arc.alphas, arc.alphas, arc.count);
		}
		for (const marker of this.markers) {
			const offset = offsetOf(marker.anchorId);
			if (!offset) continue;
			const [ax, ay, az] = offset;
			marker.sprite.position.set(marker.local[0] + ax, marker.local[1] + ay, marker.local[2] + az);
		}
		for (const label of this.labels) {
			const offset = offsetOf(label.anchorId);
			if (!offset) continue;
			const [ax, ay, az] = offset;
			label.object.position.set(label.local[0] + ax, label.local[1] + ay, label.local[2] + az);
		}
		if (this.craft) {
			const { sprite, local, anchorId } = this.craft;
			// The craft changes frame along the trip: it is in no anchor group.
			const offset =
				anchorId === null || this.anchored.has(anchorId)
					? offsetOf(anchorId)
					: toOffset(bodyScenePos(anchorId), basis);
			if (offset)
				sprite.position.set(local[0] + offset[0], local[1] + offset[1], local[2] + offset[2]);
			else sprite.visible = false;
		}
		for (const ring of this.rings) {
			const offset = offsetOf(ring.arc.anchorId);
			if (!offset) continue;
			const [ax, ay, az] = offset;
			ring.world.set(ring.local[0] + ax, ring.local[1] + ay, ring.local[2] + az);
		}
	}

	/**
	 * Hand the line shader the camera the vertices are ultimately drawn
	 * relative to — same contract as trails' per-frame update. Also where end
	 * orbits decide ring-vs-speck this frame, since only the camera answers it.
	 */
	updateCameraOffset(cameraPosition: Vector3): void {
		if (this.arcs.length === 0) return;
		this.offset.set(-cameraPosition.x, -cameraPosition.y, -cameraPosition.z);
		for (const arc of this.arcs) {
			const material = arc.line.material as ShaderMaterial;
			material.uniforms.uCenterOffset.value.copy(this.offset);
		}
		for (const ring of this.rings) {
			const distance = ring.world.distanceTo(cameraPosition);
			ring.arc.line.visible = distance < ring.radius * RING_VISIBLE_RADII;
		}
	}

	setVisible(visible: boolean): void {
		this.group.visible = visible;
	}

	/**
	 * Settle the labels of the trip against each other, and claim the screen
	 * space of the ones that keep their text, so that no other label draws
	 * over them. Call once per frame, before the culls run. With nothing drawn
	 * it gives its space back.
	 *
	 * The trip is what the map is for, so its ends and steps outrank the labels
	 * of bodies and features. End labels come first, then steps. Hazard chips
	 * come last, and give way to the names of bodies too. In one rank the label
	 * nearest to the camera wins. A losing end keeps its ring, a step its dot,
	 * and a chip its marker.
	 *
	 * Labels are projected here, not measured in the DOM: a
	 * `getBoundingClientRect` per label per frame forces a layout.
	 */
	reserveLabelSpace(camera: PerspectiveCamera, screenWidth: number, screenHeight: number): void {
		if (!this.group.visible || this.labels.length === 0) {
			reserveLabelRects(this.rects, 0);
			return;
		}

		// Nearest first, so the label for the place the camera is closest to is the
		// one that keeps its text.
		this.order.length = 0;
		for (const label of this.labels) {
			// A faint end is a ring and nothing else — small enough to sit under
			// anything, so it neither claims space nor competes for it.
			if (label.faint) continue;
			const element = label.object.element;
			// Zero until CSS2D puts the element in the document — a cached zero
			// would hold no space for the rest of the session. Measured only while
			// the label has text, so a dimmed one keeps the width it regains on win.
			if (!label.width && !label.dimmed) {
				label.width = element.offsetWidth;
				label.height = element.offsetHeight;
			}
			if (!label.width) continue;
			if (!projectVisible(this.projected.copy(label.object.position), camera)) continue;
			const x = (this.projected.x * 0.5 + 0.5) * screenWidth;
			const y = (-this.projected.y * 0.5 + 0.5) * screenHeight;
			const distance = label.object.position.distanceTo(camera.position);
			// A step behind a body goes away, dot and all — an end label stays, being
			// what the trajectory is. The occluders are the visibility pass's, which
			// runs after this — a frame stale, sub-pixel at any real camera speed.
			if (label.step) {
				const occluded = isScreenOccluded(
					x,
					y,
					distance,
					label.centreOf ?? '',
					liveScreenOccluders
				);
				this.setStepVisible(label, !occluded);
				if (occluded) continue;
			}
			// An end or a step pulls its halo back over the point, so its box starts
			// a halo radius to the left. A chip starts at its marker.
			this.order.push({
				label,
				left: label.hazard ? x : x - HALO_RADIUS_PX,
				right: label.hazard ? x + HAZARD_CHIP_GAP_PX + label.width : x + label.width,
				y,
				distance
			});
		}
		this.order.sort(
			(a, b) =>
				rank(a.label) - rank(b.label) ||
				(a.label.severityRank ?? 0) - (b.label.severityRank ?? 0) ||
				nearerFirst(a, b)
		);

		// Ends and steps claim their space. Chips come after them in the order and
		// claim none: a chip also gives way to the names of bodies.
		let claimed = 0;
		let count = 0;
		for (const { label, left, right, y } of this.order) {
			const overlaps =
				overlapsAny(this.rects, count, left, right, y, label.height) ||
				(label.hazard === true &&
					overlapsAny(
						acceptedBodyLabelRects.rects,
						acceptedBodyLabelRects.count,
						left,
						right,
						y,
						label.height
					));
			this.setLabelDimmed(label, overlaps);
			if (overlaps) continue;
			let rect = this.rects[count];
			if (!rect) {
				rect = { left: 0, right: 0, y: 0, h: 0 };
				this.rects[count] = rect;
			}
			rect.left = left;
			rect.right = right;
			rect.y = y;
			rect.h = label.height;
			count++;
			if (!label.hazard) claimed = count;
		}
		reserveLabelRects(this.rects, claimed);
	}

	/** A step and its dot, in or out of sight together. Cheap enough to write
	 *  every frame — `visible` is a plain flag on both. */
	private setStepVisible(label: DrawnLabel, visible: boolean): void {
		label.object.visible = visible;
		if (label.sprite) label.sprite.visible = visible;
	}

	/** Down to its ring, or back to its full self. Written only on the change —
	 *  this runs every frame. */
	private setLabelDimmed(label: DrawnLabel, dimmed: boolean): void {
		if (label.dimmed === dimmed) return;
		label.dimmed = dimmed;
		const name = label.hazard ? 'scene-hazard-label--dim' : 'scene-path-label--dim';
		label.object.element.classList.toggle(name, dimmed);
	}

	/** The group for what hangs off `anchorId`: the overlay's own for the
	 *  centre of the path, else one per body, hidden while that body has no place. */
	private parentOf(anchorId: string | null): Group {
		if (anchorId === null) return this.group;
		let parent = this.anchored.get(anchorId);
		if (!parent) {
			parent = new Group();
			this.anchored.set(anchorId, parent);
			this.group.add(parent);
		}
		return parent;
	}

	private clear(): void {
		for (const arc of this.arcs) {
			arc.line.removeFromParent();
			arc.line.geometry.dispose();
			(arc.line.material as ShaderMaterial).dispose();
		}
		for (const marker of [...this.markers, ...(this.craft ? [this.craft] : [])]) {
			marker.sprite.removeFromParent();
			const material = marker.sprite.material as SpriteMaterial;
			material.map?.dispose();
			material.dispose();
		}
		for (const label of this.labels) {
			label.object.removeFromParent();
			// The CSS2D renderer parents the element to its own container, so removing
			// the object is not enough to take the DOM node with it.
			label.object.element.remove();
		}
		for (const parent of this.anchored.values()) this.group.remove(parent);
		this.anchored.clear();
		this.arcs = [];
		this.rings = [];
		this.markers = [];
		this.labels = [];
		this.drawnSteps = [];
		this.craft = null;
		this.path = null;
		this.center = null;
	}

	dispose(): void {
		this.clear();
		this.scene.remove(this.group);
	}
}
