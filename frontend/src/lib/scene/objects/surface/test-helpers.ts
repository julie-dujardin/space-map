/**
 * Runs scalar GLSL as JS, for tests of the GLSL twins of the cloud's
 * functions: declarations, `#define`s, swizzles of one component, and the
 * builtins below. No loops, arrays or vector arithmetic.
 */
export function runGlsl(glsl: string): Record<string, (...args: unknown[]) => unknown> {
	const names = [...glsl.matchAll(/^\w+ (\w+)\(/gm)].map((m) => m[1]);
	const js = glsl
		.replace(/^#define (\w+) (.+)$/gm, 'const $1 = $2;')
		.replace(/^\w+ (\w+)\(([^)]*)\)/gm, (_, name: string, args: string) => {
			const params = args
				.split(',')
				.map((a) => a.trim().split(/\s+/).pop())
				.join(', ');
			return `function ${name}(${params})`;
		})
		.replace(/\b(?:float|vec2|vec3|vec4|int) (\w+) =/g, 'let $1 =')
		.replace(/\.[xr]\b/g, '[0]')
		.replace(/\.[yg]\b/g, '[1]')
		.replace(/\.[zb]\b/g, '[2]')
		.replace(/\.[wa]\b/g, '[3]');
	const clamp = (x: number, lo: number, hi: number) => Math.min(Math.max(x, lo), hi);
	const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
	// A vector from scalars and vectors, or one scalar in every component.
	const vec =
		(n: number) =>
		(...parts: (number | number[])[]) => {
			const flat = parts.flat();
			return flat.length === 1 ? new Array<number>(n).fill(flat[0]) : flat;
		};
	const builtins = {
		PI: Math.PI,
		clamp,
		max: Math.max,
		min: Math.min,
		abs: Math.abs,
		pow: Math.pow,
		log: Math.log,
		log2: Math.log2,
		exp: Math.exp,
		sqrt: Math.sqrt,
		sin: Math.sin,
		tanh: Math.tanh,
		dot: (a: number[], b: number[]) => a.reduce((sum, v, i) => sum + v * b[i], 0),
		length: (a: number[]) => Math.hypot(...a),
		smoothstep: (e0: number, e1: number, x: number) => {
			const t = clamp((x - e0) / (e1 - e0), 0, 1);
			return t * t * (3 - 2 * t);
		},
		mix: (a: number | number[], b: number | number[], t: number) =>
			Array.isArray(a) ? a.map((v, i) => lerp(v, (b as number[])[i], t)) : lerp(a, b as number, t),
		vec2: vec(2),
		vec3: vec(3),
		vec4: vec(4),
		mat3: (...columns: number[][]) => columns
	};
	const run = new Function(...Object.keys(builtins), `${js}\nreturn { ${names.join(', ')} };`);
	return run(...Object.values(builtins));
}
