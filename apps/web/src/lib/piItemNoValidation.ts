import type { BusinessPiLineDraft } from "./businessHandoff.ts";

export type MissingPiItemNoLine = {
  index: number;
  rowNumber: number;
  productId: string;
  productName: string;
};

export type ResolvePiLinesItemNosResult = {
  lines: BusinessPiLineDraft[];
  missing: MissingPiItemNoLine[];
};

export async function resolvePiLinesItemNos(
  lines: BusinessPiLineDraft[],
  options: {
    resolveProductItemNo: (productId: string) => Promise<string | null | undefined>;
  },
): Promise<ResolvePiLinesItemNosResult> {
  const itemNoByProductId = new Map<string, string>();
  const resolvedLines: BusinessPiLineDraft[] = [];
  const missing: MissingPiItemNoLine[] = [];

  for (const [index, line] of lines.entries()) {
    let itemNo = cleanText(line.itemNo);
    const productId = cleanText(line.productId);
    if (!itemNo && productId) {
      if (!itemNoByProductId.has(productId)) {
        itemNoByProductId.set(productId, cleanText(await options.resolveProductItemNo(productId)));
      }
      itemNo = itemNoByProductId.get(productId) ?? "";
    }

    const resolvedLine = itemNo ? { ...line, itemNo } : line;
    resolvedLines.push(resolvedLine);
    if (!itemNo) {
      missing.push({
        index,
        rowNumber: index + 1,
        productId,
        productName: piLineDisplayName(line, productId, index),
      });
    }
  }

  return { lines: resolvedLines, missing };
}

export function formatMissingPiItemNoMessage(missing: MissingPiItemNoLine[]): string {
  return `以下行货号为空，请到产品库维护后再转采购明细：${missing
    .map((line) => `第${line.rowNumber}行「${line.productName}」`)
    .join("、")}`;
}

function cleanText(value: string | null | undefined): string {
  return String(value ?? "").trim();
}

function piLineDisplayName(line: BusinessPiLineDraft, productId: string, index: number): string {
  return cleanText(line.chineseName) || cleanText(line.productName) || productId || `第${index + 1}行产品`;
}
