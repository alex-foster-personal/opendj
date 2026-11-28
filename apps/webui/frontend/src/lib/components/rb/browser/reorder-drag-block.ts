/** Which membership rows lift on a playlist reorder drag (grip or whole row). */
export type ReorderDragBlock = {
	item_ids: string[];
	section_ids: string[];
};

function _ordersContiguous(orders: readonly number[], includes: number): boolean {
	if (!orders.includes(includes)) return false;
	const sorted = [...orders].sort((a, b) => a - b);
	return sorted[sorted.length - 1] - sorted[0] + 1 === sorted.length;
}

/**
 * LIBM-22 / #11505: an unselected row lifts only itself; a contiguous
 * Shift or Cmd/Ctrl selection lifts every selected membership in display order;
 * a gapped multi-select lifts only the row under the pointer.
 */
export function reorderDragBlock<Row extends { order: number; item_id: string | null }>(
	row: Row,
	rows: readonly Row[],
	selectedOrders: readonly number[]
): ReorderDragBlock | null {
	const selected = new Set(selectedOrders);
	const liftAllSelected =
		selected.has(row.order) &&
		selectedOrders.length > 1 &&
		_ordersContiguous(selectedOrders, row.order);
	const picked = liftAllSelected ? rows.filter((r) => selected.has(r.order)) : [row];
	const itemIds = picked.map((r) => r.item_id);
	if (itemIds.includes(null)) return null;
	return { item_ids: itemIds as string[], section_ids: [] };
}
