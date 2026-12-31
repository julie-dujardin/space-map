import { MathUtils, Matrix4, Quaternion, Vector3 } from 'three';
import { angularDuration, FLY_ROT_PACING } from './pacing';

/** A view of a body's ground, from the body's centre. */
export interface GroundView {
	/** The point at the centre of the view. */
	ground: Vector3;
	/** Distance from that point to the camera. */
	range: number;
	/** Angle of the camera off the vertical there, in radians. */
	tilt: number;
	/** Unit direction, level over the point, that the tilt leans the camera to. */
	back: Vector3;
}

/** Zoom against travel in the path of van Wijk and Nuij, "Smooth and efficient
 *  zooming and panning" (2003): their test subjects preferred about this. */
const RHO = Math.SQRT2;

/** Milliseconds per unit of that path, which is what the eye sees move. */
const MS_PER_UNIT = 280;
const MAX_MS = 4500;

/** Share of the flight in which a view that starts off its ground turns to it. */
const TURN_SHARE = 0.4;

/** Travel, as a share of the range, under which a flight only zooms. */
const ZOOM_ONLY = 1e-6;

const _n = new Vector3();
const _b = new Vector3();
const _right = new Vector3();
const _back = new Vector3();
const _basis = new Matrix4();
const _err = new Quaternion();

/** Heading of the level direction `back` over the unit `n`, as `LookAngles`
 *  has it. Null over a pole, where `north` gives none. */
export function headingOver(n: Vector3, back: Vector3, north: Readonly<Vector3>): number | null {
	const south = _right.copy(n).multiplyScalar(north.dot(n)).sub(north);
	if (south.lengthSq() < 1e-6) return null;
	return Math.atan2(_back.crossVectors(south, back).dot(n), south.dot(back));
}

/**
 * A flight from one view of a body's ground to another, along the great circle
 * between them. It climbs with the distance to go, so that the ground passes
 * at an even speed on the screen.
 */
export class GroundFlight {
	readonly durationMs: number;
	/** How far the body has turned since the start. */
	readonly turn = new Quaternion();
	/** The end keeps the compass heading of the start. */
	readonly to: GroundView;
	private readonly n0: Vector3;
	private readonly axis: Vector3;
	private readonly angle: number;
	private readonly travel: number;
	/** Roll about the vertical that gives the end its heading. */
	private readonly roll: number;
	private readonly r0: number;
	private readonly length: number;
	/** Turn from the first view of the path to the camera's own. */
	private readonly startError = new Quaternion();

	constructor(
		private readonly from: GroundView,
		to: Omit<GroundView, 'back'>,
		startPose: Quaternion,
		north: Readonly<Vector3>,
		/** Steepest tilt at a height over the ground, in radii of it. */
		private readonly tiltLimit: (height: number) => number,
		/** Distance from the body's centre to the end's ground as it is known now:
		 *  it refines as the camera nears it. */
		private readonly endRadius: () => number | null = () => null
	) {
		this.n0 = from.ground.clone().normalize();
		const n1 = to.ground.clone().normalize();
		this.axis = new Vector3().crossVectors(this.n0, n1);
		const sin = this.axis.length();
		this.angle = Math.atan2(sin, this.n0.dot(n1));
		// To the antipode every way is as short: the one the view faces.
		if (sin > 1e-12) this.axis.divideScalar(sin);
		else this.axis.crossVectors(from.back, this.n0).normalize();

		const back = from.back.clone().applyAxisAngle(this.axis, this.angle);
		const start = headingOver(this.n0, from.back, north);
		const end = headingOver(n1, back, north);
		this.roll =
			start === null || end === null
				? 0
				: MathUtils.euclideanModulo(start - end + Math.PI, 2 * Math.PI) - Math.PI;
		this.to = { ...to, back: back.applyAxisAngle(n1, this.roll) };

		const w0 = from.range;
		const w1 = to.range;
		const d = this.angle * Math.max(from.ground.length(), to.ground.length());
		this.travel = d > ZOOM_ONLY * Math.min(w0, w1) ? d : 0;
		if (this.travel > 0) {
			const grow = w1 * w1 - w0 * w0;
			const reach = RHO ** 4 * d * d;
			this.r0 = -Math.asinh((grow + reach) / (2 * w0 * RHO * RHO * d));
			const r1 = -Math.asinh((grow - reach) / (2 * w1 * RHO * RHO * d));
			this.length = (r1 - this.r0) / RHO;
		} else {
			this.r0 = 0;
			this.length = Math.abs(Math.log(w1 / w0)) / RHO;
		}
		this.durationMs = Math.max(
			Math.min(this.length * MS_PER_UNIT, MAX_MS),
			angularDuration(this.angle, FLY_ROT_PACING)
		);

		const first = new Quaternion();
		this.pose(0, new Vector3(), first);
		this.startError.copy(startPose).multiply(first.invert());
	}

	/** Range, and share of the travel done, at the share `s` of the path. */
	private pathAt(s: number): { range: number; done: number } {
		const w0 = this.from.range;
		if (this.travel === 0) return { range: w0 * (this.to.range / w0) ** s, done: s };
		const at = RHO * s * this.length + this.r0;
		const cosh0 = Math.cosh(this.r0);
		const u = (w0 / (RHO * RHO)) * (cosh0 * Math.tanh(at) - Math.sinh(this.r0));
		return {
			range: (w0 * cosh0) / Math.cosh(at),
			done: MathUtils.clamp(u / this.travel, 0, 1)
		};
	}

	/** The camera at the share `t` of the duration, from the body's centre. */
	pose(t: number, position: Vector3, quaternion: Quaternion): void {
		const { from, to } = this;
		const refined = this.endRadius();
		if (refined !== null) to.ground.setLength(refined);
		const { range, done } = this.pathAt(MathUtils.smoothstep(t, 0, 1));
		const n = _n.copy(this.n0).applyAxisAngle(this.axis, this.angle * done);
		const b = _b
			.copy(from.back)
			.applyAxisAngle(this.axis, this.angle * done)
			.applyAxisAngle(n, this.roll * done);
		const radius = MathUtils.lerp(from.ground.length(), to.ground.length(), done);
		const tilt = Math.min(MathUtils.lerp(from.tilt, to.tilt, done), this.tiltLimit(range / radius));
		_back.copy(n).multiplyScalar(Math.cos(tilt)).addScaledVector(b, Math.sin(tilt));
		_right.crossVectors(n, b).normalize();
		_basis.makeBasis(_right, b.crossVectors(_back, _right), _back);
		position.copy(n).multiplyScalar(radius).addScaledVector(_back, range);
		quaternion.setFromRotationMatrix(_basis);
		if (t < TURN_SHARE) {
			_err.identity().slerp(this.startError, 1 - MathUtils.smoothstep(t, 0, TURN_SHARE));
			quaternion.premultiply(_err);
		}
		position.applyQuaternion(this.turn);
		quaternion.premultiply(this.turn);
	}
}
