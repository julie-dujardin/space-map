// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
	namespace App {
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		interface PageState {
			view?: import('#lib/state/view.ts').MapViewState;
		}
		interface Platform {
			env: {
				/** The Worker's static assets, which hold the SEO page records. */
				ASSETS: { fetch: (url: URL) => Promise<Response> };
			};
		}
	}
}

export {};
