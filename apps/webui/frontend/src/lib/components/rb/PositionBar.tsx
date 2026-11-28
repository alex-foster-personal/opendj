import './PositionBar.react.css';

// React twin of PositionBar.svelte: same DOM, classes and title, held to the
// same contract (PositionBar.contract.ts).
export type PositionBarProps = {
	positionMs?: number;
	durationMs?: number | null;
	label?: string;
};

export default function PositionBar({ positionMs = 0, durationMs = null, label = 'Track position' }: PositionBarProps) {
	// Same steps as PositionBar.svelte: 0.1% of the bar, the title by the second.
	const pct =
		durationMs !== null && durationMs > 0
			? Math.floor(Math.min(100, Math.max(0, (positionMs / durationMs) * 100)) * 10) / 10
			: 0;
	const titleMs = Math.floor(positionMs / 1000) * 1000;
	return (
		<div className="position-bar" data-testid="trackify-position-bar" aria-label={label}>
			<div
				className="position-fill"
				style={{ transform: `scaleX(${pct / 100})` }}
				data-pct={pct}
				title={`${titleMs} ms of ${durationMs ?? 'unknown'} ms`}
			></div>
		</div>
	);
}
