export function moveTableColumn(order: string[], source: string, target: string, locked: string[] = []): string[] {
  if (source === target || locked.includes(source) || locked.includes(target) || !order.includes(source) || !order.includes(target)) return order;
  const next = order.filter(key => key !== source);
  next.splice(next.indexOf(target), 0, source);
  return next;
}
