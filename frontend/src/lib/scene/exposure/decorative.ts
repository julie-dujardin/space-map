import {
	AdditiveBlending,
	CustomBlending,
	NoBlending,
	NormalBlending,
	OneFactor,
	OneMinusSrcAlphaFactor,
	SrcAlphaFactor,
	ZeroFactor,
	type Material
} from 'three';

/**
 * Make `material` take the meter's weight from the pixels it covers. Its
 * colour blends as before. The alpha of the scene target goes to 0 where the
 * material is opaque, and the meter counts a pixel by its alpha. A decorative
 * thing draws at the display level, which the meter would read as luminance.
 * Call it after the material's `blending` and `transparent` are final.
 */
export function keepOutOfMeter(material: Material): void {
	const { blending } = material;
	if (blending === NoBlending || (blending === NormalBlending && !material.transparent)) {
		material.blendSrc = OneFactor;
		material.blendDst = ZeroFactor;
	} else if (blending === NormalBlending) {
		material.blendSrc = SrcAlphaFactor;
		material.blendDst = OneMinusSrcAlphaFactor;
	} else if (blending === AdditiveBlending) {
		material.blendSrc = SrcAlphaFactor;
		material.blendDst = OneFactor;
	} else if (blending !== CustomBlending) {
		throw new Error(`keepOutOfMeter: blending ${blending} has no custom form here`);
	}
	material.blending = CustomBlending;
	material.blendSrcAlpha = ZeroFactor;
	material.blendDstAlpha = OneMinusSrcAlphaFactor;
}
