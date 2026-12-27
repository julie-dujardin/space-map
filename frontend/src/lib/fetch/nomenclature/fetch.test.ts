import { gzipSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import { loadNomenclature } from './fetch';
import { HEADER_SIZE, RECORD_SIZE } from './parse';

function positions(numbers: number[]): Uint8Array {
	const view = new DataView(new ArrayBuffer(HEADER_SIZE + numbers.length * RECORD_SIZE));
	const bytes = new Uint8Array(view.buffer);
	bytes.set(new TextEncoder().encode('SMNF'));
	view.setUint16(4, 1, true);
	view.setUint32(8, numbers.length, true);
	numbers.forEach((n, i) => view.setUint32(HEADER_SIZE + i * RECORD_SIZE, n, true));
	return bytes;
}

/** An export of one body, and the paths that were read from it. */
function files(body: Record<string, Uint8Array | string>) {
	const asked: string[] = [];
	const file = async (path: string) => {
		asked.push(path);
		return path in body ? new Response(gzipSync(body[path])) : null;
	};
	return { asked, file };
}

describe('loadNomenclature', () => {
	it('joins the labels and the slugs by line', async () => {
		const { file } = files({
			'positions/naif-399.bin.gz': positions([0, 7, 0]),
			'labels/fr/naif-399.txt.gz': 'Baïkonour\nSept\nLC1',
			'slugs/naif-399.txt.gz': 'baikonur\n\nbaikonur-lc1'
		});
		const features = await loadNomenclature('naif-399', 'fr', file);
		expect(features.map((f) => [f.featureId, f.name])).toEqual([
			['baikonur', 'Baïkonour'],
			[7, 'Sept'],
			['baikonur-lc1', 'LC1']
		]);
	});

	it('asks for no slugs where every feature has a number', async () => {
		const { file, asked } = files({
			'positions/naif-301.bin.gz': positions([6163]),
			'labels/en/naif-301.txt.gz': 'Tycho'
		});
		const [tycho] = await loadNomenclature('naif-301', 'en', file);
		expect(tycho).toMatchObject({ featureId: 6163, name: 'Tycho' });
		expect(asked).not.toContain('slugs/naif-301.txt.gz');
	});

	it('is empty for a body with no positions', async () => {
		expect(await loadNomenclature('naif-1', 'en', files({}).file)).toEqual([]);
	});
});
