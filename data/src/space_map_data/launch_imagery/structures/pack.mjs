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
/** Metres that the mount stays behind the mirror, in those of the file. */
const MIRROR_GAP_M = 0.8;
const QUALITY = 84;

if (!process.argv[2]) process.exit();
const { raw, out, models } = JSON.parse(process.argv[2]);
await Promise.all([MeshoptEncoder.ready, MeshoptSimplifier.ready]);
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({
	'draco3d.decoder': await draco.createDecoderModule(),
	'meshopt.encoder': MeshoptEncoder
});

const HALF_TURN = Math.PI / 360;

/** Adds a model to the scene of `document`. One of the same file and pose, which
 *  `added` has, shares its meshes. */
async function addModel(document, { path: file, matrix, up, tip, alone, faceted, added }) {
	const pose = `${file} ${tip} ${alone}`;
	const place = () => document.createNode('model').setMatrix(matrix);
	if (added.has(pose)) {
		const node = place();
		for (const child of added.get(pose).listChildren()) node.addChild(copied(document, child));
		document.getRoot().listScenes()[0].addChild(node);
		return;
	}
	const model = await io.read(file);
	const root = model.getRoot();
	for (const animation of root.listAnimations()) animation.dispose();
	for (const extension of root.listExtensionsUsed()) {
		if (extension.extensionName !== 'EXT_texture_webp') extension.dispose();
	}
	await model.transform(fn.dequantize());
	if (up) {
		const side = MODEL_TEXTURE >> up;
		if (faceted) {
			// Corners with a normal for each face hold every edge in place.
			for (const mesh of root.listMeshes()) {
				for (const primitive of mesh.listPrimitives()) primitive.setAttribute('NORMAL', null);
			}
		}
		await model.transform(
			fn.weld(),
			fn.simplify({
				simplifier: MeshoptSimplifier,
				ratio: MODEL.ratio ** up,
				error: MODEL.error * 2 ** up
			}),
			fn.textureCompress({ encoder: sharp, targetFormat: 'webp', resize: [side, side] })
		);
		if (faceted) await model.transform(fn.unweld(), fn.normals(), fn.weld());
	}
	const dish = root.listNodes().find((item) => item.getName() === 'elevation');
	if (alone) {
		const own = new Set();
		dish.traverse((node) => own.add(node));
		for (const node of root.listNodes()) if (!own.has(node)) node.setMesh(null);
	}
	if (tip) {
		dish.setRotation([Math.sin(tip * HALF_TURN), 0, 0, Math.cos(tip * HALF_TURN)]);
		clearMirror(root, dish);
	}
	fn.mergeDocuments(document, model);
	const [scene, extra] = document.getRoot().listScenes();
	const node = place();
	for (const child of extra.listChildren()) node.addChild(child);
	scene.addChild(node);
	extra.dispose();
	added.set(pose, node);
}

/** Drops the triangles of the mount that reach the mirror of a tipped `dish`: NASA's have
 *  platforms in the way of the lowest poses. */
function clearMirror(root, dish) {
	const own = new Set();
	dish.traverse((node) => own.add(node));
	const [origin, axes] = [dish.getWorldTranslation(), dish.getWorldMatrix()];
	// How far from the axis of the dish a corner is, and how far along it.
	const placed = (node) => {
		const m = node.getWorldMatrix();
		return ([x, y, z]) => {
			const away = [0, 1, 2].map(
				(i) => m[i] * x + m[i + 4] * y + m[i + 8] * z + m[i + 12] - origin[i]
			);
			const [across, along, ahead] = [0, 4, 8].map(
				(i) => axes[i] * away[0] + axes[i + 1] * away[1] + axes[i + 2] * away[2]
			);
			return [Math.hypot(across, ahead), along];
		};
	};
	// The back of the mirror, for each metre from the axis.
	const back = [];
	for (const node of own) {
		if (!node.getMesh() || !node.getName().startsWith('dish')) continue;
		const at = placed(node);
		for (const primitive of node.getMesh().listPrimitives()) {
			const corners = primitive.getAttribute('POSITION');
			for (let i = 0; i < corners.getCount(); i++) {
				const [far, along] = at(corners.getElement(i, []));
				const ring = Math.round(far);
				back[ring] = Math.min(back[ring] ?? Infinity, along);
			}
		}
	}
	for (let ring = 1; ring < back.length; ring++) back[ring] ??= back[ring - 1];
	for (const node of root.listNodes()) {
		if (own.has(node) || !node.getMesh()) continue;
		const at = placed(node);
		for (const primitive of node.getMesh().listPrimitives()) {
			const corners = primitive.getAttribute('POSITION');
			const reaches = Array.from({ length: corners.getCount() }, (_, i) => {
				const [far, along] = at(corners.getElement(i, []));
				return along > back[Math.floor(far)] - MIRROR_GAP_M;
			});
			const indices = primitive.getIndices();
			const kept = [];
			for (let i = 0; i < indices.getCount(); i += 3) {
				const triangle = [0, 1, 2].map((corner) => indices.getScalar(i + corner));
				if (!triangle.some((corner) => reaches[corner])) kept.push(...triangle);
			}
			if (kept.length < indices.getCount()) {
				primitive.setIndices(indices.clone().setArray(new Uint32Array(kept)));
			}
		}
	}
}

/** A node and those under it, with the same meshes. */
function copied(document, node) {
	const copy = document.createNode(node.getName()).setMesh(node.getMesh());
	copy.setMatrix(node.getMatrix());
	for (const child of node.listChildren()) copy.addChild(copied(document, child));
	return copy;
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
	const added = new Map();
	for (const model of models) {
		const [finest, column, row] = model.tile;
		const up = finest - level;
		if (column >> up === x && row >> up === y) await addModel(document, { ...model, up, added });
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
// The packages print to stdout.
fs.writeFileSync(path.join(raw, 'packed.json'), JSON.stringify(packed));
