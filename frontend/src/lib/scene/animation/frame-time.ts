/**
 * The time the scene animates by: flights, fades and the frame step. It is
 * the page's clock, except while a recording steps the frames itself, so that
 * a frame that took seconds to draw still moves the picture on by one frame.
 */

let stepped: number | null = null;

export function frameNow(): number {
	return stepped ?? performance.now();
}

/** Run the scene's animations on a clock that moves only by {@link advanceFrameTime}. */
export function holdFrameTime(): void {
	stepped ??= performance.now();
}

export function advanceFrameTime(ms: number): void {
	if (stepped === null) throw new Error('frame time is not held');
	stepped += ms;
}
