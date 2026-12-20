"use client";

import { audiences, GraphicShareDialog } from "@/components/GraphicShareDialog";
import { canManageFactorySettings, canManageStorage, usesStaffLogin } from "@/lib/auth";

import { ChangeEvent, FormEvent, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { X } from "lucide-react";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import {
  BusinessDialog,
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  useFileReadGuard,
} from "@/components/page";
import { TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { durableFileReference, uploadDurableFile } from "@/lib/durableFileUpload";
import {
  applyFactoryRecognitionFields,
  createExternalApiCredential,
  createFactoryProfile,
  deleteFactoryAttachment,
  deleteFactoryProfile,
  setFactoryDisabled,
  disableExternalApiCredential,
  externalFactoryLookupEndpoint,
  externalFactoryLookupPostEndpoint,
  fetchAiVisionSettings,
  fetchExternalApiCredentials,
  fetchFactoryProfiles,
  rotateExternalApiCredential,
  saveAiVisionSettings,
  testAiVisionSettings,
  updateFactoryProfile,
  uploadAndRecognizeFactoryAttachment,
  type AiVisionSettings,
  type ExternalApiCredential,
  type FactoryProfile,
  type FactoryProfileInput,
  type FactoryRecognitionRun,
} from "@/lib/factories";
import { resolveRealFlowApiBaseUrl } from "@/lib/realFlow";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";

const defaultApiBaseUrl = resolveRealFlowApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);

type FactoryFieldKey = keyof FactoryProfileInput;

const factoryEditableFields: Array<{
  key: FactoryFieldKey;
  label: string;
  width: number;
  minWidth: number;
  maxWidth: number;
  required?: boolean;
}> = [
  { key: "short_name", label: "厂商简称", width: 110, minWidth: 80, maxWidth: 220, required: true },
  { key: "full_name", label: "厂商全称", width: 180, minWidth: 120, maxWidth: 360 },
  { key: "production_address", label: "生产地址", width: 220, minWidth: 140, maxWidth: 460 },
  { key: "unified_social_credit_code", label: "社会统一信用代码", width: 170, minWidth: 130, maxWidth: 260 },
  { key: "payment_name", label: "收款名称", width: 170, minWidth: 120, maxWidth: 320 },
  { key: "bank_account", label: "银行账号", width: 160, minWidth: 120, maxWidth: 280 },
  { key: "bank_name", label: "开户银行", width: 180, minWidth: 120, maxWidth: 340 },
  { key: "invoice_product_name", label: "开票品名", width: 140, minWidth: 90, maxWidth: 260 },
  { key: "invoice_address", label: "开票地址", width: 220, minWidth: 140, maxWidth: 420 },
  { key: "invoice_unit", label: "开票单位", width: 180, minWidth: 120, maxWidth: 360 },
];

const factoryColumns: BusinessTableColumn[] = [
  { key: "select", label: "选择", width: 42, minWidth: 40, maxWidth: 70, locked: true },
  ...factoryEditableFields.map((field) => ({
    key: String(field.key),
    label: field.label,
    width: field.width,
    minWidth: field.minWidth,
    maxWidth: field.maxWidth,
  })),
  { key: "attachments", label: "附件", width: 260, minWidth: 180, maxWidth: 460 },
  { key: "sharing", label: "共享", width: 170, minWidth: 140, maxWidth: 260 },
  { key: "actions", label: "操作", width: 164, minWidth: 138, maxWidth: 240 },
  { key: "creator", label: "创建人", width: 100, minWidth: 80, maxWidth: 220 },
];

type FactoryTableRow = {
  rowKey: string;
  renderCell: (columnKey: string) => ReactNode;
};

const factoryDataColumns: Array<BusinessDataTableColumn<FactoryTableRow>> = factoryColumns.map((column) => ({
  ...column,
  cell: (row, columnKey) => row.renderCell(columnKey),
}));

const factoryEditableFieldByKey = new Map(
  factoryEditableFields.map((field) => [String(field.key), field]),
);

const emptyFactoryDraft: FactoryProfileInput = {
  short_name: "",
  full_name: "",
  production_address: "",
  unified_social_credit_code: "",
  payment_name: "",
  bank_account: "",
  bank_name: "",
  invoice_product_name: "",
  invoice_address: "",
  invoice_unit: "",
};

const emptyAiSettings: AiVisionSettings = {
  provider: "智谱 GLM",
  base_url: "https://open.bigmodel.cn/api/paas/v4",
  model: "glm-4.6v",
  api_key: null,
  api_key_masked: "",
  system_prompt: "",
};

const macroCode = `Option Explicit

Private Const BASE_URL As String = "${defaultApiBaseUrl}"
Private Const TOKEN As String = "把设置里生成的外部查询凭证粘贴到这里"

Public Function 工厂信息(ByVal 工厂名称 As String, ByVal 字段编号 As Integer) As String
    On Error GoTo ErrorHandler
    Dim http As Object
    Dim body As String
    Set http = CreateObject("MSXML2.XMLHTTP")
    body = "{""name"":""" & JsonEscape(CStr(工厂名称)) & """,""field"":""" & CStr(字段编号) & """}"
    http.Open "POST", BASE_URL & "/external/factory-profile/lookup", False
    http.setRequestHeader "Authorization", "Bearer " & TOKEN
    http.setRequestHeader "Content-Type", "application/json; charset=utf-8"
    http.Send body
    If http.Status = 200 Then
        工厂信息 = http.responseText
    ElseIf http.Status = 401 Or http.Status = 403 Then
        工厂信息 = "#凭证无效"
    ElseIf http.Status = 404 Then
        工厂信息 = "#未找到厂商"
    ElseIf http.Status = 409 Then
        工厂信息 = "#匹配多个厂商"
    Else
        工厂信息 = "#厂商接口错误"
    End If
    Exit Function
ErrorHandler:
    工厂信息 = "#厂商接口不可用"
End Function

Private Function JsonEscape(ByVal text As String) As String
    Dim result As String
    result = Replace(text, "\\", "\\\\")
    result = Replace(result, """", "\\"")
    JsonEscape = result
End Function`;

function editable(factory: FactoryProfile) {
  return factory.status !== "disabled" && (factory.can_manage ?? !usesStaffLogin());
}

export function FactorySettingsConsole() {
  const [apiBaseUrl] = useState(defaultApiBaseUrl);
  const [query, setQuery] = useState("");
  const [factories, setFactories] = useState<FactoryProfile[]>([]);
  const [checked, setChecked] = useState<string[]>([]);
  const [sharing, setSharing] = useState<string[]>();
  const [action, setAction] = useState<{ factory: FactoryProfile; label: "停用" | "恢复" | "删除" }>();
  const [appliedQuery, setAppliedQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [drafts, setDrafts] = useState<Record<string, FactoryProfileInput>>({});
  const [newFactory, setNewFactory] = useState<FactoryProfileInput>(emptyFactoryDraft);
  const [credentials, setCredentials] = useState<ExternalApiCredential[]>([]);
  const [credentialName, setCredentialName] = useState("Excel 工厂信息查询");
  const [latestToken, setLatestToken] = useState("");
  const [aiSettings, setAiSettings] = useState<AiVisionSettings>(emptyAiSettings);
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [showApiKey, setShowApiKey] = useState(false);
  const [pendingRecognition, setPendingRecognition] = useState<FactoryRecognitionRun | null>(null);
  const [selectedConflictFields, setSelectedConflictFields] = useState<Record<string, boolean>>({});
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const businessNotice = useBusinessNotice({ status, error });
  const storageFile = useFileReadGuard();
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const factoryBaselinesRef = useRef<Record<string, string>>({});
  const factoryBaselineDraftsRef = useRef<Record<string, FactoryProfileInput>>({});
  const aiSettingsBaselineRef = useRef(aiSettingsDraftSignature(emptyAiSettings, "", ""));
  const aiSettingsBaselineDraftRef = useRef(emptyAiSettings);
  const apiKeyBaselineRef = useRef("");
  const reloadRevisionRef = useRef(0);
  const activeFactoryMutationsRef = useRef<Set<Promise<unknown>>>(new Set());
  const factoriesRef = useRef(factories);
  const draftsRef = useRef(drafts);
  const newFactoryRef = useRef(newFactory);
  const aiSettingsRef = useRef(aiSettings);
  const apiKeyDraftRef = useRef(apiKeyDraft);
  const showApiKeyRef = useRef(showApiKey);
  factoriesRef.current = factories;
  draftsRef.current = drafts;
  newFactoryRef.current = newFactory;
  aiSettingsRef.current = aiSettings;
  apiKeyDraftRef.current = apiKeyDraft;
  showApiKeyRef.current = showApiKey;
  const { requestLeave } = useBusinessLeaveProtection();

  useBusinessLeaveParticipant({
    id: "factory-settings",
    label: "厂商与 AI 设置",
    isDirty: () => dirtyFactoryIds().length > 0 || isValidNewFactoryDraft() || isAiSettingsDirty(),
    isSaving: () => activeFactoryMutationsRef.current.size > 0,
    save: flushFactorySettingsBeforeLeave,
  });

  function runFactoryMutation<T>(input: {
    pendingTitle: string;
    successTitle: string;
    action: string;
    objectType: string;
    objectId?: string;
    requiresFiles?: boolean;
  }, request: () => Promise<T>): Promise<T> {
    const guard = input.requiresFiles ? fileMutation : storageMutation;
    if (!guard.ensureWritable()) {
      return Promise.reject(new Error(guard.reason || "系统当前为只读模式"));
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
    activeFactoryMutationsRef.current.add(operation);
    void operation.then(
      () => activeFactoryMutationsRef.current.delete(operation),
      () => activeFactoryMutationsRef.current.delete(operation),
    );
    return operation;
  }

  useEffect(() => {
    void reloadAll();
  }, []);

  async function reloadAll(
    nextQuery = query,
    { preserveUnsavedDrafts = false, start = offset }: { preserveUnsavedDrafts?: boolean; start?: number } = {},
  ) {
    const reloadRevision = reloadRevisionRef.current + 1;
    reloadRevisionRef.current = reloadRevision;
    setBusy(true);
    setError(null);
    try {
      const factoryList = await fetchFactoryProfiles({ apiBaseUrl, query: nextQuery, offset: start, includeDisabled: usesStaffLogin() && canManageStorage() });
      if (reloadRevisionRef.current !== reloadRevision) {
        return;
      }
      const currentDrafts = draftsRef.current;
      const currentFactoryBaselines = factoryBaselineDraftsRef.current;
      const refreshedDrafts = Object.fromEntries(
        factoryList.factories.map((factory) => [factory.id, factoryToInput(factory)]),
      );
      const nextDrafts = Object.fromEntries(
        factoryList.factories.map((factory) => {
          const refreshedDraft = refreshedDrafts[factory.id];
          const currentDraft = currentDrafts[factory.id];
          const baselineDraft = currentFactoryBaselines[factory.id];
          return [
            factory.id,
            preserveUnsavedDrafts && editable(factory) && currentDraft && baselineDraft
              ? mergeFactoryDraftWithRefreshed(baselineDraft, currentDraft, refreshedDraft)
              : refreshedDraft,
          ];
        }),
      );
      setAppliedQuery(nextQuery);
      setOffset(start);
      setTotal(factoryList.total);
      setChecked([]);
      setFactories(factoryList.factories);
      setDrafts(nextDrafts);
      factoriesRef.current = factoryList.factories;
      draftsRef.current = nextDrafts;
      factoryBaselineDraftsRef.current = refreshedDrafts;
      factoryBaselinesRef.current = Object.fromEntries(
        Object.entries(refreshedDrafts).map(([factoryId, draft]) => [factoryId, factoryDraftSignature(draft)]),
      );
      setStatus("");
      if (!canManageFactorySettings()) return;
      const [credentialsResult, aiResult] = await Promise.allSettled([
        fetchExternalApiCredentials({ apiBaseUrl }),
        fetchAiVisionSettings({ apiBaseUrl }),
      ]);
      if (reloadRevisionRef.current !== reloadRevision) return;
      if (credentialsResult.status === "fulfilled") setCredentials(credentialsResult.value.credentials);
      else setError(userFacingErrorMessage(credentialsResult.reason, { action: "读取外部查询凭证" }));
      if (aiResult.status === "rejected") {
        setError(userFacingErrorMessage(aiResult.reason, { action: "读取 AI 设置" }));
        return;
      }
      const settings = aiResult.value;
      const currentAiSettings = aiSettingsRef.current;
      const currentAiBaseline = aiSettingsBaselineDraftRef.current;
      const currentApiKeyDraft = apiKeyDraftRef.current;
      const currentApiKeyBaseline = apiKeyBaselineRef.current;
      const currentShowApiKey = showApiKeyRef.current;
      const nextAiSettings = preserveUnsavedDrafts
        ? mergeAiSettingsWithRefreshed(currentAiBaseline, currentAiSettings, settings)
        : settings;
      const apiKeyWasEdited = currentApiKeyDraft !== currentApiKeyBaseline;
      const preserveApiKeyDraft = preserveUnsavedDrafts && (apiKeyWasEdited || currentShowApiKey);
      const nextApiKeyDraft = preserveApiKeyDraft ? currentApiKeyDraft : settings.api_key_masked || "";
      const nextApiKeyBaseline = preserveUnsavedDrafts && currentShowApiKey && !apiKeyWasEdited
        ? currentApiKeyBaseline
        : settings.api_key_masked || "";
      setAiSettings(nextAiSettings);
      aiSettingsRef.current = nextAiSettings;
      setApiKeyDraft(nextApiKeyDraft);
      apiKeyDraftRef.current = nextApiKeyDraft;
      apiKeyBaselineRef.current = nextApiKeyBaseline;
      aiSettingsBaselineDraftRef.current = settings;
      aiSettingsBaselineRef.current = aiSettingsDraftSignature(
        settings,
        nextApiKeyBaseline,
        nextApiKeyBaseline,
      );
      if (!preserveUnsavedDrafts) {
        setShowApiKey(false);
        showApiKeyRef.current = false;
      }

    } catch (caught) {
      if (reloadRevisionRef.current !== reloadRevision) {
        return;
      }
      setError(userFacingErrorMessage(caught, { action: "读取厂商设置" }));
      setStatus("厂商设置读取失败");
    } finally {
      if (reloadRevisionRef.current === reloadRevision) {
        setBusy(false);
      }
    }
  }

  function reloadFactorySettings(start?: number) {
    void requestLeave(() => reloadAll(start === undefined ? query : appliedQuery, { start: start ?? 0 })).catch((caught) => {
      setError(userFacingErrorMessage(caught, { action: "读取厂商设置" }));
    });
  }

  async function handleCreateFactory() {
    try {
      await persistNewFactoryDraft();
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "新增厂商信息" }));
    }
  }

  async function persistNewFactoryDraft(): Promise<FactoryProfile> {
    if (!isValidNewFactoryDraft()) {
      throw new Error("新增厂商必须填写厂商简称");
    }
    const payload = { ...newFactoryRef.current };
    const payloadSignature = factoryDraftSignature(payload);
    setBusy(true);
    setError(null);
    try {
      const saved = await runFactoryMutation(
        {
          pendingTitle: "正在新增厂商信息",
          successTitle: "厂商信息已新增",
          action: "factory.create",
          objectType: "factory",
          objectId: payload.short_name.trim() || undefined,
        },
        () => createFactoryProfile({ apiBaseUrl, payload }),
      );
      const savedDraft = factoryToInput(saved);
      setTotal(count => count + 1);
      const nextFactories = [...factoriesRef.current.filter((factory) => factory.id !== saved.id), saved];
      const nextDrafts = { ...draftsRef.current, [saved.id]: savedDraft };
      const currentNewFactory = newFactoryRef.current;
      const currentSignature = factoryDraftSignature(currentNewFactory);
      const nextNewFactory = currentSignature === payloadSignature ? emptyFactoryDraft : currentNewFactory;
      factoriesRef.current = nextFactories;
      draftsRef.current = nextDrafts;
      newFactoryRef.current = nextNewFactory;
      setNewFactory(nextNewFactory);
      setFactories(nextFactories);
      setDrafts(nextDrafts);
      factoryBaselineDraftsRef.current[saved.id] = savedDraft;
      factoryBaselinesRef.current[saved.id] = factoryDraftSignature(savedDraft);
      setStatus("厂商信息已新增");
      return saved;
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveFactory(factoryId: string) {
    try {
      await persistFactoryDraft(factoryId);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "保存厂商信息" }));
    }
  }

  async function persistFactoryDraft(factoryId: string): Promise<FactoryProfile> {
    const currentPayload = draftsRef.current[factoryId];
    if (!currentPayload?.short_name.trim()) {
      throw new Error("厂商简称不能为空");
    }
    const payload = { ...currentPayload };
    const payloadSignature = factoryDraftSignature(payload);
    setBusy(true);
    setError(null);
    try {
      const saved = await runFactoryMutation(
        {
          pendingTitle: "正在保存厂商信息",
          successTitle: "厂商信息已保存",
          action: "factory.update",
          objectType: "factory",
          objectId: factoryId,
        },
        () => updateFactoryProfile({ apiBaseUrl, factoryId, payload }),
      );
      const savedDraft = factoryToInput(saved);
      const currentDraft = draftsRef.current[factoryId] ?? payload;
      const currentSignature = factoryDraftSignature(currentDraft);
      const nextDraft = currentSignature === payloadSignature
        ? savedDraft
        : mergeFactoryDraftWithRefreshed(payload, currentDraft, savedDraft);
      const nextFactories = factoriesRef.current.map((factory) => factory.id === factoryId ? saved : factory);
      const nextDrafts = { ...draftsRef.current, [factoryId]: nextDraft };
      factoriesRef.current = nextFactories;
      draftsRef.current = nextDrafts;
      setFactories(nextFactories);
      setDrafts(nextDrafts);
      factoryBaselineDraftsRef.current[factoryId] = savedDraft;
      factoryBaselinesRef.current[factoryId] = factoryDraftSignature(savedDraft);
      setStatus("厂商信息已保存");
      return saved;
    } finally {
      setBusy(false);
    }
  }

  async function confirmAction() {
    if (!action || busy) return;
    const {factory, label} = action;
    const factoryId = factory.id;
    setBusy(true);
    setError(null);
    try {
      await runFactoryMutation({
        pendingTitle: "正在" + label + "工厂", successTitle: "工厂已" + label,
        action: label === "删除" ? "factory.delete" : label === "停用" ? "factory.disable" : "factory.enable",
        objectType: "factory", objectId: factoryId,
      }, () => label === "删除" ? deleteFactoryProfile({ apiBaseUrl, factoryId })
        : setFactoryDisabled(apiBaseUrl, factoryId, label === "停用"));
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true,
        start: label === "删除" && factories.length === 1 ? Math.max(0, offset - 100) : offset });
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: label + "工厂" }));
    } finally {
      setAction(undefined);
      setBusy(false);
    }
  }

  async function handleAttachmentUpload(factoryId: string, event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!files.length) return;
    setBusy(true);
    setError(null);
    try {
      const { latestConflict, autoAppliedCount } = await runFactoryMutation(
        {
          pendingTitle: `正在上传并识别 ${files.length} 个厂商附件`,
          successTitle: "厂商附件识别已完成",
          action: "factory.attachment.upload",
          objectType: "factory",
          objectId: factoryId,
          requiresFiles: true,
        },
        async () => {
          let latestConflict: FactoryRecognitionRun | null = null;
          let autoAppliedCount = 0;
          const uploadedFiles = await Promise.all(
            files.map((file) => {
              const clientUploadId = `factory-attachment-${crypto.randomUUID()}`;
              return uploadDurableFile({
                apiBaseUrl,
                actorId: "authenticated-operator",
                uploadKind: "factory_attachment",
                owner: {
                  objectType: "factory",
                  objectId: factoryId,
                  role: "attachment",
                  linkKey: clientUploadId,
                },
                file,
                clientUploadId,
              });
            }),
          );
          for (const uploaded of uploadedFiles) {
            const result = await uploadAndRecognizeFactoryAttachment({
              apiBaseUrl,
              factoryId,
              payload: {
                durable_file_ref: durableFileReference(uploaded),
              },
            });
            autoAppliedCount += Object.keys(result.auto_applied_fields ?? {}).length;
            if (result.conflict_fields.length) {
              latestConflict = result;
            }
          }
          return { latestConflict, autoAppliedCount };
        },
      );
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      if (latestConflict) {
        openRecognitionConflict(latestConflict);
        setStatus("AI 识别完成，部分字段需要确认");
      } else {
        setStatus(autoAppliedCount ? `AI 识别完成，已自动填入 ${autoAppliedCount} 个空字段` : "AI 识别完成，没有需要更新的字段");
      }
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "上传并识别厂商附件" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteAttachment(factoryId: string, attachmentId: string) {
    setBusy(true);
    setError(null);
    try {
      await runFactoryMutation(
        {
          pendingTitle: "正在删除厂商附件",
          successTitle: "厂商附件已删除",
          action: "factory.attachment.delete",
          objectType: "factory-attachment",
          objectId: attachmentId,
          requiresFiles: true,
        },
        () => deleteFactoryAttachment({ apiBaseUrl, factoryId, attachmentId }),
      );
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      setStatus("厂商附件已删除，已确认资料不回滚");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "删除厂商附件" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleAiSettingsSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      await persistAiSettingsDraft();
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "保存 AI 识图设置" }));
    }
  }

  async function persistAiSettingsDraft(): Promise<AiVisionSettings> {
    const currentSettings = { ...aiSettingsRef.current };
    const currentApiKeyDraft = apiKeyDraftRef.current;
    const payloadSignature = aiSettingsEditableSignature(currentSettings, currentApiKeyDraft);
    setBusy(true);
    setError(null);
    try {
      const payload: Partial<AiVisionSettings> = {
        provider: currentSettings.provider,
        base_url: currentSettings.base_url,
        model: currentSettings.model,
        system_prompt: currentSettings.system_prompt,
      };
      if (currentApiKeyDraft !== apiKeyBaselineRef.current) {
        payload.api_key = currentApiKeyDraft;
      }
      const saved = await runFactoryMutation(
        {
          pendingTitle: "正在保存 AI 识图设置",
          successTitle: "AI 识图设置已保存",
          action: "ai-vision.settings.save",
          objectType: "ai-vision-settings",
        },
        () => saveAiVisionSettings({ apiBaseUrl, payload }),
      );
      const currentDraftSettings = aiSettingsRef.current;
      const currentDraftApiKey = apiKeyDraftRef.current;
      const currentSignature = aiSettingsEditableSignature(currentDraftSettings, currentDraftApiKey);
      const requestStillCurrent = currentSignature === payloadSignature;
      const nextSettings = requestStillCurrent
        ? saved
        : mergeAiSettingsWithRefreshed(currentSettings, currentDraftSettings, saved);
      const nextApiKeyDraft = requestStillCurrent || currentDraftApiKey === currentApiKeyDraft
        ? saved.api_key_masked || ""
        : currentDraftApiKey;
      setAiSettings(nextSettings);
      aiSettingsRef.current = nextSettings;
      if (requestStillCurrent) {
        setShowApiKey(false);
        showApiKeyRef.current = false;
      }
      setApiKeyDraft(nextApiKeyDraft);
      apiKeyDraftRef.current = nextApiKeyDraft;
      const savedApiKeyBaseline = saved.api_key_masked || "";
      apiKeyBaselineRef.current = savedApiKeyBaseline;
      aiSettingsBaselineDraftRef.current = saved;
      aiSettingsBaselineRef.current = aiSettingsDraftSignature(saved, savedApiKeyBaseline, savedApiKeyBaseline);
      setStatus("AI 识图设置已保存");
      return saved;
    } finally {
      setBusy(false);
    }
  }

  async function handleRevealApiKey() {
    setBusy(true);
    setError(null);
    try {
      const settings = await fetchAiVisionSettings({ apiBaseUrl, revealApiKey: true });
      const revealedKey = settings.api_key ?? "";
      const apiKeyWasEdited = apiKeyDraftRef.current !== apiKeyBaselineRef.current;
      const nextSettings = mergeAiSettingsWithRefreshed(
        aiSettingsBaselineDraftRef.current,
        aiSettingsRef.current,
        settings,
      );
      const nextApiKeyDraft = apiKeyWasEdited ? apiKeyDraftRef.current : revealedKey;
      setAiSettings(nextSettings);
      aiSettingsRef.current = nextSettings;
      setApiKeyDraft(nextApiKeyDraft);
      apiKeyDraftRef.current = nextApiKeyDraft;
      if (!apiKeyWasEdited) {
        apiKeyBaselineRef.current = revealedKey;
      }
      aiSettingsBaselineDraftRef.current = settings;
      aiSettingsBaselineRef.current = aiSettingsDraftSignature(
        settings,
        apiKeyBaselineRef.current,
        apiKeyBaselineRef.current,
      );
      setShowApiKey(true);
      showApiKeyRef.current = true;
      setStatus("已显示完整 API Key");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "显示完整 API Key" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleTestAiSettings() {
    setBusy(true);
    setError(null);
    try {
      const result = await runFactoryMutation(
        {
          pendingTitle: "正在测试 AI 识图连接",
          successTitle: "AI 识图连接测试已完成",
          action: "ai-vision.settings.test",
          objectType: "ai-vision-settings",
        },
        () => testAiVisionSettings({ apiBaseUrl }),
      );
      setStatus(result.message);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "测试 AI 识图设置" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateCredential() {
    setBusy(true);
    setError(null);
    try {
      const credential = await runFactoryMutation(
        {
          pendingTitle: "正在生成外部查询凭证",
          successTitle: "外部查询凭证已生成",
          action: "external-credential.create",
          objectType: "external-api-credential",
          objectId: credentialName.trim() || undefined,
        },
        () => createExternalApiCredential({ apiBaseUrl, name: credentialName, scopes: ["factory_profile:read"] }),
      );
      setLatestToken(credential.token ?? "");
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      setStatus("外部查询凭证已生成，明文只显示一次");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "生成外部查询凭证" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleDisableCredential(credentialId: string) {
    setBusy(true);
    setError(null);
    try {
      await runFactoryMutation(
        {
          pendingTitle: "正在停用外部查询凭证",
          successTitle: "外部查询凭证已停用",
          action: "external-credential.disable",
          objectType: "external-api-credential",
          objectId: credentialId,
        },
        () => disableExternalApiCredential({ apiBaseUrl, credentialId }),
      );
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      setStatus("外部查询凭证已停用");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "停用外部查询凭证" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleRotateCredential(credentialId: string) {
    setBusy(true);
    setError(null);
    try {
      const credential = await runFactoryMutation(
        {
          pendingTitle: "正在重新生成外部查询凭证",
          successTitle: "外部查询凭证已重新生成",
          action: "external-credential.rotate",
          objectType: "external-api-credential",
          objectId: credentialId,
        },
        () => rotateExternalApiCredential({ apiBaseUrl, credentialId }),
      );
      setLatestToken(credential.token ?? "");
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      setStatus("外部查询凭证已重新生成，旧凭证已失效");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "重新生成外部查询凭证" }));
    } finally {
      setBusy(false);
    }
  }

  async function handleApplyRecognitionFields() {
    if (!pendingRecognition) return;
    const fields = Object.entries(selectedConflictFields)
      .filter((entry) => entry[1])
      .map((entry) => entry[0]);
    setBusy(true);
    setError(null);
    try {
      await runFactoryMutation(
        {
          pendingTitle: "正在应用 AI 识别字段",
          successTitle: fields.length ? "AI 识别字段已按选择覆盖" : "AI 识别冲突已保留现有值",
          action: "factory.recognition.apply",
          objectType: "factory",
          objectId: pendingRecognition.factory.id,
        },
        () => applyFactoryRecognitionFields({
          apiBaseUrl,
          factoryId: pendingRecognition.factory.id,
          runId: pendingRecognition.run_id,
          fields,
        }),
      );
      setPendingRecognition(null);
      setSelectedConflictFields({});
      await reloadAll(appliedQuery, { preserveUnsavedDrafts: true });
      setStatus(fields.length ? "AI 识别字段已按选择覆盖" : "AI 识别冲突已保留现有值");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "应用 AI 识别字段" }));
    } finally {
      setBusy(false);
    }
  }

  function openRecognitionConflict(result: FactoryRecognitionRun) {
    setPendingRecognition(result);
    setSelectedConflictFields(Object.fromEntries(result.conflict_fields.map((field) => [field.field, false])));
  }

  function updateExistingDraft(factoryId: string, patch: Partial<FactoryProfileInput>) {
    const next = {
      ...draftsRef.current,
      [factoryId]: { ...(draftsRef.current[factoryId] ?? emptyFactoryDraft), ...patch },
    };
    draftsRef.current = next;
    setDrafts(next);
  }

  function updateNewFactoryDraft(field: FactoryFieldKey, value: string) {
    const next = { ...newFactoryRef.current, [field]: value };
    newFactoryRef.current = next;
    setNewFactory(next);
  }

  function updateAiSettingsDraft(patch: Partial<AiVisionSettings>) {
    const next = { ...aiSettingsRef.current, ...patch };
    aiSettingsRef.current = next;
    setAiSettings(next);
  }

  function updateApiKeyDraft(value: string) {
    apiKeyDraftRef.current = value;
    setApiKeyDraft(value);
  }

  function dirtyFactoryIds(): string[] {
    return factoriesRef.current
      .map((factory) => factory.id)
      .filter((factoryId) => {
        const draft = draftsRef.current[factoryId];
        return Boolean(draft && factoryDraftSignature(draft) !== factoryBaselinesRef.current[factoryId]);
      });
  }

  function isValidNewFactoryDraft(): boolean {
    return Boolean(newFactoryRef.current.short_name.trim());
  }

  function isAiSettingsDirty(): boolean {
    return aiSettingsDraftSignature(aiSettingsRef.current, apiKeyDraftRef.current, apiKeyBaselineRef.current)
      !== aiSettingsBaselineRef.current;
  }

  async function flushFactorySettingsBeforeLeave() {
    await Promise.allSettled([...activeFactoryMutationsRef.current]);
    for (const factoryId of dirtyFactoryIds()) {
      await persistFactoryDraft(factoryId);
    }
    if (isValidNewFactoryDraft()) {
      await persistNewFactoryDraft();
    }
    if (isAiSettingsDirty()) {
      await persistAiSettingsDraft();
    }
  }

  const selectable = factories.filter(factory => usesStaffLogin() && editable(factory)).map(factory => factory.id);
  const selected = selectable.filter(id => checked.includes(id));
  const columns = factoryDataColumns.map(column => column.key !== "select" ? column : {
    ...column,
    headerCell: () => <input type="checkbox" aria-label="全选当前页可共享厂商"
      disabled={busy || !selectable.length}
      ref={input => { if (input) input.indeterminate = selected.length > 0 && selected.length < selectable.length; }}
      checked={selectable.length > 0 && selected.length === selectable.length}
      onChange={event => setChecked(event.target.checked ? selectable : [])} />,
  });
  const factoryRows: FactoryTableRow[] = [
    {
      rowKey: "new-factory",
      renderCell(columnKey) {
        const field = factoryEditableFieldByKey.get(columnKey);
        if (field) {
          return (
            <input
              aria-label={`新增厂商${field.label}`}
              className="cellInput"
              value={String(newFactory[field.key] ?? "")}
              onChange={(event) => updateNewFactoryDraft(field.key, event.target.value)}
            />
          );
        }
        if (columnKey === "attachments") {
          return <span className="mutedCell">保存后上传附件</span>;
        }
        if (columnKey === "actions") {
          return (
            <button
              className="secondaryButton denseTableButton"
              disabled={storageMutation.blocked || busy || !newFactory.short_name.trim()}
              title={storageMutation.blocked ? storageMutation.reason : undefined}
              type="button"
              onClick={() => void handleCreateFactory()}
            >
              新增
            </button>
          );
        }
        return null;
      },
    },
    ...factories.map((factory): FactoryTableRow => ({
      rowKey: factory.id,
      renderCell(columnKey) {
        const manage = editable(factory);
        if (columnKey === "creator") return factory.creator_name || "—";
        if (columnKey === "select") {
          return manage && usesStaffLogin() && <input type="checkbox" aria-label={"选择"+factory.short_name}
            disabled={busy} checked={selected.includes(factory.id)} onChange={e=>setChecked(e.target.checked
              ? [...selected, factory.id] : selected.filter(id=>id!==factory.id))} />;
        }
        if (columnKey === "sharing") {
          if (factory.status === "disabled") return <strong>已停用</strong>;
          return manage && usesStaffLogin() && <button type="button" className="secondaryButton denseTableButton" disabled={busy || storageMutation.blocked}
            onClick={()=>setSharing([factory.id])}>共享 · {audiences[factory.share_scope ?? "OWNER_UP"]}</button>;
        }
        const draft = drafts[factory.id] ?? factoryToInput(factory);
        const field = factoryEditableFieldByKey.get(columnKey);
        if (field) {
          return (
            <input
              aria-label={`${factory.short_name || "厂商"}${field.label}`}
              className="cellInput"
              readOnly={!manage}
              value={String(draft[field.key] ?? "")}
              onChange={(event) => updateExistingDraft(factory.id, { [field.key]: event.target.value })}
            />
          );
        }
        if (columnKey === "attachments") {
          return (
            <>
              <div className="attachmentChipList">
                {factory.attachments.map((attachment) => (
                  <span className="attachmentChip" key={attachment.id}>
                    {storageFile.blocked ? (
                      <button
                        className="attachmentFileButton"
                        disabled
                        title={storageFile.reason}
                        type="button"
                      >
                        {attachment.file_name}
                      </button>
                    ) : (
                      <a href={`${apiBaseUrl.replace(/\/$/, "")}${attachment.download_url}`}>
                        {attachment.file_name}
                      </a>
                    )}
                    <small>{recognitionStatusText(attachment.recognition_status)}</small>
                    {manage && <button
                      aria-label={`删除${attachment.file_name}`}
                      className="iconButton tinyIconButton"
                      disabled={fileMutation.blocked}
                      title={fileMutation.blocked ? fileMutation.reason : undefined}
                      type="button"
                      onClick={() => void handleDeleteAttachment(factory.id, attachment.id)}
                    >
                      ×
                    </button>}
                  </span>
                ))}
              </div>
              {manage && <label className="secondaryButton denseTableButton">
                上传附件并识别
                <input
                  disabled={fileMutation.blocked}
                  hidden
                  multiple
                  type="file"
                  onChange={(event) => void handleAttachmentUpload(factory.id, event)}
                />
              </label>}
            </>
          );
        }
        if (columnKey === "actions") {
          if (!manage) return factory.can_disable && factory.status === "disabled" ?
            <button className="secondaryButton denseTableButton" type="button" disabled={busy || storageMutation.blocked}
              onClick={()=>setAction({factory,label:"恢复"})}>恢复</button> : <span>只读</span>;
          return (
            <div className="inlineButtonGroup factoryRowActions">
              <button
                className="secondaryButton denseTableButton"
                disabled={storageMutation.blocked || busy || !draft.short_name.trim()}
                title={storageMutation.blocked ? storageMutation.reason : undefined}
                type="button"
                onClick={() => void handleSaveFactory(factory.id)}
              >
                保存
              </button>
              <button
                className="secondaryButton denseTableButton"
                disabled={storageMutation.blocked || busy}
                title={storageMutation.blocked ? storageMutation.reason : undefined}
                type="button"
                onClick={() => setAction({factory,label:"删除"})}
              >
                删除
              </button>
              {factory.can_disable && <button type="button" className="secondaryButton denseTableButton"
                disabled={busy || storageMutation.blocked} onClick={()=>setAction({factory,label:"停用"})}>停用</button>}
            </div>
          );
        }
        return null;
      },
    })),
  ];

  return (
    <>
      {sharing && <GraphicShareDialog resource="factory" ids={sharing} base={apiBaseUrl}
        close={()=>setSharing(undefined)} refresh={()=>reloadAll(appliedQuery,{preserveUnsavedDrafts:true})} />}
      {action && <BusinessDialog title={"确认"+action.label+"工厂"} layer="confirmation" size="small"
        onCancel={busy ? undefined : ()=>setAction(undefined)} footer={<>
          <button className="secondaryButton" disabled={busy} onClick={()=>setAction(undefined)}>取消</button>
          <button className="primaryButton" disabled={busy || storageMutation.blocked} onClick={()=>void confirmAction()}>确认{action.label}</button>
        </>}>
        <p>「{action.factory.short_name}」{action.label==="删除" ? "删除后将释放名称。已有业务引用的工厂无法删除。"
          : action.label==="停用" ? "停用后保留名称和历史记录，不再允许新采购。" : "恢复后可再次用于新采购。"}</p>
      </BusinessDialog>}
      <details className="businessPanel settingsPanelFoldout factoryMaintenanceFoldout" aria-label="厂商信息维护" open>
        <summary className="businessPanelHeader settingsPanelSummary">
          <div>
            <h2>厂商信息维护</h2>
          </div>
          <span className="versionBadge">{total} 家</span>
        </summary>
        <div className="settingsPanelBody">
          <div className="compactActionLine factoryDirectoryActions">
            <input
              aria-label="搜索厂商"
              onKeyDown={e => { if (e.key === "Enter" && !e.nativeEvent.isComposing && !busy) void reloadFactorySettings(); }}
              className="compactSearchInput"
              placeholder="搜索厂商简称、全称、地址、税号、银行信息、开票信息"
              value={query}
              onChange={(event) => { setChecked([]); setQuery(event.target.value); }}
            />
            <button className="secondaryButton" disabled={busy} type="button" onClick={() => reloadFactorySettings()}>
              搜索
            </button>
            {selected.length>0 && <button type="button" className="primaryButton" disabled={busy || storageMutation.blocked}
              onClick={()=>setSharing(selected)}>共享 {selected.length} 家</button>}
            {total > 100 && <>
              <button className="secondaryButton" disabled={busy || !offset} onClick={()=>reloadFactorySettings(offset-100)}>上一页</button>
              <span>{offset+1}–{offset+factories.length} / {total}</span>
              <button className="secondaryButton" disabled={busy || offset+100>=total} onClick={()=>reloadFactorySettings(offset+100)}>下一页</button>
            </>}
          </div>

          <BusinessDataTable
            ariaLabel="厂商信息维护表"
            columns={columns}
            getRowKey={(row) => row.rowKey}
            rows={factoryRows}
            tableKey="factory-settings"
            wrapClassName="tableScrollFrame"
            toolbar={({ resetWidths }) => <TableColumnWidthToolbar onReset={resetWidths} />}
          />
        </div>
      </details>

      {canManageFactorySettings() && <>
      <details className="businessPanel settingsPanelFoldout" aria-label="AI 识图">
        <summary className="businessPanelHeader settingsPanelSummary">
          <div>
            <h2>AI 识图</h2>
          </div>
          <span className="versionBadge">识别配置</span>
        </summary>
        <form className="settingsPanelBody" onSubmit={handleAiSettingsSubmit}>
          <div className="fieldGrid">
            <label>
              <span>服务商</span>
              <input value={aiSettings.provider} onChange={(event) => updateAiSettingsDraft({ provider: event.target.value })} />
            </label>
            <label>
              <span>接口地址</span>
              <input value={aiSettings.base_url} onChange={(event) => updateAiSettingsDraft({ base_url: event.target.value })} />
            </label>
            <label>
              <span>模型</span>
              <input value={aiSettings.model} onChange={(event) => updateAiSettingsDraft({ model: event.target.value })} />
            </label>
            <label>
              <span>API Key</span>
              <div className="inlineButtonGroup">
                <input type={showApiKey ? "text" : "password"} value={apiKeyDraft} onChange={(event) => updateApiKeyDraft(event.target.value)} />
                <button className="secondaryButton denseTableButton" disabled={busy} type="button" onClick={handleRevealApiKey}>
                  显示完整 API Key
                </button>
              </div>
            </label>
          </div>
          <label className="fullWidthField">
            <span>系统提示词</span>
            <textarea value={aiSettings.system_prompt} onChange={(event) => updateAiSettingsDraft({ system_prompt: event.target.value })} />
          </label>
          <div className="inlineButtonGroup">
            <button className="primaryButton" disabled={storageMutation.blocked || busy} title={storageMutation.blocked ? storageMutation.reason : undefined} type="submit">
              保存 AI 识图设置
            </button>
            <button className="secondaryButton" disabled={storageMutation.blocked || busy} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={handleTestAiSettings}>
              测试连接
            </button>
          </div>
        </form>
      </details>

      <details className="businessPanel settingsPanelFoldout" aria-label="外部查询凭证">
        <summary className="businessPanelHeader settingsPanelSummary">
          <div>
            <h2>外部查询凭证</h2>
          </div>
          <span className="versionBadge">只读接入</span>
        </summary>
        <div className="settingsPanelBody">
          <div className="compactActionLine">
            <input value={credentialName} onChange={(event) => setCredentialName(event.target.value)} />
            <button className="secondaryButton" disabled={storageMutation.blocked || busy || !credentialName.trim()} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={handleCreateCredential}>
              生成凭证
            </button>
            <span className="mutedCell">权限：factory_profile:read</span>
          </div>
          {latestToken ? (
            <div className="tokenNotice">
              <strong>新凭证明文只显示一次：</strong>
              <code>{latestToken}</code>
            </div>
          ) : null}
          <div className="credentialList">
            {credentials.map((credential) => (
              <div className="credentialRow" key={credential.id}>
                <span>{credential.name}</span>
                <span>前缀：{credential.token_prefix}</span>
                <span>状态：{credential.status === "active" ? "启用" : "停用"}</span>
                <button className="secondaryButton denseTableButton" disabled={storageMutation.blocked || busy} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={() => handleRotateCredential(credential.id)}>
                  重新生成
                </button>
                <button className="secondaryButton denseTableButton" disabled={storageMutation.blocked || busy || credential.status !== "active"} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={() => handleDisableCredential(credential.id)}>
                  停用
                </button>
              </div>
            ))}
          </div>
        </div>
      </details>

      <details className="businessPanel settingsPanelFoldout" aria-label="Excel 宏接入教程">
        <summary className="businessPanelHeader settingsPanelSummary">
          <div>
            <h2>Excel 宏接入教程</h2>
          </div>
          <span className="versionBadge">使用说明</span>
        </summary>
        <div className="settingsPanelBody">
          <ol className="instructionList">
            <li>复制系统 API 地址：{apiBaseUrl}</li>
            <li>在“外部查询凭证”生成一个凭证，权限为 factory_profile:read。</li>
            <li>打开 Excel，按 Option + F11 进入 VBA 编辑器，新建模块。</li>
            <li>粘贴下面宏代码，把 BASE_URL 和 TOKEN 改成你的地址和凭证。</li>
            <li>单元格里使用：=工厂信息("荷露", 1)，其中字段 1 是开票品名，2 是开票地址，3 是开票单位。</li>
          </ol>
          <div className="fieldCodeTable">
            <span>1 开票品名</span>
            <span>2 开票地址</span>
            <span>3 开票单位</span>
            <span>4 厂商简称</span>
            <span>5 厂商全称</span>
            <span>6 生产地址</span>
            <span>7 社会统一信用代码</span>
            <span>8 收款名称</span>
            <span>9 银行账号</span>
            <span>10 开户银行</span>
          </div>
          <p className="mutedCell">接口地址：{externalFactoryLookupEndpoint(apiBaseUrl)}?name=荷露&amp;field=1</p>
          <p className="mutedCell">Excel 宏默认使用：{externalFactoryLookupPostEndpoint(apiBaseUrl)}</p>
          <pre className="macroCodeBlock">{macroCode}</pre>
        </div>
      </details>
      </>}

      {pendingRecognition ? (
        <BusinessDialog
          closeOnBackdrop={false}
          headerAction={(
            <button
              aria-label="关闭 AI 识别结果"
              className="iconButton"
              type="button"
              onClick={() => setPendingRecognition(null)}
            >
              <X aria-hidden="true" size={16} />
            </button>
          )}
          size="medium"
          title="AI 识别结果需要确认"
          onCancel={() => setPendingRecognition(null)}
        >
          <div className="settingsPanelBody">
              <table className="denseBusinessTable">
                <thead>
                  <tr>
                    <th>覆盖</th>
                    <th>字段</th>
                    <th>当前值</th>
                    <th>识别值</th>
                  </tr>
                </thead>
                <tbody>
                  {pendingRecognition.conflict_fields.map((field) => (
                    <tr key={field.field}>
                      <td>
                        <input
                          checked={Boolean(selectedConflictFields[field.field])}
                          type="checkbox"
                          onChange={(event) => setSelectedConflictFields({ ...selectedConflictFields, [field.field]: event.target.checked })}
                        />
                      </td>
                      <td>{field.label}</td>
                      <td>{field.current_value}</td>
                      <td>{field.recognized_value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {Object.keys(pendingRecognition.auto_applied_fields).length ? (
                <p className="mutedCell">空字段已自动填入：{Object.keys(pendingRecognition.auto_applied_fields).join(" / ")}</p>
              ) : null}
              <div className="inlineButtonGroup">
                <button className="primaryButton" disabled={storageMutation.blocked || busy} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={handleApplyRecognitionFields}>
                  确认选择
                </button>
                <button className="secondaryButton" disabled={busy} type="button" onClick={() => setPendingRecognition(null)}>
                  保持现有
                </button>
              </div>
          </div>
        </BusinessDialog>
      ) : null}
    </>
  );
}

function factoryToInput(factory: FactoryProfile): FactoryProfileInput {
  return {
    short_name: factory.short_name,
    full_name: factory.full_name ?? "",
    production_address: factory.production_address ?? "",
    unified_social_credit_code: factory.unified_social_credit_code ?? "",
    payment_name: factory.payment_name ?? "",
    bank_account: factory.bank_account ?? "",
    bank_name: factory.bank_name ?? "",
    invoice_product_name: factory.invoice_product_name ?? "",
    invoice_address: factory.invoice_address ?? "",
    invoice_unit: factory.invoice_unit ?? "",
  };
}

function factoryDraftSignature(draft: FactoryProfileInput): string {
  return JSON.stringify(
    Object.fromEntries(factoryEditableFields.map((field) => [field.key, String(draft[field.key] ?? "")])),
  );
}

function mergeFactoryDraftWithRefreshed(
  baseline: FactoryProfileInput,
  current: FactoryProfileInput,
  refreshed: FactoryProfileInput,
): FactoryProfileInput {
  return Object.fromEntries(
    factoryEditableFields.map((field) => {
      const baselineValue = String(baseline[field.key] ?? "");
      const currentValue = String(current[field.key] ?? "");
      return [field.key, currentValue === baselineValue ? refreshed[field.key] ?? "" : current[field.key] ?? ""];
    }),
  ) as FactoryProfileInput;
}

function mergeAiSettingsWithRefreshed(
  baseline: AiVisionSettings,
  current: AiVisionSettings,
  refreshed: AiVisionSettings,
): AiVisionSettings {
  return {
    ...refreshed,
    provider: current.provider === baseline.provider ? refreshed.provider : current.provider,
    base_url: current.base_url === baseline.base_url ? refreshed.base_url : current.base_url,
    model: current.model === baseline.model ? refreshed.model : current.model,
    system_prompt: current.system_prompt === baseline.system_prompt ? refreshed.system_prompt : current.system_prompt,
  };
}

function aiSettingsEditableSignature(settings: AiVisionSettings, apiKeyDraft: string): string {
  return JSON.stringify({
    provider: settings.provider,
    base_url: settings.base_url,
    model: settings.model,
    system_prompt: settings.system_prompt,
    api_key: apiKeyDraft,
  });
}

function aiSettingsDraftSignature(
  settings: AiVisionSettings,
  apiKeyDraft: string,
  apiKeyBaseline: string,
): string {
  return JSON.stringify({
    provider: settings.provider,
    base_url: settings.base_url,
    model: settings.model,
    system_prompt: settings.system_prompt,
    api_key_change: apiKeyDraft === apiKeyBaseline ? null : apiKeyDraft,
  });
}

function recognitionStatusText(status: string): string {
  if (status === "succeeded") return "已识别";
  if (status === "failed") return "识别失败";
  return "未识别";
}
