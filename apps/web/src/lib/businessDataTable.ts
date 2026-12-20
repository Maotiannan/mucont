export type BusinessDataTableSelectionState = "unchecked" | "checked" | "indeterminate";

export type FlattenedBusinessParentRow<Parent, Child> = {
  kind: "parent" | "child";
  key: string;
  parentKey: string;
  row: Parent | Child;
};

export function businessDataTableSelectionState(
  totalSelectable: number,
  selectedSelectable: number,
): BusinessDataTableSelectionState {
  if (totalSelectable <= 0 || selectedSelectable <= 0) {
    return "unchecked";
  }
  if (selectedSelectable >= totalSelectable) {
    return "checked";
  }
  return "indeterminate";
}

export function flattenBusinessParentRows<Parent, Child>(
  parents: readonly Parent[],
  getParentKey: (parent: Parent, parentIndex: number) => string,
  getChildren: (parent: Parent, parentIndex: number) => readonly Child[] | null | undefined,
): Array<FlattenedBusinessParentRow<Parent, Child>> {
  return parents.flatMap((parent, parentIndex) => {
    const parentKey = getParentKey(parent, parentIndex);
    const childRows = getChildren(parent, parentIndex) ?? [];
    return [
      { kind: "parent" as const, key: parentKey, parentKey, row: parent },
      ...childRows.map((child, childIndex) => ({
        kind: "child" as const,
        key: `${parentKey}:child:${childIndex}`,
        parentKey,
        row: child,
      })),
    ];
  });
}
