/**
 * The Milky Way on the tiers that hold the volume glow: the volume glow
 * (`glow-sky.ts`) about the Sun and in the disc, the light Galaxy
 * (`galaxy-lite/`) from outside. Both march one model with one look, so the
 * light one takes the glow's share across LITE_PC from the Galactic centre
 * without a step. Its maps load from LITE_LOAD_PC on. The volume glow draws
 * what the light one does not, so it holds the glow while the maps load and
 * as they fade in. Where the volume glow cannot draw, the light one draws
 * everywhere, as on the low tier.
 */

import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { LiteGalaxySky } from '#lib/scene/galaxy-lite/lite-sky.ts';
import type { CloudTextures } from './cloud-maps';
import type { GlowFrame, GlowSky } from './glow-sky';
import type { MilkyWayGlow, NebulaGlow } from './milky-way';
import type { Bands, GaussianSet } from './regions';
import type { ShapeDraw } from '#lib/scene/nebulae/shapes.ts';

/** Distances (pc) from the Galactic centre over which the light Galaxy
 *  takes the glow's share from the volume glow. Outside the disc it draws
 *  0.7 of the volume glow's light (it has no diffuse emission and lifts its
 *  dust), so the change spreads over the range. Past it, the volume glow's
 *  march costs ten times the light one's and shows no more. */
export const LITE_PC: [number, number] = [30_000, 60_000];
/** Distance (pc) from the Galactic centre from which its maps load. */
export const LITE_LOAD_PC = 20_000;
/** A share this near 0 or 1 is 0 or 1, so that one glow alone marches near
 *  the ends of LITE_PC. */
export const LITE_SNAP = 0.02;

/** Share (0 to 1) of the light Galaxy, `fromCentrePc` from the Galactic centre. */
export function liteShare(fromCentrePc: number): number {
	const t = Math.min(Math.max((fromCentrePc - LITE_PC[0]) / (LITE_PC[1] - LITE_PC[0]), 0), 1);
	const share = t * t * (3 - 2 * t);
	return share < LITE_SNAP ? 0 : share > 1 - LITE_SNAP ? 1 : share;
}

export class JoinedGlow implements MilkyWayGlow {
	constructor(
		readonly volume: GlowSky,
		readonly lite: LiteGalaxySky
	) {}

	/** The lite Galaxy's share of the light in the last update. */
	private liteShare = 0;

	update(frame: GlowFrame): void {
		const alone = this.volume.dotsGain(frame.at) === null;
		const wanted = alone ? 1 : liteShare(frame.fromCentrePc);
		this.lite.update(
			{
				...frame,
				active: frame.active && (alone || frame.fromCentrePc >= LITE_LOAD_PC),
				share: frame.share * wanted
			},
			!alone && wanted * this.lite.outside < 1
		);
		const lite = wanted * this.lite.outside;
		this.liteShare = lite;
		this.volume.shared = lite > 0;
		this.volume.update({ ...frame, share: frame.share * (1 - lite), point: null });
	}

	/** A black hole lenses the glow that carries most of the light. */
	lensed(past: number): DrawnSky | null {
		return this.liteShare > 0.5 ? this.lite.lensed() : this.volume.lensed(past);
	}

	/** The volume glow draws the nebulae; the light one has none. */
	setNebulae(sprites: { set: GaussianSet; bands: Bands | null } | null): void {
		this.volume.setNebulae(sprites);
	}

	setShapes(draws: readonly ShapeDraw[]): void {
		this.volume.setShapes(draws);
	}

	nebulaGlow(): NebulaGlow | null {
		return this.volume.nebulaGlow();
	}

	get outside(): number {
		return this.lite.outside;
	}

	dotsGain(at: Vec3): number | null {
		return this.volume.dotsGain(at) ?? this.lite.dotsGain(at);
	}

	get modelInView(): boolean {
		return this.volume.modelInView || this.lite.modelInView;
	}

	get cloudDust(): CloudTextures | null {
		return this.volume.cloudDust ?? this.lite.cloudDust;
	}

	get skyFromSun(): boolean {
		return this.volume.skyFromSun || this.lite.skyFromSun;
	}

	busy(): boolean {
		return this.volume.busy() || this.lite.busy();
	}

	dispose(): void {
		this.volume.dispose();
		this.lite.dispose();
	}
}
