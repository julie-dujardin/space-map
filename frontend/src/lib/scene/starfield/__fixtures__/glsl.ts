/**
 * Shipped GLSL functions run as JavaScript, so that a test checks the code
 * that ships and not a copy of it. The subset: float, int, bool, vec2 to
 * vec4 and ivec2 values (vectors as arrays); declarations, assignment, `if`
 * and `return`; the operators with GLSL's types (int / int truncates); one
 * component of a vector (`.x`, `.r`, …); the built-ins of BUILTINS. A
 * sampler is a function of the texel (x, y) that returns its vec4.
 */

type Type = 'float' | 'int' | 'bool' | 'vec2' | 'vec3' | 'vec4' | 'ivec2' | 'sampler2D' | 'void';
type Value = number | boolean | number[] | ((x: number, y: number) => number[]);
interface Expr {
	js: string;
	type: Type;
}

const TYPES = new Set<string>([
	'float',
	'int',
	'bool',
	'vec2',
	'vec3',
	'vec4',
	'ivec2',
	'sampler2D',
	'void'
]);
const QUALIFIERS = new Set(['highp', 'mediump', 'lowp', 'in', 'const']);
const COMPONENTS: Record<string, number> = { x: 0, y: 1, z: 2, w: 3, r: 0, g: 1, b: 2, a: 3 };
const VECTOR_OF: Partial<Record<Type, Type>> = {
	vec2: 'float',
	vec3: 'float',
	vec4: 'float',
	ivec2: 'int'
};

const zip = (a: number | number[], b: number | number[], f: (x: number, y: number) => number) =>
	typeof a === 'number'
		? (b as number[]).map((y) => f(a, y))
		: typeof b === 'number'
			? a.map((x) => f(x, b))
			: a.map((x, i) => f(x, b[i]));
const dot = (a: number[], b: number[]) => a.reduce((sum, x, i) => sum + x * b[i], 0);

/** Each built-in: its JavaScript, and its type from its arguments' types. */
const BUILTINS: Record<string, [(...args: never[]) => Value, (args: Type[]) => Type]> = {
	abs: [Math.abs, (t) => t[0]],
	min: [Math.min, (t) => t[0]],
	max: [Math.max, (t) => t[0]],
	clamp: [(x: number, lo: number, hi: number) => Math.min(Math.max(x, lo), hi), (t) => t[0]],
	pow: [Math.pow, () => 'float'],
	exp: [Math.exp, () => 'float'],
	exp2: [(x: number) => 2 ** x, () => 'float'],
	log2: [Math.log2, () => 'float'],
	floor: [Math.floor, () => 'float'],
	atan: [Math.atan2, () => 'float'],
	mod: [(x: number, y: number) => x - y * Math.floor(x / y), () => 'float'],
	mix: [(a: number, b: number, t: number) => a * (1 - t) + b * t, () => 'float'],
	smoothstep: [
		(lo: number, hi: number, x: number) => {
			const t = Math.min(Math.max((x - lo) / (hi - lo), 0), 1);
			return t * t * (3 - 2 * t);
		},
		() => 'float'
	],
	dot: [dot, () => 'float'],
	length: [(a: number[]) => Math.sqrt(dot(a, a)), () => 'float'],
	normalize: [(a: number[]) => a.map((x) => x / Math.sqrt(dot(a, a))), (t) => t[0]],
	cross: [
		(a: number[], b: number[]) => [
			a[1] * b[2] - a[2] * b[1],
			a[2] * b[0] - a[0] * b[2],
			a[0] * b[1] - a[1] * b[0]
		],
		() => 'vec3'
	],
	texelFetch: [
		(sampler: (x: number, y: number) => number[], at: number[]) => sampler(at[0], at[1]),
		() => 'vec4'
	],
	int: [Math.trunc, () => 'int'],
	float: [(x: number) => x, () => 'float'],
	vec2: [(...a: number[]) => a, () => 'vec2'],
	vec3: [(...a: number[]) => a, () => 'vec3'],
	vec4: [(...a: number[]) => a, () => 'vec4'],
	ivec2: [(...a: number[]) => a.map(Math.trunc), () => 'ivec2']
};

const TOKEN =
	/\s*(?:(\d+\.\d*(?:e[-+]?\d+)?|\.\d+(?:e[-+]?\d+)?|\d+e[-+]?\d+)|(\d+)|([A-Za-z_]\w*)|(<=|>=|==|!=|&&|\|\||[-+*/%<>!?:=(),;{}.]))/y;

function tokens(source: string): string[] {
	const text = source.replace(/\/\/[^\n]*/g, '');
	const out: string[] = [];
	TOKEN.lastIndex = 0;
	while (TOKEN.lastIndex < text.length) {
		if (/^\s*$/.test(text.slice(TOKEN.lastIndex))) break;
		const m = TOKEN.exec(text);
		if (!m)
			throw new Error(`GLSL: no token at ${text.slice(TOKEN.lastIndex, TOKEN.lastIndex + 20)}`);
		// A float takes a mark that no name can hold: `1` is an int, `1.0` a float.
		out.push(m[1] !== undefined ? `#${m[1]}` : (m[2] ?? m[3] ?? m[4]));
	}
	return out;
}

/** The functions of `source`, by name, run as JavaScript: `T` names their types. */
export function glslFunctions<T>(source: string): T {
	const toks = tokens(source);
	let at = 0;
	const peek = () => toks[at];
	const next = () => toks[at++];
	const expect = (t: string) => {
		if (toks[at] !== t) throw new Error(`GLSL: ${t} expected, ${toks[at]} found`);
		at++;
	};
	const returns: Record<string, Type> = {};
	let scope: Record<string, Type> = {};

	function binary(op: string, a: Expr, b: Expr): Expr {
		if (['<', '>', '<=', '>=', '==', '!=', '&&', '||'].includes(op)) {
			return {
				js: `(${a.js} ${op === '==' ? '===' : op === '!=' ? '!==' : op} ${b.js})`,
				type: 'bool'
			};
		}
		const vector = VECTOR_OF[a.type] ? a.type : VECTOR_OF[b.type] ? b.type : null;
		if (vector) {
			const f = {
				'+': '(x, y) => x + y',
				'-': '(x, y) => x - y',
				'*': '(x, y) => x * y',
				'/': '(x, y) => x / y'
			}[op];
			return { js: `zip(${a.js}, ${b.js}, ${f})`, type: vector };
		}
		if (a.type === 'int' && b.type === 'int') {
			return {
				js: op === '/' ? `Math.trunc(${a.js} / ${b.js})` : `(${a.js} ${op} ${b.js})`,
				type: 'int'
			};
		}
		return { js: `(${a.js} ${op} ${b.js})`, type: 'float' };
	}

	const LEVELS = [
		['||'],
		['&&'],
		['==', '!='],
		['<', '>', '<=', '>='],
		['+', '-'],
		['*', '/', '%']
	];

	function expression(): Expr {
		const test = level(0);
		if (peek() !== '?') return test;
		next();
		const yes = expression();
		expect(':');
		const no = expression();
		return { js: `(${test.js} ? ${yes.js} : ${no.js})`, type: yes.type };
	}

	function level(k: number): Expr {
		if (k === LEVELS.length) return unary();
		let left = level(k + 1);
		while (LEVELS[k].includes(peek())) {
			const op = next();
			left = binary(op, left, level(k + 1));
		}
		return left;
	}

	function unary(): Expr {
		if (peek() === '-') {
			next();
			const a = unary();
			return VECTOR_OF[a.type]
				? { js: `${a.js}.map((x) => -x)`, type: a.type }
				: { js: `(-${a.js})`, type: a.type };
		}
		if (peek() === '!') {
			next();
			return { js: `(!${unary().js})`, type: 'bool' };
		}
		return postfix();
	}

	function postfix(): Expr {
		let e = primary();
		while (peek() === '.') {
			next();
			const name = next();
			if (!(name in COMPONENTS)) throw new Error(`GLSL: no component ${name}`);
			e = { js: `${e.js}[${COMPONENTS[name]}]`, type: VECTOR_OF[e.type] ?? 'float' };
		}
		return e;
	}

	function primary(): Expr {
		const t = next();
		if (t === '(') {
			const e = expression();
			expect(')');
			return { js: `(${e.js})`, type: e.type };
		}
		if (t.startsWith('#')) return { js: t.slice(1), type: 'float' };
		if (/^\d/.test(t)) return { js: t, type: 'int' };
		if (t === 'true' || t === 'false') return { js: t, type: 'bool' };
		if (peek() === '(') {
			next();
			const args: Expr[] = [];
			while (peek() !== ')') {
				args.push(expression());
				if (peek() === ',') next();
			}
			next();
			const list = args.map((a) => a.js).join(', ');
			if (t in returns) return { js: `${t}(${list})`, type: returns[t] };
			const builtin = BUILTINS[t];
			if (!builtin) throw new Error(`GLSL: no built-in ${t}`);
			return { js: `B.${t}(${list})`, type: builtin[1](args.map((a) => a.type)) };
		}
		if (!(t in scope)) throw new Error(`GLSL: unknown name ${t}`);
		return { js: t, type: scope[t] };
	}

	function type(): Type {
		while (QUALIFIERS.has(peek())) next();
		const t = next();
		if (!TYPES.has(t)) throw new Error(`GLSL: no type ${t}`);
		return t as Type;
	}

	function statement(): string {
		const t = peek();
		if (t === '{') {
			next();
			const body: string[] = [];
			while (peek() !== '}') body.push(statement());
			next();
			return `{ ${body.join(' ')} }`;
		}
		if (t === 'if') {
			next();
			expect('(');
			const test = expression();
			expect(')');
			const yes = statement();
			if (peek() !== 'else') return `if (${test.js}) ${yes}`;
			next();
			return `if (${test.js}) ${yes} else ${statement()}`;
		}
		if (t === 'return') {
			next();
			const e = expression();
			expect(';');
			return `return ${e.js};`;
		}
		if (TYPES.has(t) || QUALIFIERS.has(t)) {
			const declared = type();
			const name = next();
			expect('=');
			const e = expression();
			expect(';');
			scope[name] = declared;
			return `let ${name} = ${e.js};`;
		}
		const name = next();
		expect('=');
		const e = expression();
		expect(';');
		return `${name} = ${e.js};`;
	}

	const functions: string[] = [];
	while (at < toks.length) {
		const returned = type();
		const name = next();
		returns[name] = returned;
		scope = {};
		expect('(');
		const params: string[] = [];
		while (peek() !== ')') {
			const declared = type();
			const param = next();
			scope[param] = declared;
			params.push(param);
			if (peek() === ',') next();
		}
		next();
		functions.push(`function ${name}(${params.join(', ')}) ${statement()}`);
	}
	const names = Object.keys(returns);
	const builtins = Object.fromEntries(Object.entries(BUILTINS).map(([k, [f]]) => [k, f]));
	return new Function('B', 'zip', `${functions.join('\n')}\nreturn { ${names.join(', ')} };`)(
		builtins,
		zip
	);
}
