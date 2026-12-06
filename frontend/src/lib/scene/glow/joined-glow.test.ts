import { describe, expect, it } from 'vitest';
import type { LiteGalaxySky } from '#lib/scene/galaxy-lite/lite-sky.ts';
import type { GlowFrame, GlowSky } from './glow-sky';
import { JoinedGlow, LITE_LOAD_PC, LITE_PC, LITE_SNAP, liteShare } from './joined-glow';

/** A glow that notes the frames it is given; `outside` is its drawn share. */
function fake(gain: number | null, outside = 1) {
	const frames: GlowFrame[] = [];
	const beside: boolean[] = [];
	return {
		frames,
		beside,
		outside,
		shared: false,
		modelInView: false,
		skyFromSun: false,
		update: (frame: GlowFrame, adds = false) => {
			frames.push(frame);
			beside.push(adds);
		},
		dotsGain: () => gain,
		busy: () => false,
		dispose: () => {}
	};
}

const frame = (fromCentrePc: number, dtMs = 1_000): GlowFrame =>
	({
		at: [0, 0, 0],
		active: true,
		share: 0.8,
		fromCentrePc,
		point: { px: 1, arrival: 1, light: [1, 1, 1], blurPx2: 1 },
		clouds: 1,
		dtMs
	}) as unknown as GlowFrame;

function joined(volumeGain: number | null, outside = 1) {
	const volume = fake(volumeGain);
	const lite = fake(1, outside);
	const glow = new JoinedGlow(volume as unknown as GlowSky, lite as unknown as LiteGalaxySky);
	return { volume, lite, glow };
}

describe('the volume glow joined to the light Galaxy', () => {
	it('hands the glow over across its distances, without a step', () => {
		expect(liteShare(0)).toBe(0);
		expect(liteShare(LITE_PC[0])).toBe(0);
		expect(liteShare(LITE_PC[1])).toBe(1);
		expect(liteShare((LITE_PC[0] + LITE_PC[1]) / 2)).toBeCloseTo(0.5, 12);
		const step = (LITE_PC[1] - LITE_PC[0]) / 1_000;
		for (let d = LITE_PC[0]; d < LITE_PC[1]; d += step) {
			expect(Math.abs(liteShare(d + step) - liteShare(d))).toBeLessThanOrEqual(LITE_SNAP + 1e-3);
		}
	});

	it('gives one glow alone the share near the ends', () => {
		const near = LITE_PC[0] + 0.05 * (LITE_PC[1] - LITE_PC[0]);
		const far = LITE_PC[1] - 0.05 * (LITE_PC[1] - LITE_PC[0]);
		expect(liteShare(near)).toBe(0);
		expect(liteShare(far)).toBe(1);
	});

	it('splits the share between the two, and gives the point to the light one alone', () => {
		const { volume, lite, glow } = joined(1);
		const mid = (LITE_PC[0] + LITE_PC[1]) / 2;
		glow.update(frame(mid));
		expect(volume.frames[0].share).toBeCloseTo(0.4, 12);
		expect(lite.frames[0].share).toBeCloseTo(0.4, 12);
		expect(volume.frames[0].point).toBeNull();
		expect(lite.frames[0].point).not.toBeNull();
		// Both draw: the light one adds to the volume's, and the volume judges no plan.
		expect(lite.beside[0]).toBe(true);
		expect(volume.shared).toBe(true);
	});

	it('gives the volume glow what the light one does not draw as it fades in', () => {
		const { volume, lite, glow } = joined(1, 0.25);
		glow.update(frame(1e6));
		expect(lite.frames[0].share).toBeCloseTo(0.8, 12);
		expect(volume.frames[0].share).toBeCloseTo(0.8 * 0.75, 12);
		expect(lite.beside[0]).toBe(true);
	});

	it('keeps the volume glow until the light one is in', () => {
		const { volume, glow } = joined(1, 0);
		glow.update(frame(1e6));
		expect(volume.frames[0].share).toBeCloseTo(0.8, 12);
		expect(volume.shared).toBe(false);
		expect(glow.outside).toBe(0);
	});

	it('leaves the volume glow out once the light one draws all', () => {
		const { volume, lite, glow } = joined(1);
		glow.update(frame(1e6));
		expect(volume.frames[0].share).toBe(0);
		expect(lite.beside[0]).toBe(false);
	});

	it('loads the light one only from its distance on', () => {
		const { lite, glow } = joined(1);
		glow.update(frame(LITE_LOAD_PC / 2));
		glow.update(frame(LITE_LOAD_PC));
		expect(lite.frames.map((f) => f.active)).toEqual([false, true]);
	});

	it('draws the light one everywhere where the volume glow cannot', () => {
		const { lite, glow } = joined(null);
		glow.update(frame(8_000));
		expect(lite.frames[0].active).toBe(true);
		expect(lite.frames[0].share).toBeCloseTo(0.8, 12);
		expect(lite.beside[0]).toBe(false);
		expect(glow.dotsGain([0, 0, 0])).toBe(1);
	});
});
