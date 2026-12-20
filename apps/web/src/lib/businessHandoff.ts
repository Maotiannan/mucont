import type { CustomerProfileRead } from "./customers";
import type { ShipmentWorklistRow } from "./shipments";
import type { MuLedgerOrderProfile } from "./muLedger";
import { translateUnitToEnglishSeed } from "./businessUnits.ts";
import { normalizePiLargeImageMode } from "./piLargeImageLayout.ts";
import { piLineProductFactBaseline } from "./piLineFactDiff.ts";

export type BusinessProductHandoff = {
  productId: string;
  itemNo?: string | null;
  productName?: string | null;
  chineseName?: string | null;
  productType?: string | null;
  specification?: string | null;
  englishSpecification?: string | null;
  chineseSpecification?: string | null;
  packing?: string | null;
  chinesePacking?: string | null;
  englishPacking?: string | null;
  unit?: string | null;
  purchaseUnit?: string | null;
  englishUnit?: string | null;
  outerCapacity?: string | null;
  outerLength?: string | null;
  outerWidth?: string | null;
  outerHeight?: string | null;
  outerVolume?: string | null;
  outerGrossWeight?: string | null;
  outerNetWeight?: string | null;
  photos?: string[];
  photoUrls?: string[];
  category?: string | null;
  defaultFactory?: string | null;
  defaultPurchaseUnitPrice?: string | null;
  defaultQuoteUnitPrice?: string | null;
  moqRemark?: string | null;
  piLargeImageEffective?: boolean;
};

export type BusinessNumberOptions = {
  now?: Date | string;
};

export type BusinessLedgerDefaults = {
  customerRead?: CustomerProfileRead;
  orderNo?: string;
  customerMergeKey?: string;
  customerId?: string;
  muledgerCustomerId?: string;
  customerName?: string;
  customerAddress?: string;
  customerPhone?: string;
  consignee?: string;
  mark?: string;
  markImageUrl?: string;
  tradeTerms?: string;
  paymentTerms?: string;
  shipment?: string;
  destinationPort?: string;
  paidAmount?: string;
  paidCurrency?: string;
  purchaseContractNo?: string;
};

export type BusinessPiDraft = {
  // Defined (even when empty) only for saved PIs missing the nested local key.
  legacyCustomerId?: string;
  savedProfileReadId?: string;
  markSyncState?: string;
  markSyncMessage?: string;
  customerRead?: CustomerProfileRead;
  piId: string;
  customerId: string;
  muledgerCustomerId?: string;
  customerMergeKey?: string;
  customerName: string;
  productId: string;
  itemNo: string;
  productName: string;
  productType: string;
  quantity: string;
  unit: string;
  purchaseUnit?: string;
  englishUnit?: string;
  unitPrice: string;
  currency: string;
  packing: string;
  englishPacking?: string;
  tradeTerms: string;
  paymentTerms: string;
  deliveryDate: string;
  orderNo: string;
  customerAddress: string;
  customerPhone: string;
  consignee: string;
  mark: string;
  markImageUrl?: string;
  shipment?: string;
  destinationPort?: string;
  paidAmount?: string;
  paidCurrency?: string;
  purchaseContractNo?: string;
  discountAmount?: string;
  detailRemark?: string;
  ledgerDefaults?: BusinessLedgerDefaults;
  items?: BusinessPiLineDraft[];
};

export type BusinessPiLineDraft = {
  lineId?: string;
  enabled?: boolean;
  syncToProduct?: boolean;
  productId: string;
  itemNo: string;
  productName: string;
  chineseName?: string;
  quantity: string;
  unit: string;
  purchaseUnit?: string;
  englishUnit?: string;
  unitPrice: string;
  currency: string;
  packing: string;
  englishPacking?: string;
  specification?: string;
  englishSpecification?: string;
  chineseSpecification?: string;
  chinesePacking?: string;
  colorDetail?: string;
  packages?: string;
  volume?: string;
  grossWeight?: string;
  netWeight?: string;
  outerCapacity?: string;
  outerLength?: string;
  outerWidth?: string;
  outerHeight?: string;
  cartonDimensions?: string;
  outerVolume?: string;
  outerGrossWeight?: string;
  outerNetWeight?: string;
  moqRemark?: string;
  photos?: string[];
  photoUrls?: string[];
  largeImage?: boolean;
  factory?: string;
  purchaseUnitPrice?: string;
  productCategory?: string;
  productFactBaseline?: Record<string, string>;
  sourceProductDeleted?: boolean;
  sourceProductDeletedMessage?: string | null;
  locked?: boolean;
  lockedReason?: string | null;
  priceEditable?: boolean;
  priceLockedReason?: string | null;
};

export function isPiLineEnabled(line: BusinessPiLineDraft): boolean {
  return line.enabled !== false;
}

export function enabledPiLines<T extends BusinessPiLineDraft>(lines: readonly T[]): T[] {
  return lines.filter((line) => isPiLineEnabled(line));
}

export function hasGeneratedPiPurchaseLines(lines: readonly BusinessPiLineDraft[]): boolean {
  return lines.some((line) => line.locked === true);
}

export function pendingPiPurchaseLines<T extends BusinessPiLineDraft>(lines: readonly T[]): T[] {
  return lines.filter((line) => isPiLineEnabled(line) && line.locked !== true);
}

export type BusinessPurchaseOrderDraft = BusinessPiDraft & {
  purchaseOrderId: string;
  purchaseOrderNo: string;
  confirmedByAccountId: string;
  confirmedAt: string;
};

export type BusinessPiRecordIdentity = {
  pi_id: string;
  order_no?: string | null;
};

export type BusinessAttachmentDraft = {
  purchaseOrderId: string;
  purchaseOrderNo: string;
  documentNumber: string;
  supplierName: string;
  purchaseOrderLineIds?: string[];
  orderNos?: string[];
};

export type BusinessShipmentLineActualDraft = {
  sourceWorklistRowId?: string | null;
  purchaseOrderId?: string | null;
  purchaseOrderNo?: string | null;
  orderNo?: string | null;
  factory?: string | null;
  productCategory?: string | null;
  customerName?: string | null;
  itemNo: string;
  productName: string;
  plannedQuantity: string;
  actualQuantity: string;
  maxQuantity?: string | null;
  actualCartons: string;
  grossWeight: string;
  netWeight: string;
  cbm: string;
};

export type BusinessShipmentDraft = {
  purchaseOrderId: string;
  purchaseOrderNo: string;
  shipmentId: string;
  shipmentNo: string;
  invoiceNumber: string;
  containerNo: string;
  totalFreight: string;
  freightCurrency: string;
  consignee: string;
  contractId: string;
  customerId: string;
  customerName: string;
  productId: string;
  itemNo: string;
  productName: string;
  plannedQuantity: string;
  actualQuantity: string;
  actualCartons: string;
  unit: string;
  currency: string;
  lineActuals: BusinessShipmentLineActualDraft[];
  orderNo?: string;
  customerMergeKey?: string;
  customerAddress?: string;
  customerPhone?: string;
  mark?: string;
  markImageUrl?: string;
  tradeTerms?: string;
  paymentTerms?: string;
  shipment?: string;
  destinationPort?: string;
  paidAmount?: string;
  paidCurrency?: string;
  ledgerDefaults?: BusinessLedgerDefaults;
};

export type BuildShipmentDraftFromWorklistRowsInput = {
  rows: ShipmentWorklistRow[];
  shipmentNo: string;
  invoiceNumber?: string | null;
  containerNo: string;
  totalFreight?: string | null;
  freightCurrency?: string | null;
  consignee?: string | null;
  customerId: string;
  customerName: string;
  currency: string;
};

export type BusinessCommercialInvoiceDraft = {
  shipmentId: string;
  shipmentNo: string;
  purchaseOrderId: string;
  customerName: string;
  invoiceNumber: string;
  containerNo: string;
  consignee: string;
  totalFreight: string;
  currency: string;
  invoiceDate: string;
  shipmentSummary: BusinessShipmentSummaryDraft;
  customerId?: string;
  orderNo?: string;
  customerMergeKey?: string;
  customerAddress?: string;
  customerPhone?: string;
  mark?: string;
  markImageUrl?: string;
  tradeTerms?: string;
  paymentTerms?: string;
  shipment?: string;
  destinationPort?: string;
  paidAmount?: string;
  paidCurrency?: string;
  ledgerDefaults?: BusinessLedgerDefaults;
};

export type BusinessShipmentSummaryDraft = {
  lineCount: number;
  actualQuantity: string;
  actualCartons: string;
  grossWeight: string;
  netWeight: string;
  cbm: string;
};

export function buildInitialBusinessNumber(prefix: string, options?: BusinessNumberOptions): string {
  const cleanPrefix = requiredText(prefix, "业务编号前缀").toUpperCase();
  const parts = datePartsFromBusinessTime(options?.now ?? new Date());
  return `${cleanPrefix}-${parts.date}-${parts.time}`;
}

export function newPiLineDraftId(): string {
  return `pi-line-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function ensurePiLineDraftIds(
  lines: BusinessPiLineDraft[],
  options?: { createId?: (index: number, line: BusinessPiLineDraft) => string },
): BusinessPiLineDraft[] {
  return lines.map((line, index) => {
    const existing = line.lineId?.trim();
    if (existing) {
      return { ...line, lineId: existing };
    }
    return { ...line, lineId: options?.createId?.(index, line) ?? newPiLineDraftId() };
  });
}

export function resolvePurchaseOrderSourcePiId({
  piId,
  orderNo,
  piRecords,
}: {
  piId?: string | null;
  orderNo?: string | null;
  piRecords: BusinessPiRecordIdentity[];
}): string {
  const normalizedOrderNo = normalizeBusinessOrderNo(orderNo);
  if (normalizedOrderNo) {
    const matched = piRecords.find((record) => normalizeBusinessOrderNo(record.order_no) === normalizedOrderNo);
    if (matched?.pi_id?.trim()) {
      return matched.pi_id.trim();
    }
  }
  return optionalText(piId) ?? "";
}

export function isPurchaseOrderSourcePiMissing({
  piId,
  orderNo,
  piRecordListLoaded,
  piRecords,
}: {
  piId?: string | null;
  orderNo?: string | null;
  piRecordListLoaded: boolean;
  piRecords: BusinessPiRecordIdentity[];
}): boolean {
  if (!piRecordListLoaded) {
    return false;
  }
  const resolvedPiId = resolvePurchaseOrderSourcePiId({ piId, orderNo, piRecords });
  if (!resolvedPiId) {
    return false;
  }
  return !piRecords.some((record) => record.pi_id.trim() === resolvedPiId);
}

export function buildBusinessIdFromNumber(value: string, prefix: string): string {
  return idFromBusinessNumber(value, prefix);
}

export function buildPiDraftFromProduct(product: BusinessProductHandoff, options?: BusinessNumberOptions): BusinessPiDraft {
  const line = buildPiLineDraftFromProduct(product);
  const outerCapacity = optionalText(product.outerCapacity) ?? "0";
  return {
    piId: buildInitialBusinessNumber("PI", options),
    orderNo: "",
    customerId: "",
    customerName: "",
    customerAddress: "",
    customerPhone: "",
    consignee: "",
    mark: "",
    purchaseContractNo: "",
    discountAmount: "0",
    detailRemark: "",
    productId: line.productId,
    itemNo: line.itemNo,
    productName: line.productName,
    productType: optionalText(product.productType) ?? "",
    quantity: line.quantity,
    unit: line.unit,
    unitPrice: line.unitPrice,
    currency: "USD",
    packing: line.packing,
    englishPacking: line.englishPacking,
    tradeTerms: "FOB NINGBO",
    paymentTerms: "100% PAID BEFORE ARRIVAL",
    deliveryDate: defaultDeliveryDate(options),
    items: outerCapacity === "0" && !line.productId ? [] : [line],
  };
}

export function buildPiLineDraftFromProduct(product: BusinessProductHandoff): BusinessPiLineDraft {
  const outerCapacity = optionalText(product.outerCapacity) ?? "0";
  const outerLength = optionalText(product.outerLength) ?? "";
  const outerWidth = optionalText(product.outerWidth) ?? "";
  const outerHeight = optionalText(product.outerHeight) ?? "";
  const outerVolume = optionalText(product.outerVolume) ?? "0";
  const outerGrossWeight = optionalText(product.outerGrossWeight) ?? "0";
  const outerNetWeight = optionalText(product.outerNetWeight) ?? "0";
  const productPhotos = uniqueText(product.photos ?? []);
  const englishSpecification = optionalText(product.englishSpecification) ?? optionalText(product.specification) ?? "";
  const purchaseUnit = optionalText(product.purchaseUnit) ?? optionalText(product.unit) ?? "";
  const englishUnit = (optionalText(product.englishUnit) ?? translateUnitToEnglishSeed(purchaseUnit || product.unit)) || "pc";
  const line: BusinessPiLineDraft = {
    lineId: newPiLineDraftId(),
    productId: optionalText(product.productId) ?? "",
    itemNo: optionalText(product.itemNo) ?? "",
    productName: optionalText(product.productName) ?? "",
    chineseName: optionalText(product.chineseName) ?? "",
    quantity: "0",
    unit: englishUnit,
    englishUnit,
    purchaseUnit,
    unitPrice: optionalText(product.defaultQuoteUnitPrice) ?? "0",
    currency: "USD",
    packing: optionalText(product.packing) ?? "",
    englishPacking: optionalText(product.englishPacking) ?? "",
    specification: englishSpecification,
    englishSpecification,
    chineseSpecification: optionalText(product.chineseSpecification) ?? "",
    chinesePacking: optionalText(product.chinesePacking) ?? "",
    colorDetail: "",
    packages: "0",
    volume: "0",
    grossWeight: "0",
    netWeight: "0",
    outerCapacity,
    outerLength,
    outerWidth,
    outerHeight,
    cartonDimensions: [outerLength, outerWidth, outerHeight].every(Boolean)
      ? `${outerLength}*${outerWidth}*${outerHeight}`
      : "",
    outerVolume,
    outerGrossWeight,
    outerNetWeight,
    moqRemark: optionalText(product.moqRemark) ?? "",
    photos: productPhotos,
    photoUrls: uniqueText(product.photoUrls ?? []),
    largeImage: normalizePiLargeImageMode(product.piLargeImageEffective),
    factory: optionalText(product.defaultFactory) ?? "",
    purchaseUnitPrice: optionalText(product.defaultPurchaseUnitPrice) ?? "",
    productCategory: optionalText(product.category) ?? "",
  };
  return { ...line, productFactBaseline: piLineProductFactBaseline(line) };
}

export function buildBusinessPiLinesFromTable(tableText: string): BusinessPiLineDraft[] {
  const rows = parseDelimitedTable(tableText, "PI 明细表", [
    "product_id",
    "item_no",
    "product_name",
    "quantity",
    "unit",
    "unit_price",
    "currency",
    "packing",
  ]);
  return rows.map((row) => ({
    lineId: newPiLineDraftId(),
    productId: requiredText(row.product_id, "产品 ID"),
    itemNo: requiredText(row.item_no, "货号"),
    productName: requiredText(row.product_name, "产品名称"),
    quantity: requiredText(row.quantity, "数量"),
    unit: requiredText(row.unit, "单位"),
    unitPrice: requiredText(row.unit_price, "单价"),
    currency: requiredText(row.currency, "币种"),
    packing: requiredText(row.packing, "包装"),
  }));
}

export function applyMuLedgerOrderProfileToPiDraft(
  draft: BusinessPiDraft,
  profile: MuLedgerOrderProfile,
  options?: BusinessNumberOptions,
): BusinessPiDraft {
  const deliveryDate =
    profile.delivery_days == null ? draft.deliveryDate : defaultDeliveryDateFromDays(profile.delivery_days, options);
  const next = {
    orderNo: optionalText(profile.order_no) ?? draft.orderNo,
    piId: optionalText(profile.pi_number) ?? draft.piId,
    customerId: chooseLedgerText(draft.customerId, profile.customer_id, ["cust-1"]),
    muledgerCustomerId:
      optionalText(profile.muledger_customer_id) ??
      draft.muledgerCustomerId ??
      draft.ledgerDefaults?.muledgerCustomerId,
    customerMergeKey: optionalText(profile.customer_merge_key) ?? draft.customerMergeKey,
    customerName: chooseLedgerText(draft.customerName, profile.customer_name, ["MU Buyer LLC"]),
    customerAddress:
      chooseLedgerText(draft.customerAddress, profile.customer_address) ||
      "",
    customerPhone: chooseLedgerText(draft.customerPhone, profile.customer_phone),
    consignee: chooseLedgerText(draft.consignee, profile.consignee),
    mark: chooseLedgerText(draft.mark, profile.mark_text),
    markImageUrl: optionalText(profile.mark_image_url) ?? draft.markImageUrl,
    tradeTerms: chooseLedgerText(draft.tradeTerms, profile.trade_terms, ["FOB Ningbo", "FOB NINGBO"]),
    paymentTerms: chooseLedgerText(draft.paymentTerms, profile.payment_terms, ["100% PAID BEFORE ARRIVAL"]),
    deliveryDate,
    shipment: optionalText(profile.shipment) ?? draft.shipment,
    destinationPort: optionalText(profile.destination_port) ?? draft.destinationPort,
    paidAmount: optionalText(profile.paid?.amount) ?? draft.paidAmount,
    paidCurrency: optionalText(profile.paid?.currency) ?? draft.paidCurrency,
    purchaseContractNo: draft.purchaseContractNo,
  };
  return {
    ...draft,
    ...next,
    ledgerDefaults: normalizeLedgerDefaults({
      ...draft.ledgerDefaults,
      orderNo: next.orderNo,
      customerMergeKey: next.customerMergeKey,
      customerId: next.customerId,
      muledgerCustomerId: next.muledgerCustomerId,
      customerName: next.customerName,
      customerAddress: next.customerAddress,
      customerPhone: next.customerPhone,
      consignee: next.consignee,
      mark: next.mark,
      markImageUrl: next.markImageUrl,
      tradeTerms: next.tradeTerms,
      paymentTerms: next.paymentTerms,
      shipment: next.shipment,
      destinationPort: next.destinationPort,
      paidAmount: next.paidAmount,
      paidCurrency: next.paidCurrency,
      purchaseContractNo: next.purchaseContractNo,
    }),
    items: draft.items,
  };
}

export function buildPurchaseOrderDraftFromPi(pi: BusinessPiDraft): BusinessPurchaseOrderDraft {
  const piId = requiredText(pi.piId, "PI 编号");
  const items = piLineItems(pi).map((item) => ({
    ...item,
    englishUnit: item.englishUnit || item.unit,
    unit: item.purchaseUnit || item.unit,
  }));
  const firstItem = items[0];
  const {customerRead: _read, ...document} = pi;
  // Older PI drafts also kept the read inside ledgerDefaults.
  const {customerRead: _nestedRead, ...defaults} = pi.ledgerDefaults ?? {};
  return {
    ...document,
    ledgerDefaults: pi.ledgerDefaults ? defaults : undefined,
    customerId: pi.customerId || pi.legacyCustomerId || "",
    productId: firstItem.productId,
    itemNo: firstItem.itemNo,
    productName: firstItem.productName,
    quantity: firstItem.quantity,
    unit: firstItem.unit,
    unitPrice: firstItem.unitPrice,
    currency: firstItem.currency,
    packing: firstItem.packing,
    items,
    piId,
    purchaseOrderId: idFromBusinessNumber(deriveBusinessNumber(piId, "PO"), "po"),
    purchaseOrderNo: deriveBusinessNumber(piId, "PO"),
    confirmedByAccountId: "admin-1",
    confirmedAt: "2026-05-21T10:00:00+08:00",
  };
}

export function buildAttachmentDraftFromPurchaseOrder(order: BusinessPurchaseOrderDraft): BusinessAttachmentDraft {
  const firstFactory = piLineItems(order).find((item) => optionalText(item.factory))?.factory;
  return {
    purchaseOrderId: requiredText(order.purchaseOrderId, "采购订单 ID"),
    purchaseOrderNo: requiredText(order.purchaseOrderNo, "采购订单号"),
    documentNumber: deriveBusinessNumber(order.purchaseOrderNo, "ATT"),
    supplierName: optionalText(firstFactory) ?? "",
  };
}

export function buildShipmentDraftFromPurchaseOrder(order: BusinessPurchaseOrderDraft): BusinessShipmentDraft {
  const shipmentNo = deriveBusinessNumber(order.purchaseOrderNo, "SHIP");
  const items = piLineItems(order);
  const firstItem = items[0];
  const firstActualCartons = cartonsFromQuantity(firstItem.quantity);
  const ledgerDefaults = normalizeLedgerDefaults({
    ...order.ledgerDefaults,
    orderNo: order.orderNo,
    customerMergeKey: order.customerMergeKey,
    customerId: order.customerId,
    customerName: order.customerName,
    customerAddress: order.customerAddress,
    customerPhone: order.customerPhone,
    consignee: order.consignee,
    mark: order.mark,
    markImageUrl: order.markImageUrl,
    tradeTerms: order.tradeTerms,
    paymentTerms: order.paymentTerms,
    shipment: order.shipment,
    destinationPort: order.destinationPort,
    paidAmount: order.paidAmount,
    paidCurrency: order.paidCurrency,
  });
  return {
    purchaseOrderId: requiredText(order.purchaseOrderId, "采购订单 ID"),
    purchaseOrderNo: requiredText(order.purchaseOrderNo, "采购订单号"),
    shipmentId: idFromBusinessNumber(shipmentNo, "shipment"),
    shipmentNo,
    invoiceNumber: deriveBusinessNumber(shipmentNo, "INV"),
    containerNo: deriveBusinessNumber(order.purchaseOrderNo, "CONT"),
    totalFreight: "0",
    freightCurrency: requiredText(firstItem.currency, "币种"),
    consignee: optionalText(order.consignee) ?? "",
    contractId: `contract-${requiredText(order.purchaseOrderId, "采购订单 ID")}`,
    customerId: ledgerDefaults.customerId ?? order.customerId ?? "",
    customerName: ledgerDefaults.customerName ?? order.customerName ?? "",
    productId: requiredText(firstItem.productId, "产品 ID"),
    itemNo: requiredText(firstItem.itemNo, "货号"),
    productName: requiredText(firstItem.productName, "产品名称"),
    plannedQuantity: requiredText(firstItem.quantity, "计划数量"),
    actualQuantity: requiredText(firstItem.quantity, "实际出货数量"),
    actualCartons: firstActualCartons,
    unit: requiredText(firstItem.unit, "单位"),
    currency: requiredText(firstItem.currency, "币种"),
    orderNo: ledgerDefaults.orderNo ?? order.orderNo,
    customerMergeKey: ledgerDefaults.customerMergeKey ?? order.customerMergeKey,
    customerAddress: ledgerDefaults.customerAddress ?? order.customerAddress,
    customerPhone: ledgerDefaults.customerPhone ?? order.customerPhone,
    mark: ledgerDefaults.mark ?? order.mark,
    markImageUrl: ledgerDefaults.markImageUrl ?? order.markImageUrl,
    tradeTerms: ledgerDefaults.tradeTerms ?? order.tradeTerms,
    paymentTerms: ledgerDefaults.paymentTerms ?? order.paymentTerms,
    shipment: ledgerDefaults.shipment ?? order.shipment,
    destinationPort: ledgerDefaults.destinationPort ?? order.destinationPort,
    paidAmount: ledgerDefaults.paidAmount ?? order.paidAmount,
    paidCurrency: ledgerDefaults.paidCurrency ?? order.paidCurrency,
    ledgerDefaults,
    lineActuals: items.map((item) => {
      const actualCartons = cartonsFromQuantity(item.quantity);
      return {
        itemNo: requiredText(item.itemNo, "货号"),
        productName: requiredText(item.productName, "产品名称"),
        plannedQuantity: requiredText(item.quantity, "计划数量"),
        actualQuantity: requiredText(item.quantity, "实际出货数量"),
        actualCartons,
        grossWeight: decimalText(Number(actualCartons) * 11.8),
        netWeight: decimalText(Number(actualCartons) * 10.8),
        cbm: decimalText(Number(actualCartons) * 0.082892, 6, false),
      };
    }),
  };
}

export function buildShipmentDraftFromWorklistRows(input: BuildShipmentDraftFromWorklistRowsInput): BusinessShipmentDraft {
  if (!input.rows.length) {
    throw new Error("至少选择一行配货清单");
  }
  const first = input.rows[0];
  const shipmentNo = requiredText(input.shipmentNo, "出货批次号");
  const invoiceNumber = optionalText(input.invoiceNumber) ?? deriveBusinessNumber(shipmentNo, "INV");
  const purchaseOrderId = requiredText(first.purchase_order_id, "采购订单 ID");
  const selectedOrderNos = uniqueText(input.rows.map((row) => row.order_no));
  const rowLedgerDefaults = ledgerDefaultsFromWorklistRows(input.rows);
  const ledgerDefaults = normalizeLedgerDefaults({
    ...rowLedgerDefaults,
    orderNo: rowLedgerDefaults.orderNo ?? firstSnapshotText(first.snapshot, "order_no") ?? first.order_no,
    customerMergeKey: rowLedgerDefaults.customerMergeKey ?? firstSnapshotText(first.snapshot, "customer_merge_key") ?? undefined,
    customerId: rowLedgerDefaults.customerId ?? input.customerId,
    customerName: rowLedgerDefaults.customerName ?? input.customerName,
    consignee: optionalText(input.consignee) ?? rowLedgerDefaults.consignee,
    mark: rowLedgerDefaults.mark ?? firstSnapshotText(first.snapshot, "mark") ?? undefined,
    markImageUrl: rowLedgerDefaults.markImageUrl ?? firstSnapshotText(first.snapshot, "mark_image_url") ?? undefined,
    paidAmount: rowLedgerDefaults.paidAmount ?? firstSnapshotText(first.snapshot, "paid_amount") ?? undefined,
    paidCurrency: rowLedgerDefaults.paidCurrency ?? firstSnapshotText(first.snapshot, "paid_currency") ?? undefined,
  });
  const lineActuals = input.rows.flatMap((row) => worklistDetailLines(row));
  const sourceDeleted = first.source_product_deleted;
  const firstItemNo = firstSnapshotText(first.snapshot, "item_nos") ?? (sourceDeleted ? "" : first.product_category);
  const firstProductId = sourceDeleted
    ? ""
    : firstSnapshotText(first.snapshot, "product_ids") ?? `product-${idFromBusinessNumber(first.product_category, "worklist")}`;
  const firstLineActual = lineActuals[0];
  return {
    purchaseOrderId,
    purchaseOrderNo: selectedOrderNos.join(" / ") || requiredText(first.order_no, "ORDER NO"),
    shipmentId: idFromBusinessNumber(shipmentNo, "shipment"),
    shipmentNo,
    invoiceNumber,
    containerNo: requiredText(input.containerNo, "柜号"),
    totalFreight: optionalText(input.totalFreight) ?? "0",
    freightCurrency: optionalText(input.freightCurrency) ?? requiredText(input.currency, "币种"),
    consignee: ledgerDefaults.consignee ?? "",
    contractId: `contract-${purchaseOrderId}`,
    customerId: requiredText(ledgerDefaults.customerId ?? input.customerId, "客户 ID"),
    customerName: requiredText(ledgerDefaults.customerName ?? input.customerName, "客户名称"),
    productId: firstProductId,
    itemNo: firstItemNo,
    productName: first.product_name ?? (sourceDeleted ? "" : requiredText(first.product_category, "产品名称")),
    plannedQuantity: requiredText(first.shipment_quantity, "出货数量"),
    actualQuantity: firstLineActual?.actualQuantity ?? "",
    actualCartons: firstLineActual?.actualCartons ?? "",
    unit: requiredText(first.unit, "单位"),
    currency: requiredText(input.currency, "币种"),
    orderNo: ledgerDefaults.orderNo,
    customerMergeKey: ledgerDefaults.customerMergeKey,
    customerAddress: ledgerDefaults.customerAddress,
    customerPhone: ledgerDefaults.customerPhone,
    mark: ledgerDefaults.mark,
    markImageUrl: ledgerDefaults.markImageUrl,
    tradeTerms: ledgerDefaults.tradeTerms,
    paymentTerms: ledgerDefaults.paymentTerms,
    shipment: ledgerDefaults.shipment,
    destinationPort: ledgerDefaults.destinationPort,
    paidAmount: ledgerDefaults.paidAmount,
    paidCurrency: ledgerDefaults.paidCurrency,
    ledgerDefaults,
    lineActuals,
  };
}

function worklistDetailLines(row: ShipmentWorklistRow): BusinessShipmentLineActualDraft[] {
  const snapshotLines = Array.isArray(row.snapshot.lines) ? row.snapshot.lines.filter(isRecord) : [];
  if (!snapshotLines.length) {
    return [worklistFallbackDetailLine(row)];
  }
  const sourceDeleted = row.source_product_deleted;
  const actualPackages = sourceDeleted ? optionalText(row.actual_packages) ?? ""
    : optionalText(row.actual_packages) ?? requiredText(row.estimated_packages, "预估件数");
  const actualVolume = sourceDeleted ? optionalText(row.actual_volume) ?? ""
    : optionalText(row.actual_volume) ?? requiredText(row.estimated_volume, "预估体积");
  return snapshotLines.map((line, index) => {
    const itemNo = recordText(line, "item_no", "itemNo")
      ?? (index === 0 ? firstSnapshotText(row.snapshot, "item_nos") : null)
      ?? (sourceDeleted ? "" : row.product_category);
    const productName = recordText(line, "product_name", "productName")
      ?? row.product_name
      ?? (sourceDeleted ? "" : row.product_category);
    const plannedQuantity = requiredText(recordText(line, "quantity") ?? row.shipment_quantity, "出货数量");
    const lineCount = snapshotLines.length;
    return {
      ...worklistLineContext(row),
      itemNo,
      productName,
      plannedQuantity,
      actualQuantity: sourceDeleted ? "" : plannedQuantity,
      maxQuantity: plannedQuantity,
      actualCartons: lineCount === 1 ? actualPackages : "",
      grossWeight: "",
      netWeight: "",
      cbm: lineCount === 1 ? actualVolume : "",
    };
  });
}

function worklistFallbackDetailLine(row: ShipmentWorklistRow): BusinessShipmentLineActualDraft {
  const sourceDeleted = row.source_product_deleted;
  const itemNo = firstSnapshotText(row.snapshot, "item_nos") ?? (sourceDeleted ? "" : row.product_category);
  return {
    ...worklistLineContext(row),
    itemNo,
    productName: row.product_name ?? (sourceDeleted ? "" : requiredText(row.product_category, "产品名称")),
    plannedQuantity: requiredText(row.shipment_quantity, "出货数量"),
    actualQuantity: sourceDeleted ? "" : requiredText(row.shipment_quantity, "出货数量"),
    maxQuantity: requiredText(row.shipment_quantity, "可出数量"),
    actualCartons: sourceDeleted
      ? optionalText(row.actual_packages) ?? ""
      : optionalText(row.actual_packages) ?? requiredText(row.estimated_packages, "预估件数"),
    grossWeight: "",
    netWeight: "",
    cbm: sourceDeleted
      ? optionalText(row.actual_volume) ?? ""
      : optionalText(row.actual_volume) ?? requiredText(row.estimated_volume, "预估体积"),
  };
}

function worklistLineContext(row: ShipmentWorklistRow): Pick<
  BusinessShipmentLineActualDraft,
  "sourceWorklistRowId" | "purchaseOrderId" | "purchaseOrderNo" | "orderNo" | "factory" | "productCategory" | "customerName"
> {
  const ledgerDefaults = ledgerDefaultsFromWorklistRows([row]);
  return {
    sourceWorklistRowId: row.row_id,
    purchaseOrderId: row.purchase_order_id,
    purchaseOrderNo: row.order_no,
    orderNo: ledgerDefaults.orderNo ?? firstSnapshotText(row.snapshot, "order_no") ?? row.order_no,
    factory: row.factory,
    productCategory: row.product_category,
    customerName: ledgerDefaults.customerName ?? "",
  };
}

function uniqueText(values: Array<string | null | undefined>): string[] {
  return Array.from(new Set(values.map((value) => value?.trim() ?? "").filter(Boolean)));
}

export function buildCommercialInvoiceDraftFromShipment(shipment: BusinessShipmentDraft): BusinessCommercialInvoiceDraft {
  const ledgerDefaults = normalizeLedgerDefaults({
    ...shipment.ledgerDefaults,
    orderNo: shipment.orderNo,
    customerMergeKey: shipment.customerMergeKey,
    customerId: shipment.customerId,
    customerName: shipment.customerName,
    customerAddress: shipment.customerAddress,
    customerPhone: shipment.customerPhone,
    consignee: shipment.consignee,
    mark: shipment.mark,
    markImageUrl: shipment.markImageUrl,
    tradeTerms: shipment.tradeTerms,
    paymentTerms: shipment.paymentTerms,
    shipment: shipment.shipment,
    destinationPort: shipment.destinationPort,
    paidAmount: shipment.paidAmount,
    paidCurrency: shipment.paidCurrency,
  });
  return {
    shipmentId: requiredText(shipment.shipmentId, "出货批次 ID"),
    shipmentNo: requiredText(shipment.shipmentNo, "出货批次号"),
    purchaseOrderId: requiredText(shipment.purchaseOrderId, "采购订单 ID"),
    customerName: shipment.customerName ?? "",
    invoiceNumber: optionalText(shipment.invoiceNumber) ?? deriveBusinessNumber(shipment.shipmentNo, "INV"),
    containerNo: optionalText(shipment.containerNo) ?? "",
    consignee: optionalText(shipment.consignee) ?? "",
    totalFreight: optionalText(shipment.totalFreight) ?? "0",
    currency: optionalText(shipment.freightCurrency) ?? requiredText(shipment.currency, "币种"),
    invoiceDate: "2026-05-21",
    customerId: ledgerDefaults.customerId ?? shipment.customerId,
    orderNo: ledgerDefaults.orderNo,
    customerMergeKey: ledgerDefaults.customerMergeKey,
    customerAddress: ledgerDefaults.customerAddress,
    customerPhone: ledgerDefaults.customerPhone,
    mark: ledgerDefaults.mark,
    markImageUrl: ledgerDefaults.markImageUrl,
    tradeTerms: ledgerDefaults.tradeTerms,
    paymentTerms: ledgerDefaults.paymentTerms,
    shipment: ledgerDefaults.shipment,
    destinationPort: ledgerDefaults.destinationPort,
    paidAmount: ledgerDefaults.paidAmount,
    paidCurrency: ledgerDefaults.paidCurrency,
    ledgerDefaults,
    shipmentSummary: summarizeShipmentLineActuals(shipment.lineActuals),
  };
}

function summarizeShipmentLineActuals(rows: BusinessShipmentLineActualDraft[]): BusinessShipmentSummaryDraft {
  const summary = rows.reduce(
    (current, row) => ({
      actualQuantity: current.actualQuantity + numeric(row.actualQuantity),
      actualCartons: current.actualCartons + numeric(row.actualCartons),
      grossWeight: current.grossWeight + numeric(row.grossWeight),
      netWeight: current.netWeight + numeric(row.netWeight),
      cbm: current.cbm + numeric(row.cbm),
    }),
    { actualQuantity: 0, actualCartons: 0, grossWeight: 0, netWeight: 0, cbm: 0 },
  );

  return {
    lineCount: rows.length,
    actualQuantity: decimalText(summary.actualQuantity),
    actualCartons: decimalText(summary.actualCartons),
    grossWeight: decimalText(summary.grossWeight),
    netWeight: decimalText(summary.netWeight),
    cbm: decimalText(summary.cbm, 6),
  };
}

function deriveBusinessNumber(source: string, prefix: string): string {
  const normalized = requiredText(source, "业务编号");
  const separatorIndex = normalized.indexOf("-");
  if (separatorIndex >= 0) {
    return `${prefix}${normalized.slice(separatorIndex)}`;
  }
  return `${prefix}-${normalized}`;
}

function piLineItems(pi: BusinessPiDraft): BusinessPiLineDraft[] {
  if (pi.items?.length) {
    return ensurePiLineDraftIds(pi.items).map((item, index) => {
      const merged =
        index === 0
          ? {
              ...item,
              productId: item.productId || pi.productId,
              itemNo: item.itemNo || pi.itemNo,
              productName: item.productName || pi.productName,
              quantity: item.quantity || pi.quantity,
              unit: item.unit || pi.unit,
              unitPrice: item.unitPrice || pi.unitPrice,
              currency: item.currency || pi.currency,
              packing: item.packing || pi.packing,
            }
          : item;
      return {
        lineId: item.lineId,
        productId: requiredText(merged.productId, "产品 ID"),
        itemNo: requiredText(merged.itemNo, "货号"),
        productName: requiredText(merged.productName, "产品名称"),
        quantity: requiredText(merged.quantity, "数量"),
        unit: requiredText(merged.unit, "单位"),
        purchaseUnit: merged.purchaseUnit ?? "",
        englishUnit: merged.englishUnit ?? merged.unit,
        unitPrice: requiredText(merged.unitPrice, "单价"),
        currency: requiredText(merged.currency, "币种"),
        packing: optionalText(merged.packing) ?? optionalText(merged.englishPacking) ?? "",
        englishPacking: merged.englishPacking ?? "",
        specification: merged.specification ?? "",
        englishSpecification: merged.englishSpecification ?? merged.specification ?? "",
        colorDetail: merged.colorDetail ?? "",
        packages: merged.packages ?? "",
        volume: merged.volume ?? "",
        grossWeight: merged.grossWeight ?? "",
        netWeight: merged.netWeight ?? "",
        outerCapacity: merged.outerCapacity ?? "",
        outerLength: merged.outerLength ?? "",
        outerWidth: merged.outerWidth ?? "",
        outerHeight: merged.outerHeight ?? "",
        cartonDimensions: merged.cartonDimensions ?? "",
        outerVolume: merged.outerVolume ?? "",
        outerGrossWeight: merged.outerGrossWeight ?? "",
        outerNetWeight: merged.outerNetWeight ?? "",
        moqRemark: merged.moqRemark ?? "",
        photos: merged.photos ?? [],
        photoUrls: merged.photoUrls ?? [],
        factory: merged.factory ?? "",
        purchaseUnitPrice: merged.purchaseUnitPrice ?? "",
        productCategory: merged.productCategory ?? "",
      };
    });
  }
  return [lineFromPiDraft(pi)];
}

function lineFromPiDraft(pi: Omit<BusinessPiDraft, "items">): BusinessPiLineDraft {
  return {
    lineId: newPiLineDraftId(),
    productId: requiredText(pi.productId, "产品 ID"),
    itemNo: requiredText(pi.itemNo, "货号"),
    productName: requiredText(pi.productName, "产品名称"),
    quantity: requiredText(pi.quantity, "数量"),
    unit: requiredText(pi.unit, "单位"),
    purchaseUnit: "",
    englishUnit: pi.unit,
    unitPrice: requiredText(pi.unitPrice, "单价"),
    currency: requiredText(pi.currency, "币种"),
    packing: requiredText(pi.packing, "包装"),
    englishPacking: pi.englishPacking ?? "",
    specification: "",
    englishSpecification: "",
    colorDetail: "",
    packages: "",
    volume: "",
    grossWeight: "",
    netWeight: "",
    outerCapacity: "",
    outerLength: "",
    outerWidth: "",
    outerHeight: "",
    cartonDimensions: "",
    outerVolume: "",
    outerGrossWeight: "",
    outerNetWeight: "",
    moqRemark: "",
    photos: [],
    photoUrls: [],
    factory: "",
    purchaseUnitPrice: "",
    productCategory: pi.productType,
  };
}

function idFromBusinessNumber(value: string, prefix: string): string {
  const normalizedPrefix = prefix.toLowerCase();
  const slug = value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  const prefixAliases: Record<string, string[]> = {
    shipment: ["ship"],
  };
  for (const alias of prefixAliases[normalizedPrefix] ?? []) {
    if (slug.startsWith(`${alias}-`)) {
      return `${normalizedPrefix}-${slug.slice(alias.length + 1)}`;
    }
  }
  return slug.startsWith(`${normalizedPrefix}-`) ? slug : `${normalizedPrefix}-${slug}`;
}

function cartonsFromQuantity(quantity: string): string {
  const numeric = Number(quantity);
  if (!Number.isFinite(numeric) || numeric <= 0) {
    return "0";
  }
  return String(Math.max(1, Math.ceil(numeric / 100)));
}

function defaultDeliveryDate(options?: BusinessNumberOptions): string {
  const value = options?.now ?? new Date();
  const date = typeof value === "string" ? new Date(value) : new Date(value);
  date.setDate(date.getDate() + 60);
  return `${date.getFullYear()}-${padDatePart(date.getMonth() + 1)}-${padDatePart(date.getDate())}`;
}

function defaultDeliveryDateFromDays(days: number, options?: BusinessNumberOptions): string {
  const value = options?.now ?? new Date();
  const date = typeof value === "string" ? new Date(value) : new Date(value);
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${padDatePart(date.getMonth() + 1)}-${padDatePart(date.getDate())}`;
}

function chooseLedgerText(
  current: string | null | undefined,
  fromLedger: string | null | undefined,
  defaultValues: string[] = [],
): string {
  const ledgerText = optionalText(fromLedger);
  if (!ledgerText) {
    return current ?? "";
  }
  const currentText = optionalText(current);
  if (!currentText) {
    return ledgerText;
  }
  const currentKey = currentText.toLowerCase();
  if (defaultValues.some((defaultValue) => defaultValue.toLowerCase() === currentKey)) {
    return ledgerText;
  }
  return currentText;
}

function decimalText(value: number, fixedDecimals = 4, trimTrailingZeroes = true): string {
  if (!Number.isFinite(value)) {
    return "";
  }
  const formatted = value.toFixed(fixedDecimals);
  return trimTrailingZeroes ? formatted.replace(/\.?0+$/, "") : formatted;
}

function numeric(value: string): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function firstSnapshotText(snapshot: Record<string, unknown>, key: string): string | null {
  const value = snapshotLookup(snapshot, key);
  if (Array.isArray(value)) {
    const first = value.find((entry) => String(entry ?? "").trim());
    return first == null ? null : String(first).trim();
  }
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function ledgerDefaultsFromWorklistRows(rows: ShipmentWorklistRow[]): BusinessLedgerDefaults {
  for (const row of rows) {
    const direct = firstSnapshotRecord(row.snapshot, "ledger_defaults");
    const fromDirect = normalizeLedgerDefaults(ledgerDefaultsFromRecord(direct));
    if (Object.keys(fromDirect).length) {
      return fromDirect;
    }
    const purchaseOrder = firstSnapshotRecord(row.snapshot, "purchase_order");
    const fromPurchaseOrder = normalizeLedgerDefaults({
      ...ledgerDefaultsFromRecord(firstSnapshotRecord(purchaseOrder, "ledger_defaults")),
      ...ledgerDefaultsFromRecord(purchaseOrder),
    });
    if (Object.keys(fromPurchaseOrder).length) {
      return fromPurchaseOrder;
    }
  }
  return {};
}

function firstSnapshotRecord(snapshot: Record<string, unknown> | null, key: string): Record<string, unknown> | null {
  if (!snapshot) {
    return null;
  }
  const value = snapshotLookup(snapshot, key);
  return isRecord(value) ? value : null;
}

function ledgerDefaultsFromRecord(record: Record<string, unknown> | null): BusinessLedgerDefaults {
  if (!record) {
    return {};
  }
  return {
    orderNo: recordText(record, "order_no", "orderNo"),
    customerMergeKey: recordText(record, "customer_merge_key", "customerMergeKey"),
    customerId: recordText(record, "customer_id", "customerId"),
    muledgerCustomerId: recordText(record, "muledger_customer_id", "muledgerCustomerId"),
    customerName: recordText(record, "customer_name", "customerName"),
    customerAddress: recordText(record, "customer_address", "customerAddress"),
    customerPhone: recordText(record, "customer_phone", "customerPhone"),
    consignee: recordText(record, "consignee"),
    mark: recordText(record, "mark", "mark_text", "markText"),
    markImageUrl: recordText(record, "mark_image_url", "markImageUrl", "mark_image_path", "markImagePath"),
    tradeTerms: recordText(record, "trade_terms", "tradeTerms"),
    paymentTerms: recordText(record, "payment_terms", "paymentTerms"),
    shipment: recordText(record, "shipment"),
    destinationPort: recordText(record, "destination_port", "destinationPort"),
    paidAmount: recordText(record, "paid_amount", "paidAmount"),
    paidCurrency: recordText(record, "paid_currency", "paidCurrency"),
    purchaseContractNo: recordText(record, "purchase_contract_no", "purchaseContractNo"),
  };
}

function normalizeLedgerDefaults(defaults: BusinessLedgerDefaults): BusinessLedgerDefaults {
  return Object.fromEntries(
    Object.entries(defaults)
      .map(([key, value]) => [key, typeof value === "string" ? value.trim() : value])
      .filter(([, value]) => typeof value === "string" && value),
  ) as BusinessLedgerDefaults;
}

function recordText(record: Record<string, unknown>, ...keys: string[]): string | undefined {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) {
      return value.trim();
    }
    if (typeof value === "number" && Number.isFinite(value)) {
      return String(value);
    }
  }
  return undefined;
}

function snapshotLookup(value: unknown, key: string): unknown {
  if (Array.isArray(value)) {
    for (const entry of value) {
      const found = snapshotLookup(entry, key);
      if (found != null) {
        return found;
      }
    }
    return null;
  }
  if (!isRecord(value)) {
    return null;
  }
  if (key in value) {
    return value[key];
  }
  for (const nested of Object.values(value)) {
    const found = snapshotLookup(nested, key);
    if (found != null) {
      return found;
    }
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDelimitedTable(value: string, label: string, requiredHeaders: string[]): Array<Record<string, string>> {
  const lines = value
    .split(/\r?\n/)
    .map((line) => line.trimEnd())
    .filter((line) => line.trim());
  if (lines.length < 2) {
    throw new Error(`${label}必须包含表头和至少一行数据`);
  }
  const delimiter = lines[0].includes("\t") ? "\t" : ",";
  const headers = parseDelimitedLine(lines[0], delimiter).map((header) => header.trim());
  const missingHeaders = requiredHeaders.filter((header) => !headers.includes(header));
  if (missingHeaders.length) {
    throw new Error(`${label}表头必须包含 ${requiredHeaders.join(", ")}`);
  }
  return lines.slice(1).map((line) => {
    const cells = parseDelimitedLine(line, delimiter);
    return Object.fromEntries(headers.map((header, index) => [header, cells[index]?.trim() ?? ""]));
  });
}

function parseDelimitedLine(line: string, delimiter: string): string[] {
  if (delimiter !== ",") {
    return line.split(delimiter);
  }
  const cells: string[] = [];
  let current = "";
  let inQuotes = false;
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    const nextCharacter = line[index + 1];
    if (character === '"' && inQuotes && nextCharacter === '"') {
      current += '"';
      index += 1;
    } else if (character === '"') {
      inQuotes = !inQuotes;
    } else if (character === delimiter && !inQuotes) {
      cells.push(current);
      current = "";
    } else {
      current += character;
    }
  }
  cells.push(current);
  return cells;
}

function datePartsFromBusinessTime(value: Date | string): { date: string; time: string } {
  if (typeof value === "string") {
    const match = value.match(/^(\d{4})-?(\d{2})-?(\d{2})(?:[T\s]?(\d{2}):?(\d{2}):?(\d{2}))?/);
    if (match) {
      return {
        date: `${match[1]}${match[2]}${match[3]}`,
        time: `${match[4] ?? "00"}${match[5] ?? "00"}${match[6] ?? "00"}`,
      };
    }
  }

  const date = typeof value === "string" ? new Date(value) : value;
  return {
    date: `${date.getFullYear()}${padDatePart(date.getMonth() + 1)}${padDatePart(date.getDate())}`,
    time: `${padDatePart(date.getHours())}${padDatePart(date.getMinutes())}${padDatePart(date.getSeconds())}`,
  };
}

function padDatePart(value: number): string {
  return String(value).padStart(2, "0");
}

function requiredText(value: string | null | undefined, label: string): string {
  const trimmed = optionalText(value);
  if (!trimmed) {
    throw new Error(`${label}不能为空`);
  }
  return trimmed;
}

function optionalText(value: string | null | undefined): string | null {
  const trimmed = value?.trim() ?? "";
  return trimmed ? trimmed : null;
}

function normalizeBusinessOrderNo(value: string | null | undefined): string {
  return value?.trim().toUpperCase().replace(/\s+/g, " ") ?? "";
}
