// Run by pack.py through npx, which puts the `.bin` beside its packages on the PATH.
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const packages = process.env.PATH.split(path.delimiter)
	.map((folder) => path.dirname(folder))
	.find((folder) => fs.existsSync(path.join(folder, '@gltf-transform/core')));
const require = createRequire(path.join(packages, 'pack.mjs'));
const load = (name) => import(pathToFileURL(require.resolve(name)).href);

const { NodeIO, getBounds } = await load('@gltf-transform/core');
const { ALL_EXTENSIONS } = await load('@gltf-transform/extensions');
const fn = await load('@gltf-transform/functions');
const { MeshoptEncoder, MeshoptSimplifier } = await load('meshoptimizer');
const draco = require('draco3dgltf');
const sharp = require('sharp');

/** Of the triangles of the trees that stay, and how far the surface can move, in
 *  shares of its size. */
const TREES = { ratio: 0.3, error: 0.0025 };
/** The same for a model, for each level above the finest. */
const MODEL = { ratio: 0.5, error: 0.002 };
const MODEL_TEXTURE = 2048;
const QUALITY = 84;

if (!process.argv[2]) process.exit();
const { raw, out, models } = JSON.parse(process.argv[2]);
await Promise.all([MeshoptEncoder.ready, MeshoptSimplifier.ready]);
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({
	'draco3d.decoder': await draco.createDecoderModule(),
	'meshopt.encoder': MeshoptEncoder
});

async function addModel(document, { file, matrix, up }) {
	const model = await io.read(file);
	const root = model.getRoot();
	for (const animation of root.listAnimations()) animation.dispose();
	for (const extension of root.listExtensionsUsed()) {
		if (extension.extensionName !== 'EXT_texture_webp') extension.dispose();
	}
	await model.transform(fn.dequantize());
	if (up) {
		const side = MODEL_TEXTURE >> up;
		await model.transform(
			fn.weld(),
			fn.simplify({
				simplifier: MeshoptSimplifier,
				ratio: MODEL.ratio ** up,
				error: MODEL.error * 2 ** up
			}),
			fn.textureCompress({ encoder: sharp, targetFormat: 'webp', resize: [side, side] })
		);
	}
	fn.mergeDocuments(document, model);
	const [scene, extra] = document.getRoot().listScenes();
	const node = document.createNode('model').setMatrix(matrix);
	for (const child of extra.listChildren()) node.addChild(child);
	scene.addChild(node);
	extra.dispose();
}

async function pack(name) {
	const document = await io.read(path.join(raw, name));
	const root = document.getRoot();
	const [level, x, y] = name.replace('.glb', '').split(path.sep).map(Number);
	await document.transform(fn.weld());
	const named = (list, wanted) => list.find((item) => item.getName() === wanted);
	const trees = named(root.listMeshes(), 'trees');
	for (const primitive of trees?.listPrimitives() ?? []) {
		// The border meets that of the next tile.
		fn.simplifyPrimitive(primitive, { simplifier: MeshoptSimplifier, ...TREES, lockBorder: true });
	}
	for (const { path: file, matrix, tile } of models) {
		const up = tile[0] - level;
		if (tile[1] >> up === x && tile[2] >> up === y) await addModel(document, { file, matrix, up });
	}
	// Trees and roofs both show the photo: one draw.
	const photo = named(root.listMaterials(), 'photo');
	const leaves = named(root.listMaterials(), 'trees');
	if (leaves && photo) {
		for (const primitive of trees.listPrimitives()) primitive.setMaterial(photo);
	} else leaves?.setName('photo');
	const { min, max } = getBounds(root.listScenes()[0]);
	await document.transform(
		fn.prune({ keepAttributes: true }),
		fn.join({ keepNamed: false }),
		fn.unpartition(),
		fn.textureCompress({ encoder: sharp, targetFormat: 'webp', quality: QUALITY }),
		fn.meshopt({ encoder: MeshoptEncoder, level: 'medium', quantizeTexcoord: 14 }),
		fn.unpartition()
	);
	let triangles = 0;
	for (const node of root.listNodes()) {
		for (const primitive of node.getMesh()?.listPrimitives() ?? []) {
			triangles += primitive.getIndices().getCount() / 3;
		}
	}
	const content = await io.writeBinary(document);
	const file = path.join(out, name);
	fs.mkdirSync(path.dirname(file), { recursive: true });
	fs.writeFileSync(file, content);
	return { triangles, box: [...min, ...max], bytes: content.length };
}

const packed = {};
const names = fs.readdirSync(raw, { recursive: true }).filter((name) => name.endsWith('.glb'));
for (const name of names.sort()) packed[name.replace('.glb', '')] = await pack(name);
for (const { path: file, tile } of models) {
	for (const level of new Set(names.map((name) => parseInt(name)))) {
		const up = tile[0] - level;
		const under = `${level}/${tile[1] >> up}/${tile[2] >> up}`;
		if (!packed[under]) throw new Error(`${file} stands on ${under}, which has no other mesh`);
	}
}
// The packages print to stdout.
fs.writeFileSync(path.join(raw, 'packed.json'), JSON.stringify(packed));
