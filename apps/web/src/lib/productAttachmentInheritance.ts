import type { ProductAttachmentDefaultPayload, ProductMaintenanceDetail } from "./products.ts";

export const productAttachmentSharedFields = [
  "delivery_place",
  "color_quantity_note",
  "show_color_quantity_note",
  "packing_text",
  "packing_image_paths",
  "quality_text",
  "other_requirements",
  "side_mark_text",
  "side_mark_image_path",
] as const;

export type ProductAttachmentSharedField = (typeof productAttachmentSharedFields)[number];
export type ProductAttachmentFieldMode = "inherited" | "product";

export function fieldMode(
  detail: Pick<ProductMaintenanceDetail, "attachment_defaults">,
  field: ProductAttachmentSharedField,
): ProductAttachmentFieldMode {
  return detail.attachment_defaults.override_fields?.includes(field) ? "product" : "inherited";
}

export function effectiveFieldValue(
  detail: Pick<ProductMaintenanceDetail, "attachment_defaults" | "effective_attachment_defaults">,
  field: ProductAttachmentSharedField,
): unknown {
  if (fieldMode(detail, field) === "product") {
    return cloneFieldValue(detail.attachment_defaults[field]);
  }
  return cloneFieldValue(detail.effective_attachment_defaults[field]);
}

export function enableProductOverride(
  detail: Pick<ProductMaintenanceDetail, "attachment_defaults" | "effective_attachment_defaults">,
  field: ProductAttachmentSharedField,
): ProductAttachmentDefaultPayload {
  const value = effectiveFieldValue(detail, field);
  const nextFields = productAttachmentSharedFields.filter(
    (candidate) => candidate === field || detail.attachment_defaults.override_fields?.includes(candidate),
  );
  return {
    ...detail.attachment_defaults,
    override_fields: nextFields,
    [field]: value ?? emptyFieldValue(field),
  };
}

export function disableProductOverride(
  detail: Pick<ProductMaintenanceDetail, "attachment_defaults">,
  field: ProductAttachmentSharedField,
): ProductAttachmentDefaultPayload {
  return {
    ...detail.attachment_defaults,
    override_fields: (detail.attachment_defaults.override_fields ?? []).filter((candidate) => candidate !== field),
    [field]: emptyFieldValue(field),
  };
}

export function sourceLabel(source?: string | null): string {
  return {
    customer_product: "客户专属",
    product: "本产品专属",
    category: "品类附页模版",
    legacy_customer_category: "旧客户品类模版",
    legacy_category: "旧品类模版",
    legacy_product: "旧产品资料",
    system: "系统默认",
  }[String(source ?? "")] ?? "继承值";
}

function emptyFieldValue(field: ProductAttachmentSharedField): unknown {
  if (field === "packing_image_paths" || field === "other_requirements") {
    return [];
  }
  if (field === "show_color_quantity_note") {
    return true;
  }
  return null;
}

function cloneFieldValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => (item && typeof item === "object" ? { ...item } : item));
  }
  if (value && typeof value === "object") {
    return { ...value };
  }
  return value;
}
