import { Matrix4, Quaternion, Vector3, type PerspectiveCamera } from 'three';
import type { LookOrbitControls } from '#lib/scene/camera/look-controls.ts';
import type { Vec3 } from './math';
import { f64dist, f64lerp, f64slerpArc } from './math';
import type { GroundFlight } from './ground-flight';
import { frameNow } from './frame-time';
import {
	angularDuration,
	spatialDuration,
	FLY_ROT_PACING,
	FLY_TRANS_PACING,
	FOCUS_ROT_PACING
} from './pacing';

/** Initial-state default before the first real animation kicks in. */
export const FOCUS_DURATION_MS = FOCUS_ROT_PACING.refMs;

/** The parts of a move that turn with a body, on its spin axes. */
export interface GroundSpun {
	bodyId: string;
	target: Vec3;
	origin: Vec3 | null;
	aim: Vec3 | null;
	aimPose: Quaternion | null;
	/** The inverse of the body's spin at the start. */
	unspin: Quaternion;
	/** Null for a start that is fixed in space. */
	startPose: Quaternion | null;
}

export interface FocusState {
	focusTruePos: Vec3;
	focusOriginWorld: Vec3;
	focusTargetWorld: Vec3;
	camOriginWorld: Vec3 | null;
	camTargetWorld: Vec3 | null;
	/** Body-relative offset so the renderer can refresh `camTargetWorld` each frame
	 *  to track a moving body. Null when the target is world-fixed. */
	camTargetOffset: Vec3 | null;
	/** Mirrors {@link camTargetOffset} for the arc's start point — without it the
	 *  arc center drifts from the body at high sim speed, ballooning the radius.
	 *  Null when the origin is world-fixed (approach flies from afar). */
	camOriginOffset: Vec3 | null;
	/** The move on the spin axes of the body it goes over, so that it ends on
	 *  its place as the body turns. Null when it does not turn. */
	groundSpun: GroundSpun | null;
	flyQ0: Quaternion | null;
	orbitFly: boolean;
	/** Camera circles the focus center at constant radius: set when re-framing the
	 *  body already in focus, so that the path doesn't cut through it. */
	arcOrbit: boolean;
	/** The camera flies over the ground of the focused body, on this path. */
	flight: GroundFlight | null;
	/** Lock camera world position to `camTargetWorld` (body-tracking) for the
	 *  whole animation instead of easing from `camOriginWorld` — for plain focus
	 *  switches the `focusTruePos` smoothstep alone carries the scene transition. */
	cameraStaysOnBody: boolean;
	/** The orbit pivot, from the focus, when the camera looks away from the
	 *  focused body: at a constellation, say. Null when it looks at the body. */
	aim: Vec3 | null;
	/** The aim is ground the view was turned to over the last focus: it settles
	 *  as the same turn over this one's ground, not as a pivot of its own. */
	aimLooks: boolean;
	/** The orientation that turn settles on, for the pan to end on it. */
	aimPose: Quaternion | null;
	/** An orbit fly started off the pose a look at the body gives: at the sky,
	 *  tilted over its ground or turned off north. The turn back eases in. */
	leavesAim: boolean;
	focusStartTime: number;
	focusDurationMs: number;
}

const _lookAtMatrix = new Matrix4();
const _lookAtEye = new Vector3();
const _lookAtTarget = new Vector3();
const _lookAtQuat = new Quaternion();
const _lookAtQ = new Quaternion();
const _forwardA = new Vector3();
const _forwardB = new Vector3();
const _settleGround = new Vector3();
const _origin = new Vector3();
const _center = new Vector3();
const _end = new Vector3();

/** Whether the camera's pose is off the one a look at the focus, at the
 *  scene origin, gives it: its view runs off the focus, or its up off north. */
function looksAway(camera: PerspectiveCamera): boolean {
	_lookAtMatrix.lookAt(camera.position, _origin, camera.up);
	_lookAtQ.setFromRotationMatrix(_lookAtMatrix);
	// Small-angle form of the turn between them: past about 4e-5 rad.
	return 8 * (1 - Math.abs(_lookAtQ.dot(camera.quaternion))) > 2e-9;
}

/** Compute the orientation a camera at `eye` would have when looking at `target`, without mutating any camera. */
function lookAtQuaternion(eye: Vec3, target: Vec3, up: Vector3): Quaternion {
	_lookAtEye.set(eye[0], eye[1], eye[2]);
	_lookAtTarget.set(target[0], target[1], target[2]);
	_lookAtMatrix.lookAt(_lookAtEye, _lookAtTarget, up);
	return _lookAtQuat.setFromRotationMatrix(_lookAtMatrix).clone();
}

/**
 * Advance the focus/fly animation by one frame.
 * Mutates `state`, `camera`, and `controls` in place.
 * Returns whether OrbitControls has settled (no damping movement).
 */
export function stepFocusAnimation(
	state: FocusState,
	camera: PerspectiveCamera,
	controls: LookOrbitControls,
	repositionAll: () => void,
	rebuildPointCloudBasis: () => void
): boolean {
	const elapsed = frameNow() - state.focusStartTime;
	// A zero duration (reduced-motion snap) settles on the first frame.
	const t = state.focusDurationMs > 0 ? Math.min(elapsed / state.focusDurationMs, 1) : 1;
	const isAnimating = t < 1;
	const isFlying = !!(state.camOriginWorld && state.camTargetWorld && state.flyQ0);

	if (isAnimating && isFlying) {
		const s = t * t * (3 - 2 * t); // smoothstep
		// Lerp focus position in Float64
		state.focusTruePos = f64lerp(state.focusOriginWorld, state.focusTargetWorld, s);
		repositionAll();
		if (state.flight) {
			state.flight.pose(t, camera.position, camera.quaternion);
			camera.position.add(
				_center.set(
					state.focusTargetWorld[0] - state.focusTruePos[0],
					state.focusTargetWorld[1] - state.focusTruePos[1],
					state.focusTargetWorld[2] - state.focusTruePos[2]
				)
			);
		} else if (state.orbitFly) {
			const focusChanging =
				state.focusOriginWorld[0] !== state.focusTargetWorld[0] ||
				state.focusOriginWorld[1] !== state.focusTargetWorld[1] ||
				state.focusOriginWorld[2] !== state.focusTargetWorld[2];
			let camWorld: Vec3;
			if (state.arcOrbit) {
				// Re-framing the already-focused body: sweep around its center at
				// constant radius so the path can't cut a chord through the planet.
				// (focusChanging is polluted true here by per-frame body motion, so
				// gate on the explicit flag, not on it.)
				camWorld = f64slerpArc(
					state.camOriginWorld!,
					state.camTargetWorld!,
					state.focusTargetWorld,
					s
				);
			} else {
				// Approaching from afar: ease position in so the rotation reads first.
				const sCam = focusChanging ? t * t * t : s;
				camWorld = f64lerp(state.camOriginWorld!, state.camTargetWorld!, sCam);
			}
			camera.position.set(
				camWorld[0] - state.focusTruePos[0],
				camWorld[1] - state.focusTruePos[1],
				camWorld[2] - state.focusTruePos[2]
			);
			if ((focusChanging && !state.arcOrbit) || state.leavesAim) {
				// Approaching a new body: slerp from the start orientation straight to a
				// per-frame lookAt at the body's CURRENT position. The turn still reads
				// in first (position eases slower, above), but it tracks the body even
				// when it travels far under time-warp and always ends centered.
				camera.lookAt(
					state.focusTargetWorld[0] - state.focusTruePos[0],
					state.focusTargetWorld[1] - state.focusTruePos[1],
					state.focusTargetWorld[2] - state.focusTruePos[2]
				);
				_lookAtQ.copy(camera.quaternion);
				camera.quaternion.slerpQuaternions(state.flyQ0!, _lookAtQ, s);
			} else {
				// Orbiting in place: pure lookAt keeps the body centered throughout.
				camera.lookAt(
					state.focusTargetWorld[0] - state.focusTruePos[0],
					state.focusTargetWorld[1] - state.focusTruePos[1],
					state.focusTargetWorld[2] - state.focusTruePos[2]
				);
			}
		} else {
			let camWorld: Vec3;
			if (state.cameraStaysOnBody) {
				camWorld = state.camTargetWorld!;
			} else {
				// Camera world position eases in so rotation is visible first. A rise
				// to look on at ground goes with its turn.
				const sCam = state.aimPose ? s : t * t * t;
				camWorld = f64lerp(state.camOriginWorld!, state.camTargetWorld!, sCam);
			}
			// Slerp toward a lookAt recomputed each frame from the actual camera
			// world position; freezing the source would drift the body off-centre
			// when the camera is body-tracking.
			const lookAt: Vec3 = state.aim
				? [
						state.focusTargetWorld[0] + state.aim[0],
						state.focusTargetWorld[1] + state.aim[1],
						state.focusTargetWorld[2] + state.aim[2]
					]
				: state.focusTargetWorld;
			const lookAtQ = state.aimPose ?? lookAtQuaternion(camWorld, lookAt, camera.up);
			camera.quaternion.slerpQuaternions(state.flyQ0!, lookAtQ, s);
			camera.position.set(
				camWorld[0] - state.focusTruePos[0],
				camWorld[1] - state.focusTruePos[1],
				camWorld[2] - state.focusTruePos[2]
			);
		}
		// Skip controls.update() — we're driving the camera directly
		return false;
	}

	// Animation complete or not flying — settle to target
	if (
		state.focusTruePos[0] !== state.focusTargetWorld[0] ||
		state.focusTruePos[1] !== state.focusTargetWorld[1] ||
		state.focusTruePos[2] !== state.focusTargetWorld[2]
	) {
		state.focusTruePos = [...state.focusTargetWorld];
		repositionAll();
		// Rebuild point cloud vertex buffers relative to new focus
		rebuildPointCloudBasis();
	}
	const looksOn = state.aim !== null && state.aimLooks;
	if (state.aim && !looksOn) controls.target.set(state.aim[0], state.aim[1], state.aim[2]);
	else controls.target.set(0, 0, 0);
	if (state.camTargetWorld) {
		if (state.flight) state.flight.pose(1, _end, camera.quaternion);
		else {
			_end.set(
				state.camTargetWorld[0] - state.focusTruePos[0],
				state.camTargetWorld[1] - state.focusTruePos[1],
				state.camTargetWorld[2] - state.focusTruePos[2]
			);
		}
		camera.position.copy(_end);
		// Flush stale OrbitControls damping delta accumulated during the fly
		controls.enableDamping = false;
		controls.update();
		controls.enableDamping = true;
		camera.position.copy(_end);
		state.camOriginWorld = null;
		state.camTargetWorld = null;
		state.camTargetOffset = null;
		state.camOriginOffset = null;
		state.groundSpun = null;
		state.flight = null;
		state.flyQ0 = null;
		state.orbitFly = false;
		state.arcOrbit = false;
		state.leavesAim = false;
		state.cameraStaysOnBody = false;
		if (looksOn) {
			const [x, y, z] = state.aim!;
			state.aim = null;
			state.aimLooks = false;
			state.aimPose = null;
			controls.lookToward(_settleGround.set(x, y, z));
		}
	}
	return !controls.update();
}

const _unspin = new Quaternion();
const _spun = new Vector3();

/** Have the move just prepared turn with the ground of `bodyId`, whose spin is
 *  `spin` at its start. */
export function spinWithGround(state: FocusState, bodyId: string, spin: Quaternion): void {
	if (!state.camTargetOffset) return;
	_unspin.copy(spin).invert();
	const unspun = (v: Vec3 | null): Vec3 | null =>
		v &&
		_spun
			.set(...v)
			.applyQuaternion(_unspin)
			.toArray();
	state.groundSpun = {
		bodyId,
		target: unspun(state.camTargetOffset)!,
		origin: unspun(state.camOriginOffset),
		aim: unspun(state.aim),
		unspin: _unspin.clone(),
		aimPose: state.aimPose && _unspin.clone().multiply(state.aimPose),
		startPose:
			state.flyQ0 && (state.cameraStaysOnBody || state.camOriginOffset)
				? _unspin.clone().multiply(state.flyQ0)
				: null
	};
}

/** Turn a move prepared by {@link spinWithGround} to the body's spin now. */
export function turnWithGround(state: FocusState, spin: Quaternion): void {
	const spun = state.groundSpun;
	if (!spun) return;
	const turned = (v: Vec3): Vec3 =>
		_spun
			.set(...v)
			.applyQuaternion(spin)
			.toArray();
	state.camTargetOffset = turned(spun.target);
	if (spun.origin) state.camOriginOffset = turned(spun.origin);
	if (spun.aim) state.aim = turned(spun.aim);
	if (spun.aimPose) state.aimPose?.multiplyQuaternions(spin, spun.aimPose);
	state.flight?.turn.multiplyQuaternions(spin, spun.unspin);
	if (spun.startPose) state.flyQ0?.multiplyQuaternions(spin, spun.startPose);
}

/** Compute focus animation state for transitioning to a new body.
 *  `reducedMotion` snaps any transition that translates the scene origin or the
 *  camera (the parallax motion) to instant; a pure in-place rotation — origin
 *  unchanged, no camPos — keeps its short pan, which has no depth motion. */
export function prepareFocusTarget(
	state: FocusState,
	bodyPosition: Vec3,
	camera: PerspectiveCamera,
	cameraTruePos: Vec3,
	camPos?: Vec3,
	reducedMotion = false
): void {
	state.focusOriginWorld = [...state.focusTruePos];
	state.focusTargetWorld = [...bodyPosition];
	state.focusStartTime = frameNow();
	state.aim = null;
	state.aimLooks = false;
	state.aimPose = null;
	state.leavesAim = false;
	// Arc-orbit is only for re-framing the already-focused body; a new-body focus
	// (incl. the orbitFly approach set by the controller) must use the linear path.
	state.arcOrbit = false;
	// Approach flies leave from a fixed world point; only arc-orbit tracks the origin.
	state.camOriginOffset = null;
	state.groundSpun = null;
	state.flight = null;

	if (camPos) {
		state.camOriginWorld = cameraTruePos;
		state.camTargetWorld = [...camPos];
		// Body-relative offset so camTargetWorld can be refreshed each frame as the
		// body moves, keeping the fly destination locked to the moving body.
		state.camTargetOffset = [
			camPos[0] - bodyPosition[0],
			camPos[1] - bodyPosition[1],
			camPos[2] - bodyPosition[2]
		];
		state.cameraStaysOnBody = false;
		state.flyQ0 = camera.quaternion.clone();
		// End orientation (camera at camPos, looking at the body) — computed only to
		// pace the fly; the actual turn is driven by the per-frame lookAt in
		// stepFocusAnimation, so this is never stored or replayed.
		const endLook = lookAtQuaternion(
			[
				camPos[0] - state.focusTruePos[0],
				camPos[1] - state.focusTruePos[1],
				camPos[2] - state.focusTruePos[2]
			],
			[
				bodyPosition[0] - state.focusTruePos[0],
				bodyPosition[1] - state.focusTruePos[1],
				bodyPosition[2] - state.focusTruePos[2]
			],
			camera.up
		);
		// Pace by whichever of {linear travel, rotation} is larger — a small move
		// with a big turn shouldn't snap; a big move with a small turn shouldn't drag.
		const dist = f64dist(cameraTruePos, camPos);
		const angle = state.flyQ0.angleTo(endLook);
		state.focusDurationMs = Math.max(
			spatialDuration(dist, FLY_TRANS_PACING),
			angularDuration(angle, FLY_ROT_PACING)
		);
	} else {
		// Camera tracks the new body via camTargetOffset so small systems with
		// large solar velocity (asteroids at fast time) don't slip away during
		// the rotation.
		state.camOriginWorld = cameraTruePos;
		state.camTargetWorld = [...cameraTruePos];
		state.camTargetOffset = [
			cameraTruePos[0] - bodyPosition[0],
			cameraTruePos[1] - bodyPosition[1],
			cameraTruePos[2] - bodyPosition[2]
		];
		state.cameraStaysOnBody = true;
		state.flyQ0 = camera.quaternion.clone();
		// Pace by the angle from current camera forward to the new body direction —
		// that's what the per-frame lookAt slerp is actually sweeping through.
		_forwardA.set(0, 0, -1).applyQuaternion(state.flyQ0);
		_forwardB
			.set(
				bodyPosition[0] - cameraTruePos[0],
				bodyPosition[1] - cameraTruePos[1],
				bodyPosition[2] - cameraTruePos[2]
			)
			.normalize();
		const angle = _forwardA.angleTo(_forwardB);
		state.focusDurationMs = angularDuration(angle, FOCUS_ROT_PACING);
	}

	if (reducedMotion) {
		const originMoved =
			state.focusOriginWorld[0] !== state.focusTargetWorld[0] ||
			state.focusOriginWorld[1] !== state.focusTargetWorld[1] ||
			state.focusOriginWorld[2] !== state.focusTargetWorld[2];
		if (camPos || originMoved) state.focusDurationMs = 0;
	}
}

/** Turn the camera to `aim`, a pivot given from the focus, from where it
 *  stands. The focus stays: the camera still follows its body. */
export function prepareAim(
	state: FocusState,
	aim: Vec3,
	camera: PerspectiveCamera,
	cameraTruePos: Vec3,
	instant: boolean
): void {
	prepareFocusTarget(state, [...state.focusTargetWorld], camera, cameraTruePos);
	state.aim = aim;
	_forwardA.set(0, 0, -1).applyQuaternion(camera.quaternion);
	_forwardB
		.set(
			state.focusTruePos[0] + aim[0] - cameraTruePos[0],
			state.focusTruePos[1] + aim[1] - cameraTruePos[1],
			state.focusTruePos[2] + aim[2] - cameraTruePos[2]
		)
		.normalize();
	state.focusDurationMs = instant
		? 0
		: angularDuration(_forwardA.angleTo(_forwardB), FOCUS_ROT_PACING);
}

/** Start a fly-to animation around the current focus body (orbit), keeping it centered. */
export function prepareFlyToCamera(
	state: FocusState,
	camera: PerspectiveCamera,
	cameraTruePos: Vec3,
	camPos: Vec3,
	reducedMotion = false
): void {
	state.camOriginWorld = cameraTruePos;
	state.camTargetWorld = [...camPos];
	// Body-relative offsets (focusTruePos == focused body position at this point)
	// so BOTH arc endpoints follow the body during the orbit fly. Tracking the
	// origin too keeps the arc center (the body) at a constant distance from both
	// ends, so the body stays framed even when it travels far at high sim speed.
	state.camTargetOffset = [
		camPos[0] - state.focusTruePos[0],
		camPos[1] - state.focusTruePos[1],
		camPos[2] - state.focusTruePos[2]
	];
	state.camOriginOffset = [
		cameraTruePos[0] - state.focusTruePos[0],
		cameraTruePos[1] - state.focusTruePos[1],
		cameraTruePos[2] - state.focusTruePos[2]
	];
	state.focusOriginWorld = [...state.focusTruePos];
	state.focusTargetWorld = [...state.focusTruePos];
	state.focusStartTime = frameNow();
	state.groundSpun = null;
	state.flight = null;
	state.leavesAim = state.aim !== null || looksAway(camera);
	state.aim = null;
	state.aimLooks = false;
	state.aimPose = null;
	state.orbitFly = true;
	state.arcOrbit = true;
	state.cameraStaysOnBody = false;
	// flyQ0 is the isFlying sentinel; the arc drives orientation via per-frame lookAt.
	state.flyQ0 = camera.quaternion.clone();
	// Pace by translation distance or by the angular sweep around the focus
	// (the camera lookAt re-targets each frame, so this is how much it'll rotate).
	const dist = f64dist(cameraTruePos, camPos);
	if (state.leavesAim) _forwardA.set(0, 0, -1).applyQuaternion(state.flyQ0);
	else {
		_forwardA
			.set(
				state.focusTruePos[0] - cameraTruePos[0],
				state.focusTruePos[1] - cameraTruePos[1],
				state.focusTruePos[2] - cameraTruePos[2]
			)
			.normalize();
	}
	_forwardB
		.set(
			state.focusTruePos[0] - camPos[0],
			state.focusTruePos[1] - camPos[1],
			state.focusTruePos[2] - camPos[2]
		)
		.normalize();
	const angle = _forwardA.angleTo(_forwardB);
	state.focusDurationMs = Math.max(
		spatialDuration(dist, FLY_TRANS_PACING),
		angularDuration(angle, FLY_ROT_PACING)
	);
	if (reducedMotion) state.focusDurationMs = 0;
}
