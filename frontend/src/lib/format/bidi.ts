// Unicode LRI, FSI, PDI (U+2066/U+2068/U+2069) and LRM (U+200E), built at
// runtime so no bidi control char ends up in source — Svelte's compiler warns on
// literal ones (even `\u` escapes).
const LRI = String.fromCharCode(0x2066);
const FSI = String.fromCharCode(0x2068);
const PDI = String.fromCharCode(0x2069);
const LRM = String.fromCharCode(0x200e);

/** Isolate a numeric/math run (e.g. "≥ 5 km", "10 – 20 km") as LTR so its digits,
 *  signs and brackets don't reorder or mirror when embedded in RTL text. */
export function ltrIsolate(s: string): string {
	return `${LRI}${s}${PDI}`;
}

/** A separator that keeps the figures on its two sides in LTR order: "1 / 4".
 *  For a caller that writes the line itself, so no isolate can go around it. */
export function ltrSeparator(s: string): string {
	return `${LRM}${s}${LRM}`;
}

/** Isolate a figure with its unit, in the direction of the unit's script. A
 *  unit in Hebrew letters then stays after its figure in reading order: an LTR
 *  isolate would put it before. A Latin unit gives an LTR run, as `ltrIsolate`. */
export function quantityIsolate(s: string): string {
	return `${FSI}${s}${PDI}`;
}

/** Names and figures on one line, "NASA · ESA", each in the direction of its
 *  own script. Without the isolates, Latin neighbours in RTL text join into one
 *  LTR run: they change order, and an ellipsis cuts the first of them. */
export function dotted(parts: readonly string[]): string {
	return parts.map((part) => `${FSI}${part}${PDI}`).join(' · ');
}

/** A line that can be one text in another script, such as a name. Only then does
 *  it take the direction of its script: a composed line keeps that of the UI. */
export interface TextLine {
	text: string;
	dir?: 'auto';
}
