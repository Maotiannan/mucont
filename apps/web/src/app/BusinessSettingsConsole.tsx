"use client";

import { PersonalColors } from "@/components/PersonalColors";
import { canManageStorage, staffCan, usesStaffLogin } from "@/lib/auth";
import { StaffPassword } from "./StaffPassword";
import { Fragment, FormEvent, useEffect, useRef, useState } from "react";

import {
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useDatabaseMutationGuard,
} from "@/components/page";
import { fetchBusinessSettings, saveBusinessSettings } from "@/lib/businessSettings";
import type { BusinessSettings } from "@/lib/businessSettings";
import { saveDocumentImageQualitySettings } from "@/lib/documentImageQuality";
import { resolveRealFlowApiBaseUrl } from "@/lib/realFlow";
import { ContractGraphicAssetSettingsConsole } from "./ContractGraphicAssetSettingsConsole";
import { CustomerSettingsConsole } from "./CustomerSettingsConsole";
import { DisplaySettingsConsole } from "./DisplaySettingsConsole";
import { DocumentImageQualitySettings } from "./DocumentImageQualitySettings";
import { FactorySettingsConsole } from "./FactorySettingsConsole";
import { SlidersHorizontal, Warehouse, Files, ScanLine, Images, Factory, Users, HardDrive, type LucideIcon } from "lucide-react";
import { StorageSettingsConsole } from "./StorageSettingsConsole";
import { InboundTemplateSettings } from "./InboundTemplateSettings";

const defaultApiBaseUrl = resolveRealFlowApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
const defaultAttachmentHeaderTemplate = "{订单号} 合同附页";
const defaultAttachmentFooterText = "此处填写姓名电话";
const defaultAttachmentColorUnitReplacementText = [
  "ctns=箱",
  "ctn=箱",
  "each=各",
  "cards=卡",
  "card=卡",
  "rolls=卷",
  "roll=卷",
  "bales=包",
  "bale=包",
  "bags=袋",
  "bag=袋",
  "pcs=扎",
].join("\n");

type SettingsSectionId = "display" | "inboundTemplates" | "attachment" | "documentImages" | "assets" | "factories" | "customers" | "storage";

const settingsSections: Array<{ id: SettingsSectionId; label: string; icon: LucideIcon; group?: string }> = [
  { id: "display", label: "显示偏好", icon: SlidersHorizontal, group: "个人偏好" },
  { id: "inboundTemplates", label: "进仓单模板", icon: Warehouse },
  { id: "attachment", label: "合同附页", icon: Files },
  { id: "documentImages", label: "图片清晰度", icon: ScanLine },
  { id: "assets", label: "图形资产", icon: Images, group: "基础资料" },
  { id: "factories", label: "厂商信息", icon: Factory },
  { id: "customers", label: "客户信息", icon: Users },
  { id: "storage", label: "系统存储", icon: HardDrive, group: "系统管理" },
];

function formatColorUnitReplacements(replacements: Record<string, string> | undefined): string {
  const entries = Object.entries(replacements || {});
  return entries.length ? entries.map(([src, dst]) => `${src}=${dst}`).join("\n") : defaultAttachmentColorUnitReplacementText;
}

function parseColorUnitReplacementText(text: string): Record<string, string> {
  const output: Record<string, string> = {};
  const invalidLines: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) {
      continue;
    }
    const separatorIndex = trimmed.indexOf("=");
    if (separatorIndex <= 0 || separatorIndex === trimmed.length - 1) {
      invalidLines.push(trimmed);
      continue;
    }
    const src = trimmed.slice(0, separatorIndex).trim();
    const dst = trimmed.slice(separatorIndex + 1).trim();
    if (!src || !dst) {
      invalidLines.push(trimmed);
      continue;
    }
    output[src] = dst;
  }
  if (invalidLines.length) {
    throw new Error(`颜色清单单位格式错误：${invalidLines.join("；")}`);
  }
  return output;
}

export function BusinessSettingsConsole() {
  const [apiBaseUrl] = useState(defaultApiBaseUrl);
  const [activeSettingsSection, setActiveSettingsSection] = useState<SettingsSectionId>("display");
  const [attachmentHeaderTemplate, setAttachmentHeaderTemplate] = useState(defaultAttachmentHeaderTemplate);
  const [attachmentHeaderFont, setAttachmentHeaderFont] = useState("宋体");
  const [attachmentHeaderSizePt, setAttachmentHeaderSizePt] = useState(12);
  const [attachmentHeaderBold, setAttachmentHeaderBold] = useState(true);
  const [attachmentFooterText, setAttachmentFooterText] = useState(defaultAttachmentFooterText);
  const [attachmentFooterFont, setAttachmentFooterFont] = useState("宋体");
  const [attachmentFooterSizePt, setAttachmentFooterSizePt] = useState(12);
  const [attachmentFooterBold, setAttachmentFooterBold] = useState(true);
  const [attachmentFooterShowPageNumber, setAttachmentFooterShowPageNumber] = useState(true);
  const [attachmentColorUnitReplacementText, setAttachmentColorUnitReplacementText] = useState(
    defaultAttachmentColorUnitReplacementText,
  );
  const [piDocumentImageQuality, setPiDocumentImageQuality] = useState(20);
  const [attachmentDocumentImageQuality, setAttachmentDocumentImageQuality] = useState(80);
  const [inboundOrderSalesperson, setInboundOrderSalesperson] = useState("");
  const [inboundOrderContactPhone, setInboundOrderContactPhone] = useState("");
  const [inboundOrderTemplateId, setInboundOrderTemplateId] = useState<BusinessSettings["inbound_order_template_id"]>("warehouse-2026");
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [status, setStatus] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useDatabaseMutationGuard();
  const initialSettingsDraft = currentSettingsDraft();
  const settingsBaselineDraftRef = useRef(initialSettingsDraft);
  const settingsBaselineRef = useRef(settingsDraftSnapshot(initialSettingsDraft));
  const settingsCurrentSnapshotRef = useRef(currentSettingsSnapshot());
  const settingsDraftRef = useRef(initialSettingsDraft);
  const settingsEditRevisionRef = useRef(0);
  const settingsSavingRef = useRef(false);
  const activeSettingsMutationsRef = useRef<Set<Promise<unknown>>>(new Set());
  const { requestLeave } = useBusinessLeaveProtection();
  settingsDraftRef.current = currentSettingsDraft();
  settingsCurrentSnapshotRef.current = settingsDraftSnapshot(settingsDraftRef.current);

  useBusinessLeaveParticipant({
    id: "business-settings",
    label: "业务设置",
    isDirty: () => settingsCurrentSnapshotRef.current !== settingsBaselineRef.current,
    isSaving: () => settingsSavingRef.current || activeSettingsMutationsRef.current.size > 0,
    save: flushBusinessSettingsBeforeLeave,
    discard: discardBusinessSettingsChanges,
  });

  function currentSettingsSnapshot(): string {
    return settingsDraftSnapshot(currentSettingsDraft());
  }

  function currentSettingsDraft(): SettingsDraftSnapshotInput {
    return {
      attachmentHeaderTemplate,
      attachmentHeaderFont,
      attachmentHeaderSizePt,
      attachmentHeaderBold,
      attachmentFooterText,
      attachmentFooterFont,
      attachmentFooterSizePt,
      attachmentFooterBold,
      attachmentFooterShowPageNumber,
      attachmentColorUnitReplacementText,
      piDocumentImageQuality,
      attachmentDocumentImageQuality,
      inboundOrderSalesperson,
      inboundOrderContactPhone,
      inboundOrderTemplateId,
    };
  }

  function markSettingsEdited(patch: Partial<SettingsDraftSnapshotInput>) {
    settingsEditRevisionRef.current += 1;
    const nextDraft = { ...settingsDraftRef.current, ...patch };
    settingsDraftRef.current = nextDraft;
    settingsCurrentSnapshotRef.current = settingsDraftSnapshot(nextDraft);
  }

  function runSettingsMutation<T>(input: {
    pendingTitle: string;
    successTitle: string;
    action: string;
    objectType: string;
    objectId?: string;
  }, request: () => Promise<T>): Promise<T> {
    if (!storageMutation.ensureWritable()) {
      return Promise.reject(new Error(storageMutation.reason || "系统当前为只读模式"));
    }
    const operation = businessNotice.run({
      pending: {
        title: input.pendingTitle,
        operation: {
          action: input.action,
          objectType: input.objectType,
          objectId: input.objectId,
          actorAccountId: "admin-1",
        },
      },
      success: { title: input.successTitle },
    }, request);
    activeSettingsMutationsRef.current.add(operation);
    void operation.then(
      () => activeSettingsMutationsRef.current.delete(operation),
      () => activeSettingsMutationsRef.current.delete(operation),
    );
    return operation;
  }

  useEffect(() => {
    let mounted = true;
    const revisionBeforeLoad = settingsEditRevisionRef.current;
    void fetchBusinessSettings({ apiBaseUrl })
      .then((settings) => {
        if (!mounted) {
          return;
        }
        applySettingsResponse(settings, settingsEditRevisionRef.current === revisionBeforeLoad);
        setSettingsLoaded(true);
        setStatus("");
      })
      .catch((caught) => {
        if (!mounted) {
          return;
        }
        setError(caught instanceof Error ? caught.message : "设置读取失败");
        setStatus("设置读取失败");
      });
    return () => {
      mounted = false;
    };
  }, [apiBaseUrl]);

  async function persistSettings(successStatus: string, throwOnFailure = false) {
    const draftToSave = settingsDraftRef.current;
    const revisionToSave = settingsEditRevisionRef.current;
    const baseline = settingsBaselineDraftRef.current;
    const contactOnly = usesStaffLogin() && (
      draftToSave.inboundOrderSalesperson !== baseline.inboundOrderSalesperson ||
      draftToSave.inboundOrderContactPhone !== baseline.inboundOrderContactPhone ||
      successStatus === "进仓单联系方式已保存"
    );
    settingsSavingRef.current = true;
    setSaving(true);
    setError(null);
    setStatus("正在保存设置");
    try {
      const output = await runSettingsMutation(
        {
          pendingTitle: "正在保存设置",
          successTitle: successStatus,
          action: "settings.save",
          objectType: "business-settings",
        },
        () => saveBusinessSettings({
          apiBaseUrl,
          contactOnly,
          attachmentHeaderTemplate: draftToSave.attachmentHeaderTemplate,
          attachmentHeaderFont: draftToSave.attachmentHeaderFont,
          attachmentHeaderSizePt: draftToSave.attachmentHeaderSizePt,
          attachmentHeaderBold: draftToSave.attachmentHeaderBold,
          attachmentFooterText: draftToSave.attachmentFooterText,
          attachmentFooterFont: draftToSave.attachmentFooterFont,
          attachmentFooterSizePt: draftToSave.attachmentFooterSizePt,
          attachmentFooterBold: draftToSave.attachmentFooterBold,
          attachmentFooterShowPageNumber: draftToSave.attachmentFooterShowPageNumber,
          piDocumentImageQuality: draftToSave.piDocumentImageQuality,
          attachmentDocumentImageQuality: draftToSave.attachmentDocumentImageQuality,
          inboundOrderSalesperson: draftToSave.inboundOrderSalesperson,
          inboundOrderContactPhone: draftToSave.inboundOrderContactPhone,
          inboundOrderTemplateId: draftToSave.inboundOrderTemplateId,
          attachmentColorUnitReplacements: parseColorUnitReplacementText(draftToSave.attachmentColorUnitReplacementText),
        }),
      );
      const savedDraft = settingsDraftFromResponse(output);
      const savedSnapshot = settingsSnapshotFromResponse(output);
      settingsBaselineDraftRef.current = savedDraft;
      settingsBaselineRef.current = savedSnapshot;
      if (settingsEditRevisionRef.current === revisionToSave) {
        if (contactOnly) {
          applySettingsDraft({ ...draftToSave, inboundOrderSalesperson: savedDraft.inboundOrderSalesperson,
            inboundOrderContactPhone: savedDraft.inboundOrderContactPhone });
        } else applySettingsDraft(savedDraft);
      }
      setStatus(successStatus);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "设置保存失败");
      setStatus("设置保存失败");
      if (throwOnFailure) {
        throw caught;
      }
    } finally {
      settingsSavingRef.current = false;
      setSaving(false);
    }
  }

  async function flushBusinessSettingsBeforeLeave() {
    await Promise.allSettled([...activeSettingsMutationsRef.current]);
    if (settingsCurrentSnapshotRef.current === settingsBaselineRef.current) {
      return;
    }
    await persistSettings("设置已保存", true);
  }

  function discardBusinessSettingsChanges() {
    settingsEditRevisionRef.current += 1;
    applySettingsDraft(settingsBaselineDraftRef.current);
    setError(null);
    setStatus("已放弃未保存修改");
  }

  function applySettingsResponse(settings: BusinessSettings, replaceDraft = true) {
    const nextDraft = settingsDraftFromResponse(settings);
    settingsBaselineDraftRef.current = nextDraft;
    settingsBaselineRef.current = settingsDraftSnapshot(nextDraft);
    if (!replaceDraft) {
      return;
    }
    applySettingsDraft(nextDraft);
  }

  function applySettingsDraft(nextDraft: SettingsDraftSnapshotInput) {
    setAttachmentHeaderTemplate(nextDraft.attachmentHeaderTemplate);
    setAttachmentHeaderFont(nextDraft.attachmentHeaderFont);
    setAttachmentHeaderSizePt(nextDraft.attachmentHeaderSizePt);
    setAttachmentHeaderBold(nextDraft.attachmentHeaderBold);
    setAttachmentFooterText(nextDraft.attachmentFooterText);
    setAttachmentFooterFont(nextDraft.attachmentFooterFont);
    setAttachmentFooterSizePt(nextDraft.attachmentFooterSizePt);
    setAttachmentFooterBold(nextDraft.attachmentFooterBold);
    setAttachmentFooterShowPageNumber(nextDraft.attachmentFooterShowPageNumber);
    setAttachmentColorUnitReplacementText(nextDraft.attachmentColorUnitReplacementText);
    setPiDocumentImageQuality(nextDraft.piDocumentImageQuality);
    setAttachmentDocumentImageQuality(nextDraft.attachmentDocumentImageQuality);
    setInboundOrderSalesperson(nextDraft.inboundOrderSalesperson);
    setInboundOrderContactPhone(nextDraft.inboundOrderContactPhone);
    setInboundOrderTemplateId(nextDraft.inboundOrderTemplateId);
    settingsDraftRef.current = nextDraft;
    settingsCurrentSnapshotRef.current = settingsDraftSnapshot(nextDraft);
  }

  async function handleAttachmentHeaderFooterSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await persistSettings("附页页眉页脚已保存");
  }

  async function handleColorUnitReplacementsSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await persistSettings("颜色清单单位已保存");
  }

  async function handleDocumentImageQualitySave() {
    const draftToSave = settingsDraftRef.current;
    const revisionToSave = settingsEditRevisionRef.current;
    settingsSavingRef.current = true;
    setSaving(true);
    setError(null);
    setStatus("正在保存图片清晰度");
    try {
      const output = await runSettingsMutation(
        {
          pendingTitle: "正在保存图片清晰度",
          successTitle: "图片清晰度已保存",
          action: "settings.document-image-quality.save",
          objectType: "business-settings",
          objectId: "document-image-quality",
        },
        () => saveDocumentImageQualitySettings({
          apiBaseUrl,
          piPercentage: draftToSave.piDocumentImageQuality,
          attachmentPercentage: draftToSave.attachmentDocumentImageQuality,
        }),
      );
      updateDocumentImageQualityBaseline(output, draftToSave, revisionToSave);
      setStatus("图片清晰度已保存");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图片清晰度保存失败");
      setStatus("图片清晰度保存失败");
    } finally {
      settingsSavingRef.current = false;
      setSaving(false);
    }
  }

  function updateDocumentImageQualityBaseline(
    settings: BusinessSettings,
    draftToSave: SettingsDraftSnapshotInput,
    revisionToSave: number,
  ) {
    const baselineDraft = settingsDraftFromResponse(settings);
    settingsBaselineDraftRef.current = baselineDraft;
    settingsBaselineRef.current = settingsDraftSnapshot(baselineDraft);
    const currentDraft = settingsDraftRef.current;
    const requestStillCurrent = settingsEditRevisionRef.current === revisionToSave;
    const nextDraft = {
      ...currentDraft,
      piDocumentImageQuality: requestStillCurrent
        ? settings.pi_document_image_quality
        : currentDraft.piDocumentImageQuality === draftToSave.piDocumentImageQuality
          ? settings.pi_document_image_quality
          : currentDraft.piDocumentImageQuality,
      attachmentDocumentImageQuality: requestStillCurrent
        ? settings.attachment_document_image_quality
        : currentDraft.attachmentDocumentImageQuality === draftToSave.attachmentDocumentImageQuality
          ? settings.attachment_document_image_quality
          : currentDraft.attachmentDocumentImageQuality,
    };
    settingsDraftRef.current = nextDraft;
    settingsCurrentSnapshotRef.current = settingsDraftSnapshot(nextDraft);
    setPiDocumentImageQuality(nextDraft.piDocumentImageQuality);
    setAttachmentDocumentImageQuality(nextDraft.attachmentDocumentImageQuality);
  }

  function renderActiveSettingsPanel() {
    switch (activeSettingsSection) {
      case "display":
        return (
          <section className="settingsCenterPanel" aria-label="显示偏好">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">显示偏好</h2>
            </header>
            <DisplaySettingsConsole />
          </section>
        );
      case "inboundTemplates":
        return (
          <section className="settingsCenterPanel" aria-label="进仓单模板">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">进仓单模板</h2>
            </header>
            <div className="businessPanel settingsPanelBody inboundContacts">
              <div className="fieldGrid">
                <label>
                  <span>业务员姓名</span>
                  <input
                    value={inboundOrderSalesperson}
                    onChange={(event) => {
                      markSettingsEdited({ inboundOrderSalesperson: event.target.value });
                      setInboundOrderSalesperson(event.target.value);
                    }}
                  />
                </label>
                <label>
                  <span>业务员电话</span>
                  <input
                    value={inboundOrderContactPhone}
                    onChange={(event) => {
                      markSettingsEdited({ inboundOrderContactPhone: event.target.value });
                      setInboundOrderContactPhone(event.target.value);
                    }}
                  />
                </label>
              </div>
              <button type="button" disabled={!settingsLoaded || saving || storageMutation.blocked}
                onClick={() => void persistSettings("进仓单联系方式已保存")}>保存联系方式</button>
            </div>
            <InboundTemplateSettings
              key={JSON.stringify([settingsBaselineDraftRef.current.inboundOrderSalesperson, settingsBaselineDraftRef.current.inboundOrderContactPhone])}
              apiBaseUrl={apiBaseUrl}
              selectedId={inboundOrderTemplateId}
              savedId={settingsBaselineDraftRef.current.inboundOrderTemplateId}
              disabled={storageMutation.blocked || saving || !settingsLoaded ||
                (usesStaffLogin() && (!canManageStorage() ||
                  inboundOrderSalesperson !== settingsBaselineDraftRef.current.inboundOrderSalesperson ||
                  inboundOrderContactPhone !== settingsBaselineDraftRef.current.inboundOrderContactPhone))}
              saving={saving}
              onSelect={(id) => {
                markSettingsEdited({ inboundOrderTemplateId: id });
                setInboundOrderTemplateId(id);
              }}
              onSave={() => persistSettings("进仓单模板已保存")}
            />
          </section>
        );
      case "attachment":
        return (
          <section className="settingsCenterPanel" aria-label="合同附页">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">合同附页</h2>
            </header>
            <section className="businessPanel settingsPanelBody" aria-label="附页页眉页脚">
              <h2>附页页眉页脚</h2>
              <form onSubmit={handleAttachmentHeaderFooterSubmit}>
                <div className="attachmentHeaderFooterGrid">
                  <section className="attachmentHeaderFooterCard" aria-label="页眉">
                    <h3>页眉</h3>
                    <label>
                      <span>文字</span>
                      <input
                        value={attachmentHeaderTemplate}
                        onChange={(event) => {
                          markSettingsEdited({ attachmentHeaderTemplate: event.target.value });
                          setAttachmentHeaderTemplate(event.target.value);
                        }}
                      />
                    </label>
                    <div className="attachmentHeaderFooterInline">
                      <label>
                        <span>字体</span>
                        <input
                          value={attachmentHeaderFont}
                          onChange={(event) => {
                            markSettingsEdited({ attachmentHeaderFont: event.target.value });
                            setAttachmentHeaderFont(event.target.value);
                          }}
                        />
                      </label>
                      <label>
                        <span>字号</span>
                        <input
                          min={6}
                          step={0.5}
                          type="number"
                          value={attachmentHeaderSizePt}
                          onChange={(event) => {
                            const value = Number(event.target.value) || 12;
                            markSettingsEdited({ attachmentHeaderSizePt: value });
                            setAttachmentHeaderSizePt(value);
                          }}
                        />
                      </label>
                      <label className="settingsCheckboxLine">
                        <input
                          checked={attachmentHeaderBold}
                          type="checkbox"
                          onChange={(event) => {
                            markSettingsEdited({ attachmentHeaderBold: event.target.checked });
                            setAttachmentHeaderBold(event.target.checked);
                          }}
                        />
                        <span>加粗</span>
                      </label>
                    </div>
                  </section>
                  <section className="attachmentHeaderFooterCard" aria-label="页脚">
                    <h3>页脚</h3>
                    <label>
                      <span>右侧文字</span>
                      <input
                        value={attachmentFooterText}
                        onChange={(event) => {
                          markSettingsEdited({ attachmentFooterText: event.target.value });
                          setAttachmentFooterText(event.target.value);
                        }}
                      />
                    </label>
                    <div className="attachmentHeaderFooterInline">
                      <label>
                        <span>字体</span>
                        <input
                          value={attachmentFooterFont}
                          onChange={(event) => {
                            markSettingsEdited({ attachmentFooterFont: event.target.value });
                            setAttachmentFooterFont(event.target.value);
                          }}
                        />
                      </label>
                      <label>
                        <span>字号</span>
                        <input
                          min={6}
                          step={0.5}
                          type="number"
                          value={attachmentFooterSizePt}
                          onChange={(event) => {
                            const value = Number(event.target.value) || 12;
                            markSettingsEdited({ attachmentFooterSizePt: value });
                            setAttachmentFooterSizePt(value);
                          }}
                        />
                      </label>
                      <label className="settingsCheckboxLine">
                        <input
                          checked={attachmentFooterBold}
                          type="checkbox"
                          onChange={(event) => {
                            markSettingsEdited({ attachmentFooterBold: event.target.checked });
                            setAttachmentFooterBold(event.target.checked);
                          }}
                        />
                        <span>加粗</span>
                      </label>
                    </div>
                    <label className="settingsCheckboxLine">
                      <input
                        checked={attachmentFooterShowPageNumber}
                        type="checkbox"
                        onChange={(event) => {
                          markSettingsEdited({ attachmentFooterShowPageNumber: event.target.checked });
                          setAttachmentFooterShowPageNumber(event.target.checked);
                        }}
                      />
                      <span>左下角显示页码</span>
                    </label>
                  </section>
                </div>
                <div className="compactActionLine">
                  <button disabled={storageMutation.blocked || saving || !attachmentHeaderTemplate.trim() || !attachmentFooterText.trim()} title={storageMutation.blocked ? storageMutation.reason : undefined} type="submit">
                    {saving ? "保存中" : "保存附页页眉页脚"}
                  </button>
                  <span className="settingsPanelHint">{"{订单号}"} 自动带入本附页订单号。页眉居中，页码在左下角。</span>
                </div>
              </form>
            </section>
            {usesStaffLogin() ? (staffCan("contract.read") && <PersonalColors base={apiBaseUrl} disabled={storageMutation.blocked || !staffCan("contract.write")}/>) :
            <section className="businessPanel settingsPanelBody" aria-label="颜色清单单位汉化">
              <h2>颜色清单单位汉化</h2>
              <form onSubmit={handleColorUnitReplacementsSubmit}>
                <label>
                  <span>单位替换规则</span>
                  <textarea
                    className="settingsColorUnitTextarea"
                    rows={10}
                    value={attachmentColorUnitReplacementText}
                    onChange={(event) => {
                      markSettingsEdited({ attachmentColorUnitReplacementText: event.target.value });
                      setAttachmentColorUnitReplacementText(event.target.value);
                    }}
                  />
                </label>
                <div className="compactActionLine">
                  <button disabled={storageMutation.blocked || saving || !attachmentColorUnitReplacementText.trim()} title={storageMutation.blocked ? storageMutation.reason : undefined} type="submit">
                    {saving ? "保存中" : "保存颜色清单单位"}
                  </button>
                  <span className="settingsPanelHint">每行一条，如 rolls=卷。保存后用于新生成的附页。</span>
                </div>
              </form>
            </section>}
          </section>
        );
      case "documentImages":
        return (
          <section className="settingsCenterPanel" aria-label="图片清晰度">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">图片清晰度</h2>
            </header>
            <DocumentImageQualitySettings
              apiBaseUrl={apiBaseUrl}
              attachmentPercentage={attachmentDocumentImageQuality}
              piPercentage={piDocumentImageQuality}
              saving={saving || storageMutation.blocked}
              onAttachmentPercentageChange={(value) => {
                markSettingsEdited({ attachmentDocumentImageQuality: value });
                setAttachmentDocumentImageQuality(value);
              }}
              onPiPercentageChange={(value) => {
                markSettingsEdited({ piDocumentImageQuality: value });
                setPiDocumentImageQuality(value);
              }}
              onSave={handleDocumentImageQualitySave}
            />
          </section>
        );
      case "assets":
        return (
          <section className="settingsCenterPanel" aria-label="图形资产">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">图形资产</h2>
            </header>
            <ContractGraphicAssetSettingsConsole apiBaseUrl={apiBaseUrl} />
          </section>
        );
      case "factories":
        return (
          <section className="settingsCenterPanel" aria-label="厂商信息">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">厂商信息</h2>
            </header>
            <FactorySettingsConsole />
          </section>
        );
      case "customers":
        return (
          <section className="settingsCenterPanel" aria-label="客户信息管理">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">客户信息</h2>
            </header>
            <CustomerSettingsConsole apiBaseUrl={apiBaseUrl} />
          </section>
        );
      case "storage":
        if (!canManageStorage()) return null;
        return (
          <section className="settingsCenterPanel" aria-label="系统存储">
            <header className="settingsGroupHeader">
              <h2 className="settingsGroupTitle">系统存储</h2>
            </header>
            <StorageSettingsConsole apiBaseUrl={apiBaseUrl} />
          </section>
        );
      default:
        return null;
    }
  }

  function selectSettingsSection(sectionId: SettingsSectionId) {
    if (sectionId === activeSettingsSection) {
      return;
    }
    void requestLeave(() => setActiveSettingsSection(sectionId)).catch((caught) => {
      setError(caught instanceof Error ? caught.message : "设置分类无法切换");
    });
  }

  return (
    <div className="settingsPage">
      <section className="settingsCenterShell" aria-label="设置中心">
        <nav className="settingsCenterNav" aria-label="设置分类">
          {settingsSections.filter(section => section.id !== "storage" || canManageStorage()).map((section) => (
            <Fragment key={section.id}>
              {section.group && <div className="settingsNavGroup">{section.group}</div>}
              <button
                aria-pressed={activeSettingsSection === section.id}
                className={activeSettingsSection === section.id ? "settingsCenterNavItem settingsCenterNavItemActive" : "settingsCenterNavItem"}
                type="button"
                onClick={() => selectSettingsSection(section.id)}
              >
                <section.icon aria-hidden="true" size={16} />
                <strong>{section.label}</strong>
              </button>
            </Fragment>
          ))}
          {usesStaffLogin() && <><div className="settingsNavGroup">账号</div><StaffPassword /></>}
        </nav>
        {renderActiveSettingsPanel()}
      </section>
    </div>
  );
}

type SettingsDraftSnapshotInput = {
  attachmentHeaderTemplate: string;
  attachmentHeaderFont: string;
  attachmentHeaderSizePt: number;
  attachmentHeaderBold: boolean;
  attachmentFooterText: string;
  attachmentFooterFont: string;
  attachmentFooterSizePt: number;
  attachmentFooterBold: boolean;
  attachmentFooterShowPageNumber: boolean;
  attachmentColorUnitReplacementText: string;
  piDocumentImageQuality: number;
  attachmentDocumentImageQuality: number;
  inboundOrderSalesperson: string;
  inboundOrderContactPhone: string;
  inboundOrderTemplateId: BusinessSettings["inbound_order_template_id"];
};

function settingsDraftSnapshot(input: SettingsDraftSnapshotInput): string {
  return JSON.stringify({
    ...input,
    attachmentColorUnitReplacementText: input.attachmentColorUnitReplacementText.replace(/\r\n/g, "\n"),
  });
}

function settingsSnapshotFromResponse(settings: BusinessSettings): string {
  return settingsDraftSnapshot(settingsDraftFromResponse(settings));
}

function settingsDraftFromResponse(settings: BusinessSettings): SettingsDraftSnapshotInput {
  return {
    attachmentHeaderTemplate: settings.attachment_header_template || defaultAttachmentHeaderTemplate,
    attachmentHeaderFont: settings.attachment_header_font || "宋体",
    attachmentHeaderSizePt: settings.attachment_header_size_pt || 12,
    attachmentHeaderBold: settings.attachment_header_bold,
    attachmentFooterText: settings.attachment_footer_text || defaultAttachmentFooterText,
    attachmentFooterFont: settings.attachment_footer_font || "宋体",
    attachmentFooterSizePt: settings.attachment_footer_size_pt || 12,
    attachmentFooterBold: settings.attachment_footer_bold,
    attachmentFooterShowPageNumber: settings.attachment_footer_show_page_number,
    attachmentColorUnitReplacementText: formatColorUnitReplacements(settings.attachment_color_unit_replacements),
    piDocumentImageQuality: settings.pi_document_image_quality ?? 20,
    attachmentDocumentImageQuality: settings.attachment_document_image_quality ?? 80,
    inboundOrderSalesperson: settings.inbound_order_salesperson ?? "",
    inboundOrderContactPhone: settings.inbound_order_contact_phone ?? "",
    inboundOrderTemplateId: settings.inbound_order_template_id ?? "warehouse-2026",
  };
}
