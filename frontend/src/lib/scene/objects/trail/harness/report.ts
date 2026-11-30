/**
 * Result tables for the trail harness. Each layer prints its table at the end
 * of its run, and writes it to `$PROBE_TRAIL_REPORT/<name>.txt` when that
 * variable names a directory.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export class Report {
	private readonly rows: string[][] = [];

	constructor(
		private readonly name: string,
		private readonly header: string[]
	) {}

	add(row: (string | number)[]): void {
		this.rows.push(row.map(String));
	}

	render(): string {
		const all = [this.header, ...this.rows];
		const widths = this.header.map((_, c) => Math.max(...all.map((r) => (r[c] ?? '').length)));
		return all.map((r) => r.map((cell, c) => cell.padEnd(widths[c])).join('  ')).join('\n');
	}

	flush(): void {
		if (this.rows.length === 0) return;
		const text = `\n== ${this.name}\n${this.render()}\n`;
		process.stdout.write(text);
		const dir = process.env.PROBE_TRAIL_REPORT;
		if (!dir) return;
		mkdirSync(dir, { recursive: true });
		writeFileSync(join(dir, `${this.name}.txt`), text);
	}
}
