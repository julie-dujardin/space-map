import type { Impression, NoticeSink } from './notice';

/** The scene shares one warning slot for surfaces and orbital placements. */
export class ImpressionNotifier {
	private shown: Impression | null = null;

	constructor(private readonly notices: NoticeSink) {}

	update(impression: Impression | null): void {
		const { shown } = this;
		if (impression?.id === shown?.id && impression?.topic === shown?.topic) return;
		this.shown = impression;
		if (shown && shown.topic !== impression?.topic) this.notices.dismiss(shown.topic);
		if (impression) this.notices.notify(impression);
	}
}
