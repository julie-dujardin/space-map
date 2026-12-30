/** `cloudTent`: four bilinear taps half a march texel out, a tent over the march's jitter. */
export const TENT_GLSL = /* glsl */ `
vec4 cloudTent( sampler2D map, vec2 uv, vec2 texel ) {
	vec2 h = 0.5 * texel;
	return 0.25 * (
		texture2D( map, uv + vec2( - h.x, - h.y ) ) + texture2D( map, uv + vec2( h.x, - h.y ) ) +
		texture2D( map, uv + vec2( - h.x, h.y ) ) + texture2D( map, uv + vec2( h.x, h.y ) )
	);
}
`;
