export type CellInputElement = HTMLInputElement | HTMLTextAreaElement;

export function readCellInputValue(input: Pick<CellInputElement, "dataset" | "value">): string {
  return input.dataset.rawValue ?? input.value;
}

export function setNativeInputValue(element: CellInputElement, value: string): void {
  const prototype =
    element instanceof HTMLTextAreaElement ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
  setter?.call(element, value);
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

export function findAdjacentColumnControl<T extends HTMLElement>(
  active: HTMLElement,
  direction: "down" | "up",
  selector: string,
  stopAtFirstRow = false,
): T | null {
  const cell = active.closest("td");
  const currentRow = cell?.closest("tr");
  if (!currentRow || !cell || currentRow.parentElement?.tagName !== "TBODY") return null;

  const sibling = direction === "down" ? "nextElementSibling" : "previousElementSibling";
  const columnKey = cell.dataset.columnKey;
  for (let row = currentRow[sibling] as HTMLTableRowElement | null; row; row = row[sibling] as HTMLTableRowElement | null) {
    if (row.matches("[hidden], .businessParentRow, .shipmentWorklistParentRow, .businessSkeletonRow, .totalRow, .subtotalRow, .piDiscountRow")) continue;
    const cells = Array.from(row.cells);
    if (columnKey && !row.hasAttribute("data-row-key") && !cells.some(candidate => candidate.dataset.columnKey)) continue;
    const targetCell = columnKey ? cells.find(candidate => candidate.dataset.columnKey === columnKey) : cells[cell.cellIndex];
    const control = targetCell?.querySelector<T>(selector);
    if (control && control.closest("tr") === row) return control;
    if (stopAtFirstRow) return null;
  }
  return null;
}

export function findSameColumnCellInput(
  active: CellInputElement,
  direction: "down" | "up",
  mode: "move" | "copy" = "move",
): CellInputElement | null {
  const selector = mode === "copy" ? ".cellInput:not(:disabled)" : ".cellInput:not(:disabled):not([readonly])";
  return findAdjacentColumnControl(active, direction, selector, mode === "copy");
}
