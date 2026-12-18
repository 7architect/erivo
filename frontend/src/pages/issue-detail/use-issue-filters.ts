import { useLocation, useSearchParams } from "react-router";

// Keep the filtered issues list in history state when switching events and panels.
export function useIssueFilters() {
	const { state } = useLocation();
	const [params, setParams] = useSearchParams();
	function apply(changes: Record<string, string | null | undefined>) {
		const next = new URLSearchParams(params);
		for (const [key, value] of Object.entries(changes)) {
			if (value) next.set(key, value);
			else next.delete(key);
		}
		setParams(next, { state, preventScrollReset: true });
	}
	return { params, apply };
}
