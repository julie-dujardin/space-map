import type { OrbitalElements, PositionedBody, Unplaced } from '#lib/types/objects.ts';

type Vec3 = [number, number, number];
type Writable = { -readonly [K in keyof PositionedBody]: PositionedBody[K] };

/** The scene origin. Only the Solar System barycentre is there. Frozen: a
 *  write to it throws. */
export const SSB_POSITION = Object.freeze([0, 0, 0]) as unknown as Vec3;

/** Put `body` at a place. A non-finite place is no place. */
export function setPlaced(body: PositionedBody, x: number, y: number, z: number): Vec3 | null {
	if (!Number.isFinite(x + y + z)) return setUnplaced(body, 'failed');
	const b = body as Writable;
	const p = (b.position ??= [0, 0, 0]);
	p[0] = x;
	p[1] = y;
	p[2] = z;
	b.unplaced = undefined;
	return p;
}

/** Take the place of `body` away, with the reason. */
export function setUnplaced(body: PositionedBody, why: Unplaced): null {
	const b = body as Writable;
	b.position = null;
	b.orbitCenter = b.orbitCenterId === undefined ? undefined : null;
	b.unplaced = why;
	return null;
}

/** Record where the orbit centre of `body` is. `null`: that body has no place. */
export function setOrbitCenter(body: PositionedBody, center: Readonly<Vec3> | null): void {
	const b = body as Writable;
	if (!center) {
		b.orbitCenter = null;
		return;
	}
	const c = (b.orbitCenter ??= [0, 0, 0]);
	c[0] = center[0];
	c[1] = center[1];
	c[2] = center[2];
}

/** The elements of a star on no orbit. */
const NO_ORBIT: OrbitalElements = { a: 0, e: 0, i: 0, om: 0, w: 0, ma: 0, n: 0, epoch: 0 };

/** Put a star on a drawn orbit about the body `parentId`. A primary with no
 *  mass ratio stays on the barycentre, and has no line. */
export function putOnOrbit(
	body: PositionedBody,
	parentId: string,
	elements: OrbitalElements
): void {
	Object.assign(body.data, elements, { parentId });
	body.orbitElements = elements.a > 0 ? body.data : undefined;
	body.orbitCenterId = elements.a > 0 ? parentId : undefined;
}

/** Take a star off its drawn orbit. A line that stays built has nowhere to draw. */
export function takeOffOrbit(body: PositionedBody): void {
	Object.assign(body.data, NO_ORBIT, { parentId: '' });
	body.orbitElements = undefined;
	body.orbitCenterId = undefined;
	setOrbitCenter(body, null);
}

/** Record where the bright end of the trail is. */
export function setTrailAnchor(body: PositionedBody, at: Readonly<Vec3>): void {
	const a = (body.trailAnchor ??= [0, 0, 0]);
	a[0] = at[0];
	a[1] = at[1];
	a[2] = at[2];
}
