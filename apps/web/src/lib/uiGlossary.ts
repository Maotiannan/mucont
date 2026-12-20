// 概念产品化（去术语化）集中表：把后端 / 数据模型术语翻译成用户语言。
// 全站 UI 文案优先引用本表，避免「池 / 目录 / 批次 / 草稿 / worklist / directory」等
// 后端概念裸露给用户。每条含用户用语 + 一句话解释（可用于 hover / microcopy）。

export type GlossaryEntry = {
  /** 后端 / 数据模型术语（仅用于代码注释和检索，不展示）。 */
  backendTerm: string;
  /** 展示给用户的用语。 */
  label: string;
  /** 一句话解释，用于 microcopy / hover 提示。 */
  hint?: string;
};

export const UI_GLOSSARY = {
  purchaseLinePool: {
    backendTerm: "purchase line pool / 采购明细池",
    label: "待处理采购明细",
    hint: "还没生成合同附页的采购行；已生成的会移到「已生成」。",
  },
  contractAttachmentDirectory: {
    backendTerm: "directory",
    label: "按工厂分的合同附页",
    hint: "一个工厂一份合同附页。",
  },
  contractAttachmentBatch: {
    backendTerm: "batch / 批次",
    label: "已生成的合同附页",
  },
  draft: {
    backendTerm: "draft / 草稿",
    label: "草稿（未生成 PDF）",
  },
  shipmentWorklist: {
    backendTerm: "worklist",
    label: "配货清单",
  },
} as const satisfies Record<string, GlossaryEntry>;

export type GlossaryKey = keyof typeof UI_GLOSSARY;

export function glossaryLabel(key: GlossaryKey): string {
  return UI_GLOSSARY[key].label;
}

export function glossaryHint(key: GlossaryKey): string | undefined {
  const entry: GlossaryEntry = UI_GLOSSARY[key];
  return entry.hint;
}

// 每个业务步骤页的「一句话说明」（WorkspacePage.blurb），用用户语言写。
export const STEP_BLURBS: Record<string, string> = {
  pi: "选择客户和产品、填数量与价格，生成报价/PI。确认后客户可见 PI 与报价。",
  "purchase-order": "把客户确认的 PI 转成给工厂的采购订单，锁定工厂、数量、采购价和交期。",
  "contract-attachment": "把采购明细生成给供应商的合同附页目录；维护确认后生成 PDF。",
  allocation: "对已生成合同附页的订单做配货，确认实际件数、体积和码单。",
  shipment: "汇总出运明细、运费分摊，生成出货与官方导出文件。",
  invoice: "根据出货生成商业发票；生成后可在下方预览。",
};
