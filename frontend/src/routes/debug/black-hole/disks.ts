/**
 * TEST DATA: disks for the black hole debug page, each with the mass of its
 * hole. The values are of the order of the published ones for the two
 * sources and are not a record of either; no export holds a disk.
 */
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';

export interface DiskFixture {
	label: string;
	/** Mass of the hole, solar masses. */
	mass: number;
	disk: DiskRecord;
}

export const DISK_FIXTURES: Record<string, DiskFixture> = {
	quiescent: {
		label: 'quiescent transient (like A0620-00)',
		mass: 6.6,
		// The disk fills half of the hole's lobe; its gas stops far out, where
		// the hot inner flow starts. Its light is about 40 % of the system's
		// in quiescence.
		disk: {
			state: 'quiescent',
			innerKm: 2e4,
			outerKm: 1.2e6,
			inclination: 51,
			positionAngle: 90,
			nodeSource: null,
			absMag: 8,
			assumed: ['inner_radius', 'position_angle'],
			references: []
		}
	},
	persistent: {
		label: 'persistent source (like Cygnus X-1)',
		mass: 21.2,
		// The light of a thin disk at 2 % of the Eddington rate: about 0.1 %
		// of the supergiant's.
		disk: {
			state: 'bright',
			innerKm: null,
			outerKm: 1.25e6,
			inclination: 27.5,
			positionAngle: 90,
			nodeSource: null,
			absMag: 1,
			assumed: ['outer_radius', 'position_angle', 'abs_mag'],
			references: []
		}
	}
};
