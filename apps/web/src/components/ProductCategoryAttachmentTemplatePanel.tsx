"use client";

import { BusinessImageInput } from "@/app/BusinessImageInput";
import { businessImageItemsFromSources } from "@/lib/businessImageSources";
import type { ProductCategoryAttachmentDefaultPayload } from "@/lib/products";

type ProductCategoryAttachmentTemplatePanelProps = {
  apiBaseUrl: string;
  category: string;
  value: ProductCategoryAttachmentDefaultPayload | null;
  saving: boolean;
  onChange: (value: ProductCategoryAttachmentDefaultPayload) => void;
  onAddImages: (field: "packing_image_paths" | "side_mark_image_path", files: File[]) => void | Promise<void>;
  onRemoveImage: (field: "packing_image_paths" | "side_mark_image_path", source: string) => void;
  onSave: () => void | Promise<void>;
};

export function ProductCategoryAttachmentTemplatePanel({
  apiBaseUrl,
  category,
  value,
  saving,
  onChange,
  onAddImages,
  onRemoveImage,
  onSave,
}: ProductCategoryAttachmentTemplatePanelProps) {
  if (!category.trim()) {
    return <p className="emptyLine">请先在“产品资料”中填写品类，再维护品类附页模版。</p>;
  }
  if (!value) {
    return <p className="productMaintenanceLoading">正在读取“{category}”品类附页模版</p>;
  }

  const patch = (next: Partial<ProductCategoryAttachmentDefaultPayload>) => onChange({ ...value, ...next });
  const sideMarkImages = value.side_mark_image_path ? [value.side_mark_image_path] : [];

  return (
    <div className="productCategoryAttachmentTemplatePanel">
      <div className="productCategoryTemplateHeading">
        <strong>{category}</strong>
        <span>品类附页模版</span>
      </div>
      <div className="productCategoryTemplateFields">
        <label>
          <span>交货地点</span>
          <input value={value.delivery_place ?? ""} onChange={(event) => patch({ delivery_place: event.target.value })} />
        </label>
        <label>
          <span>颜色数量提示</span>
          <input
            value={value.color_quantity_note ?? ""}
            onChange={(event) => patch({ color_quantity_note: event.target.value })}
          />
        </label>
        <label className="checkboxField productCategoryTemplateSwitch">
          <input
            checked={value.show_color_quantity_note}
            type="checkbox"
            onChange={(event) => patch({ show_color_quantity_note: event.target.checked })}
          />
          <span>附页显示颜色数量提示</span>
        </label>
        <label className="wideField">
          <span>包装说明</span>
          <textarea value={value.packing_text ?? ""} onChange={(event) => patch({ packing_text: event.target.value })} />
        </label>
        <div className="wideField productCategoryTemplateImageField">
          <span>包装图片</span>
          <BusinessImageInput
            images={businessImageItemsFromSources(value.packing_image_paths, apiBaseUrl, `${category} 包装图`)}
            label={`${category} 包装图片`}
            multiple
            onFiles={(files) => onAddImages("packing_image_paths", files)}
            onRemove={(source) => onRemoveImage("packing_image_paths", source)}
          />
        </div>
        <label className="wideField">
          <span>品质要求</span>
          <textarea value={value.quality_text ?? ""} onChange={(event) => patch({ quality_text: event.target.value })} />
        </label>
        <label className="wideField">
          <span>七、其他要求</span>
          <textarea
            value={requirementsText(value.other_requirements)}
            onChange={(event) => patch({ other_requirements: parseRequirementRows(event.target.value) })}
          />
        </label>
        <label className="wideField">
          <span>侧唛文字</span>
          <textarea value={value.side_mark_text ?? ""} onChange={(event) => patch({ side_mark_text: event.target.value })} />
        </label>
        <div className="wideField productCategoryTemplateImageField">
          <span>侧唛图片</span>
          <BusinessImageInput
            images={businessImageItemsFromSources(sideMarkImages, apiBaseUrl, `${category} 侧唛图`)}
            label={`${category} 侧唛图片`}
            multiple={false}
            onFiles={(files) => onAddImages("side_mark_image_path", files.slice(0, 1))}
            onRemove={(source) => onRemoveImage("side_mark_image_path", source)}
          />
        </div>
        <label className="checkboxField productCategoryTemplateSwitch wideField">
          <input
            checked={value.show_purchase_contract_no_in_header}
            type="checkbox"
            onChange={(event) => patch({ show_purchase_contract_no_in_header: event.target.checked })}
          />
          <span>页眉显示采购合同号</span>
        </label>
      </div>
      <div className="productMaintenanceActions">
        <button className="primaryButton" disabled={saving} type="button" onClick={() => void onSave()}>
          {saving ? "保存中" : "保存品类标准附页"}
        </button>
      </div>
    </div>
  );
}

function requirementsText(rows: Array<Record<string, unknown>>): string {
  return rows.map((row) => String(row.text ?? "")).join("\n");
}

function parseRequirementRows(value: string): Array<Record<string, string>> {
  return value
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((text) => ({ text }));
}
