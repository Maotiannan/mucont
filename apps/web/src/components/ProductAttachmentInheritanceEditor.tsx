"use client";

import type { ReactNode } from "react";

import { BusinessImageInput } from "@/app/BusinessImageInput";
import { useBusinessNotice } from "@/components/page";
import { businessImageItemsFromSources } from "@/lib/businessImageSources";
import {
  disableProductOverride,
  effectiveFieldValue,
  enableProductOverride,
  fieldMode,
  sourceLabel,
} from "@/lib/productAttachmentInheritance";
import type { ProductAttachmentSharedField } from "@/lib/productAttachmentInheritance";
import type { ProductAttachmentDefaultPayload, ProductMaintenanceDetail } from "@/lib/products";

type ProductAttachmentInheritanceEditorProps = {
  apiBaseUrl: string;
  detail: ProductMaintenanceDetail;
  value: ProductAttachmentDefaultPayload;
  productName: string;
  largeImageEffective: boolean;
  largeImageOverride?: boolean | null;
  onChange: (value: ProductAttachmentDefaultPayload) => void;
  onReplaceProductImage: (files: File[]) => void | Promise<void>;
  onRemoveProductImage: (source: string) => void;
  onAddSharedImages: (field: "packing_image_paths" | "side_mark_image_path", files: File[]) => void | Promise<void>;
  onRemoveSharedImage: (field: "packing_image_paths" | "side_mark_image_path", source: string) => void;
  onToggleLargeImage: () => void | Promise<void>;
};

export function ProductAttachmentInheritanceEditor({
  apiBaseUrl,
  detail,
  value,
  productName,
  largeImageEffective,
  largeImageOverride,
  onChange,
  onReplaceProductImage,
  onRemoveProductImage,
  onAddSharedImages,
  onRemoveSharedImage,
  onToggleLargeImage,
}: ProductAttachmentInheritanceEditorProps) {
  const businessNotice = useBusinessNotice();
  const currentDetail = { ...detail, attachment_defaults: value };
  const textValue = (field: ProductAttachmentSharedField) => String(effectiveFieldValue(currentDetail, field) ?? "");
  const imageValues = (field: "packing_image_paths" | "side_mark_image_path") => {
    const raw = effectiveFieldValue(currentDetail, field);
    return Array.isArray(raw) ? raw.map(String) : raw ? [String(raw)] : [];
  };
  const requirementsValue = requirementsText(
    effectiveFieldValue(currentDetail, "other_requirements") as Array<Record<string, unknown>> | undefined,
  );

  async function toggleField(field: ProductAttachmentSharedField, enabled: boolean) {
    if (enabled) {
      onChange(enableProductOverride(currentDetail, field));
      return;
    }
    const label = fieldLabel(field);
    const confirmed = await businessNotice.confirm({
      title: "恢复品类继承？",
      summary: `确认取消“${label}”的本产品专属内容并恢复品类继承？`,
      groups: [
        { label: "产品", items: [productName || "当前产品"] },
        { label: "恢复字段", items: [label] },
      ],
      confirmLabel: "恢复继承",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    onChange(disableProductOverride(currentDetail, field));
  }

  function patchField(field: ProductAttachmentSharedField, nextValue: unknown) {
    onChange({ ...value, [field]: nextValue });
  }

  return (
    <div className="productAttachmentInheritanceEditor">
      <div className="productAttachmentDirectFields">
        <div className="productAttachmentImageHeading">
          <span>产品图片</span>
          <label className="productLargeImageToggle" title="控制新加入 PI 时是否默认使用双倍图片行高">
            <input checked={largeImageEffective} type="checkbox" onChange={() => void onToggleLargeImage()} />
            <span>大图</span>
            <small>{largeImageOverride == null ? "继承品类" : "当前产品"}</small>
          </label>
        </div>
        <BusinessImageInput
          images={businessImageItemsFromSources(value.product_image_paths, apiBaseUrl, `${productName} 产品图`)}
          label={`${productName} 产品图片`}
          multiple={false}
          onFiles={onReplaceProductImage}
          onRemove={onRemoveProductImage}
        />
        <label className="productAttachmentDirectRequirement">
          <span>产品要求</span>
          <textarea
            aria-label="产品要求跟随单个产品行"
            value={requirementsText(value.product_requirements)}
            onChange={(event) => onChange({ ...value, product_requirements: parseSingleRequirement(event.target.value) })}
          />
        </label>
      </div>

      <div className="productAttachmentSharedFields">
        <SharedField
          detail={currentDetail}
          field="delivery_place"
          label="交货地点"
          onToggle={toggleField}
        >
          <input
            readOnly={fieldMode(currentDetail, "delivery_place") === "inherited"}
            value={textValue("delivery_place")}
            onChange={(event) => patchField("delivery_place", event.target.value)}
          />
        </SharedField>
        <SharedField
          detail={currentDetail}
          field="color_quantity_note"
          label="颜色数量提示"
          onToggle={toggleField}
        >
          <textarea
            readOnly={fieldMode(currentDetail, "color_quantity_note") === "inherited"}
            value={textValue("color_quantity_note")}
            onChange={(event) => patchField("color_quantity_note", event.target.value)}
          />
        </SharedField>
        <SharedField
          detail={currentDetail}
          field="show_color_quantity_note"
          label="显示颜色数量提示"
          onToggle={toggleField}
        >
          <label className="checkboxField productAttachmentBooleanValue">
            <input
              checked={Boolean(effectiveFieldValue(currentDetail, "show_color_quantity_note"))}
              disabled={fieldMode(currentDetail, "show_color_quantity_note") === "inherited"}
              type="checkbox"
              onChange={(event) => patchField("show_color_quantity_note", event.target.checked)}
            />
            <span>{Boolean(effectiveFieldValue(currentDetail, "show_color_quantity_note")) ? "显示" : "隐藏"}</span>
          </label>
        </SharedField>
        <SharedField detail={currentDetail} field="packing_text" label="包装说明" onToggle={toggleField} wide>
          <textarea
            readOnly={fieldMode(currentDetail, "packing_text") === "inherited"}
            value={textValue("packing_text")}
            onChange={(event) => patchField("packing_text", event.target.value)}
          />
        </SharedField>
        <SharedField detail={currentDetail} field="packing_image_paths" label="包装图片" onToggle={toggleField} wide>
          <BusinessImageInput
            disabled={fieldMode(currentDetail, "packing_image_paths") === "inherited"}
            images={businessImageItemsFromSources(imageValues("packing_image_paths"), apiBaseUrl, `${productName} 包装图`)}
            label={`${productName} 包装图片`}
            multiple
            onFiles={(files) => onAddSharedImages("packing_image_paths", files)}
            onRemove={(source) => onRemoveSharedImage("packing_image_paths", source)}
          />
        </SharedField>
        <SharedField detail={currentDetail} field="quality_text" label="品质要求" onToggle={toggleField} wide>
          <textarea
            readOnly={fieldMode(currentDetail, "quality_text") === "inherited"}
            value={textValue("quality_text")}
            onChange={(event) => patchField("quality_text", event.target.value)}
          />
        </SharedField>
        <SharedField detail={currentDetail} field="other_requirements" label="七、其他要求" onToggle={toggleField} wide>
          <textarea
            aria-label="合同附页第七点其他要求"
            readOnly={fieldMode(currentDetail, "other_requirements") === "inherited"}
            value={requirementsValue}
            onChange={(event) => patchField("other_requirements", parseRequirementRows(event.target.value))}
          />
        </SharedField>
        <SharedField detail={currentDetail} field="side_mark_text" label="侧唛文字" onToggle={toggleField} wide>
          <textarea
            readOnly={fieldMode(currentDetail, "side_mark_text") === "inherited"}
            value={textValue("side_mark_text")}
            onChange={(event) => patchField("side_mark_text", event.target.value)}
          />
        </SharedField>
        <SharedField detail={currentDetail} field="side_mark_image_path" label="侧唛图片" onToggle={toggleField} wide>
          <BusinessImageInput
            disabled={fieldMode(currentDetail, "side_mark_image_path") === "inherited"}
            images={businessImageItemsFromSources(imageValues("side_mark_image_path"), apiBaseUrl, `${productName} 侧唛图`)}
            label={`${productName} 侧唛图片`}
            multiple={false}
            onFiles={(files) => onAddSharedImages("side_mark_image_path", files.slice(0, 1))}
            onRemove={(source) => onRemoveSharedImage("side_mark_image_path", source)}
          />
        </SharedField>
      </div>
    </div>
  );
}

function SharedField({
  detail,
  field,
  label,
  wide = false,
  onToggle,
  children,
}: {
  detail: ProductMaintenanceDetail;
  field: ProductAttachmentSharedField;
  label: string;
  wide?: boolean;
  onToggle: (field: ProductAttachmentSharedField, enabled: boolean) => void | Promise<void>;
  children: ReactNode;
}) {
  const productSpecific = fieldMode(detail, field) === "product";
  const source = detail.attachment_field_sources[field]?.source;
  return (
    <div className={`productAttachmentInheritedField${wide ? " wideField" : ""}`}>
      <div className="productAttachmentFieldHeading">
        <span>{label}</span>
        <span className={`productAttachmentSourceLabel ${productSpecific ? "product" : "inherited"}`}>
          {productSpecific ? "本产品" : sourceLabel(source)}
        </span>
        <label className="productAttachmentOverrideToggle">
          <input
            aria-label={`${label}本产品专属`}
            checked={productSpecific}
            type="checkbox"
            onChange={(event) => void onToggle(field, event.target.checked)}
          />
          <span>本产品专属</span>
        </label>
      </div>
      {children}
    </div>
  );
}

function fieldLabel(field: ProductAttachmentSharedField): string {
  return {
    delivery_place: "交货地点",
    color_quantity_note: "颜色数量提示",
    show_color_quantity_note: "显示颜色数量提示",
    packing_text: "包装说明",
    packing_image_paths: "包装图片",
    quality_text: "品质要求",
    other_requirements: "七、其他要求",
    side_mark_text: "侧唛文字",
    side_mark_image_path: "侧唛图片",
  }[field];
}

function requirementsText(rows: Array<Record<string, unknown>> | undefined): string {
  return (rows ?? []).map((row) => String(row.text ?? "")).join("\n");
}

function parseRequirementRows(value: string): Array<Record<string, string>> {
  return value
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((text) => ({ text }));
}

function parseSingleRequirement(value: string): Array<Record<string, string>> {
  const text = value.trim();
  return text ? [{ text }] : [];
}
