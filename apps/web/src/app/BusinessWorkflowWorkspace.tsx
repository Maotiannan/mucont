"use client";

import { MuMark } from "@/components/MuMark";
import { signedInAccount } from "@/lib/auth";

import { Component, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import {
  Boxes,
  FileSpreadsheet,
  Files,
  LogOut,
  Menu,
  PackageCheck,
  PanelLeftClose,
  PanelLeftOpen,
  ReceiptText,
  Settings,
  Ship,
  ShoppingCart,
  X,
} from "lucide-react";

import {
  BusinessScreenStateProvider,
  StorageStatusBar,
  useBusinessLeaveProtection,
  useRuntimeStorageReady,
} from "@/components/page";

import {
  BUSINESS_WORKSPACE_STEP_STORAGE_KEY,
  BusinessScreenId,
  BusinessStepId,
  BusinessWorkspaceLocation,
  buildBusinessWorkspaceSearch,
  businessBaseDataSteps,
  businessWorkflowNavigationSteps,
  businessWorkflowSteps,
  defaultBusinessListUrlState,
  parseBusinessWorkspaceLocation,
} from "@/lib/businessWorkflow";
import type { BusinessWorkspaceFocusKind } from "@/lib/businessWorkflow";
import {
  mergeBusinessWorkspaceHistoryState,
  nextBusinessWorkspaceHistoryIndex,
  readBusinessWorkspaceHistoryIndex,
  restoreBusinessWorkspaceHistoryDelta,
} from "@/lib/businessWorkspaceHistory";
import { applyDisplayPreferences, readDisplayPreferences } from "@/lib/displayPreferences";
import { findSameColumnCellInput, readCellInputValue, setNativeInputValue } from "@/lib/gridNavigation";
import type {
  BusinessAttachmentDraft,
  BusinessPiDraft,
} from "@/lib/businessHandoff";
import { useAuthSession } from "./AuthSessionContext";

const consoleLoaders = {
  pi: () => import("./BusinessPiConsole"),
  products: () => import("./BusinessProductConsole"),
  "purchase-order": () => import("./BusinessPurchaseOrderConsole"),
  "contract-attachment": () => import("./BusinessContractAttachmentConsole"),
  allocation: () => import("./BusinessShipmentAllocationConsole"),
  shipment: () => import("./BusinessShipmentOrderConsole"),
  "commercial-invoice": () => import("./BusinessCommercialInvoiceConsole"),
  settings: () => import("./BusinessSettingsConsole"),
};
const loadingConsole = () => <p role="status">正在打开业务页面…</p>;
const BusinessPiConsole = dynamic(() => consoleLoaders.pi().then(module => module.BusinessPiConsole), { loading: loadingConsole });
const BusinessProductConsole = dynamic(() => consoleLoaders.products().then(module => module.BusinessProductConsole), { loading: loadingConsole });
const BusinessPurchaseOrderConsole = dynamic(() => consoleLoaders["purchase-order"]().then(module => module.BusinessPurchaseOrderConsole), { loading: loadingConsole });
const BusinessContractAttachmentConsole = dynamic(() => consoleLoaders["contract-attachment"]().then(module => module.BusinessContractAttachmentConsole), { loading: loadingConsole });
const BusinessShipmentAllocationConsole = dynamic(() => consoleLoaders.allocation().then(module => module.BusinessShipmentAllocationConsole), { loading: loadingConsole });
const BusinessShipmentOrderConsole = dynamic(() => consoleLoaders.shipment().then(module => module.BusinessShipmentOrderConsole), { loading: loadingConsole });
const BusinessCommercialInvoiceConsole = dynamic(() => consoleLoaders["commercial-invoice"]().then(module => module.BusinessCommercialInvoiceConsole), { loading: loadingConsole });
const BusinessSettingsConsole = dynamic(() => consoleLoaders.settings().then(module => module.BusinessSettingsConsole), { loading: loadingConsole });
function preloadConsole(step: BusinessScreenId) { void consoleLoaders[step]().catch(() => undefined); }

type BusinessWorkflowWorkspaceProps = {
  appVersion: string;
};

const sidebarModeKey = "mu-contract-workspace-sidebar-mode-v1";
type SidebarMode = "auto" | "expanded" | "collapsed";

const legacyWorkspaceDraftStorageKey = "mu-contract-business-drafts-v1";
const initialWorkspaceLocation: BusinessWorkspaceLocation = {
  step: "pi",
  list: defaultBusinessListUrlState,
};

export function BusinessWorkflowWorkspace({ appVersion }: BusinessWorkflowWorkspaceProps) {
  const { signOut } = useAuthSession();
  const { requestLeave } = useBusinessLeaveProtection();
  const storageReady = useRuntimeStorageReady();
  const [activeStep, setActiveStepState] = useState<BusinessScreenId>("pi");
  const [workspaceLocation, setWorkspaceLocation] = useState<BusinessWorkspaceLocation>(initialWorkspaceLocation);
  const workspaceLocationRef = useRef<BusinessWorkspaceLocation>(initialWorkspaceLocation);
  const workspaceHistoryIndexRef = useRef(0);
  const historyBypassIndexRef = useRef<number | null>(null);
  const historyTransitionRef = useRef<{
    activeIndex: number;
    targetIndex: number;
    targetLocation: BusinessWorkspaceLocation;
  } | null>(null);
  const [locationReady, setLocationReady] = useState(false);
  const [sidebarMode, setSidebarMode] = useState<SidebarMode>("auto");
  const [narrowDesktop, setNarrowDesktop] = useState(false);
  const navigationDrawer = useRef<HTMLDialogElement>(null);
  const navigationOpener = useRef<HTMLButtonElement>(null);
  const sidebarCollapsed = sidebarMode === "collapsed" || (sidebarMode === "auto" && narrowDesktop);
  const [piDraft, setPiDraftState] = useState<BusinessPiDraft | null>(null);
  const [attachmentDraft, setAttachmentDraftState] = useState<BusinessAttachmentDraft | null>(null);

  useEffect(() => {
    if (!locationReady || !storageReady) return;
    const index = businessWorkflowNavigationSteps.findIndex(step => step.id === activeStep);
    const next = businessWorkflowNavigationSteps[index + 1];
    if (index < 0 || !next) return;
    if ("requestIdleCallback" in window) {
      const id = window.requestIdleCallback(() => preloadConsole(next.id));
      return () => window.cancelIdleCallback(id);
    }
    const id = setTimeout(() => preloadConsole(next.id), 1500);
    return () => clearTimeout(id);
  }, [activeStep, locationReady, storageReady]);

  useEffect(() => {
    let savedMode: string | null = null;
    try { savedMode = window.localStorage.getItem(sidebarModeKey); } catch { /* Use automatic layout. */ }
    if (savedMode === "expanded" || savedMode === "collapsed") setSidebarMode(savedMode);
    const compact = window.matchMedia("(max-width: 1024px)");
    const mobile = window.matchMedia("(max-width: 980px)");
    function updateWidth() {
      setNarrowDesktop(compact.matches);
      if (!mobile.matches) navigationDrawer.current?.close();
    }
    updateWidth();
    compact.addEventListener("change", updateWidth);
    mobile.addEventListener("change", updateWidth);
    return () => {
      compact.removeEventListener("change", updateWidth);
      mobile.removeEventListener("change", updateWidth);
    };
  }, []);

  function toggleSidebar() {
    const next = sidebarCollapsed ? "expanded" : "collapsed";
    setSidebarMode(next);
    try { window.localStorage.setItem(sidebarModeKey, next); } catch { /* Layout preferences are optional. */ }
  }

  // Apply saved display preferences before any settings page is opened.
  useEffect(() => {
    applyDisplayPreferences(readDisplayPreferences());
    try { window.localStorage.removeItem(legacyWorkspaceDraftStorageKey); } catch { /* Layout preferences are optional. */ }
  }, []);

  // 业务表的可编辑单元格（统一用 .cellInput）：点进去即全选内容，打字直接替换。
  // 既符合「点击全选」的预期，也避免在「0」旁插入导致 0→100 误成 1000 之类的错误。
  // 用 setTimeout 在点击的 mouseup 之后再 select，否则点击会把选区收成光标。
  useEffect(() => {
    function handleFocusIn(event: FocusEvent) {
      const target = event.target;
      if (
        (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) &&
        target.classList.contains("cellInput") &&
        !target.readOnly &&
        !target.disabled
      ) {
        const field = target;
        window.setTimeout(() => {
          if (document.activeElement === field) {
            try {
              field.select();
            } catch {
              /* 某些 number 类型输入在个别浏览器不支持 select，忽略即可 */
            }
          }
        }, 0);
      }
    }
    document.addEventListener("focusin", handleFocusIn);
    return () => document.removeEventListener("focusin", handleFocusIn);
  }, []);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      const target = event.target;
      const isCellInput =
        (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) &&
        target.classList.contains("cellInput") &&
        !target.readOnly &&
        !target.disabled;
      if (!isCellInput || event.defaultPrevented || event.isComposing || event.keyCode === 229) {
        return;
      }

      if ((event.ctrlKey || event.metaKey) && (event.key === "d" || event.key === "D")) {
        if (!target.closest("td")) return;
        event.preventDefault();
        const above = findSameColumnCellInput(target, "up", "copy");
        if (above) setNativeInputValue(target, readCellInputValue(above));
        return;
      }

      if (event.key === "Enter" && target instanceof HTMLInputElement) {
        const next = findSameColumnCellInput(target, event.shiftKey ? "up" : "down");
        if (next) {
          event.preventDefault();
          next.focus();
        }
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  const applyWorkspaceLocation = useCallback((location: BusinessWorkspaceLocation) => {
    workspaceLocationRef.current = location;
    setWorkspaceLocation(location);
    setActiveStepState(location.step);
    if (location.step !== "settings") {
      try {
        window.localStorage.setItem(BUSINESS_WORKSPACE_STEP_STORAGE_KEY, location.step);
      } catch {
        // A stable URL still preserves the page when storage is blocked.
      }
    }
  }, []);

  const writeWorkspaceLocation = useCallback((location: BusinessWorkspaceLocation, mode: "push" | "replace") => {
    applyWorkspaceLocation(location);
    const nextUrl = `${window.location.pathname}${buildBusinessWorkspaceSearch(location)}${window.location.hash}`;
    if (mode === "push") {
      const nextIndex = nextBusinessWorkspaceHistoryIndex(workspaceHistoryIndexRef.current);
      workspaceHistoryIndexRef.current = nextIndex;
      window.history.pushState(mergeBusinessWorkspaceHistoryState(window.history.state, nextIndex), "", nextUrl);
    } else {
      window.history.replaceState(
        mergeBusinessWorkspaceHistoryState(window.history.state, workspaceHistoryIndexRef.current),
        "",
        nextUrl,
      );
    }
  }, [applyWorkspaceLocation]);

  useEffect(() => {
    let storedStep: string | null = null;
    try {
      storedStep = window.localStorage.getItem(BUSINESS_WORKSPACE_STEP_STORAGE_KEY);
    } catch {
      // The URL remains the source of truth when browser storage is unavailable.
    }
    const restored = parseBusinessWorkspaceLocation(window.location.search, storedStep);
    const initialHistoryIndex = readBusinessWorkspaceHistoryIndex(window.history.state) ?? 0;
    workspaceHistoryIndexRef.current = initialHistoryIndex;
    applyWorkspaceLocation(restored);
    window.history.replaceState(
      mergeBusinessWorkspaceHistoryState(window.history.state, initialHistoryIndex),
      "",
      `${window.location.pathname}${buildBusinessWorkspaceSearch(restored)}${window.location.hash}`,
    );
    setLocationReady(true);

    const restoreActiveHistoryEntry = (activeIndex: number, targetIndex: number) => {
      const restoreDelta = restoreBusinessWorkspaceHistoryDelta({ activeIndex, targetIndex });
      if (restoreDelta === 0) {
        return;
      }
      historyBypassIndexRef.current = activeIndex;
      window.history.go(restoreDelta);
    };

    const handlePopState = (event: PopStateEvent) => {
      const targetIndex = readBusinessWorkspaceHistoryIndex(event.state);
      if (targetIndex === null) {
        return;
      }
      if (historyBypassIndexRef.current === targetIndex) {
        historyBypassIndexRef.current = null;
        workspaceHistoryIndexRef.current = targetIndex;
        return;
      }
      const targetLocation = parseBusinessWorkspaceLocation(window.location.search, null);
      const activeIndex = workspaceHistoryIndexRef.current;
      const activeTransition = historyTransitionRef.current;
      if (activeTransition) {
        activeTransition.targetIndex = targetIndex;
        activeTransition.targetLocation = targetLocation;
        return;
      }
      if (targetIndex === activeIndex) {
        return;
      }
      historyTransitionRef.current = { activeIndex, targetIndex, targetLocation };
      void requestLeave(() => {
        const transition = historyTransitionRef.current;
        if (!transition) {
          return;
        }
        workspaceHistoryIndexRef.current = transition.targetIndex;
        applyWorkspaceLocation(transition.targetLocation);
      })
        .then((left) => {
          const transition = historyTransitionRef.current;
          if (!left && transition) {
            restoreActiveHistoryEntry(transition.activeIndex, transition.targetIndex);
          }
        })
        .catch(() => {
          const transition = historyTransitionRef.current;
          if (transition) {
            restoreActiveHistoryEntry(transition.activeIndex, transition.targetIndex);
          }
        })
        .finally(() => {
          historyTransitionRef.current = null;
        });
    };

    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [applyWorkspaceLocation, requestLeave]);

  const setActiveStep = useCallback((step: BusinessStepId) => {
    const fromDrawer = navigationDrawer.current?.open;
    navigationDrawer.current?.close();
    if (workspaceLocationRef.current.step === step) {
      return;
    }
    void requestLeave(() => {
      writeWorkspaceLocation({ step, list: defaultBusinessListUrlState }, "push");
    }).catch(() => undefined).finally(() => {
      // The leave guard blurs the active control before flushing pending edits.
      if (fromDrawer && document.activeElement === document.body) navigationOpener.current?.focus({ preventScroll: true });
    });
  }, [requestLeave, writeWorkspaceLocation]);

  const setWorkspaceFocus = useCallback((kind: BusinessWorkspaceFocusKind, id: string | null) => {
    const current = workspaceLocationRef.current;
    const next: BusinessWorkspaceLocation = id?.trim()
      ? { step: current.step, list: current.list, focus: { kind, id: id.trim() } }
      : { step: current.step, list: current.list };
    writeWorkspaceLocation(next, "replace");
  }, [writeWorkspaceLocation]);

  const setWorkspaceListState = useCallback((screenId: BusinessScreenId, list: BusinessWorkspaceLocation["list"]) => {
    const current = workspaceLocationRef.current;
    if (current.step !== screenId) {
      return;
    }
    writeWorkspaceLocation({ ...current, list }, "replace");
  }, [writeWorkspaceLocation]);

  function openSettings() {
    const fromDrawer = navigationDrawer.current?.open;
    navigationDrawer.current?.close();
    if (workspaceLocationRef.current.step === "settings") {
      return;
    }
    void requestLeave(() => {
      writeWorkspaceLocation({ step: "settings", list: defaultBusinessListUrlState }, "push");
    }).catch(() => undefined).finally(() => {
      // The leave guard blurs the active control before flushing pending edits.
      if (fromDrawer && document.activeElement === document.body) navigationOpener.current?.focus({ preventScroll: true });
    });
  }

  const rememberPiDraft = useCallback((draft: BusinessPiDraft) => {
    setPiDraftState(draft);
  }, []);

  const rememberAttachmentDraft = useCallback((draft: BusinessAttachmentDraft) => {
    setAttachmentDraftState(draft);
  }, []);

  const clearAttachmentHandoff = useCallback((consumed: BusinessAttachmentDraft) => {
    setAttachmentDraftState(current => current === consumed ? null : current);
  }, []);

  const activeWorkflowStep =
    activeStep === "settings" ? null : businessWorkflowSteps.find((step) => step.id === activeStep) ?? null;
  const activeWorkflowStepIndex = activeWorkflowStep
    ? businessWorkflowNavigationSteps.findIndex((step) => step.id === activeWorkflowStep.id) + 1
    : 0;
  const headerTitle = activeStep === "settings" ? "设置" : activeWorkflowStep?.label ?? "业务流程工作台";

  const navigation = (<>
        <nav className="businessSidebarNav businessSidebarStepper" aria-label="业务流程">
          <section className="businessSidebarGroup businessSidebarGroupWorkflow" aria-label="业务流程">
            <h2 className="businessSidebarGroupLabel">业务流程</h2>
            <div className="businessSidebarGroupItems">
              {businessWorkflowNavigationSteps.map((step, index) => {
                const isActive = activeStep === step.id;
                const stepClass = ["businessSidebarStep", isActive ? "businessSidebarStepActive" : ""]
                  .filter(Boolean)
                  .join(" ");
                return (
                  <button
                    key={step.id}
                    aria-label={`${index + 1} ${step.label}`}
                    aria-pressed={isActive}
                    className={stepClass}
                    title={step.label}
                    type="button"
                    onClick={() => setActiveStep(step.id)}
                    onPointerEnter={() => preloadConsole(step.id)}
                    onFocus={() => preloadConsole(step.id)}
                  >
                    <span className="businessSidebarIndex" aria-hidden="true">
                      <BusinessSidebarStepIcon stepId={step.id} />
                    </span>
                    <span className="businessSidebarLabel">
                      <span className="businessSidebarStepNumber">{index + 1}</span>
                      {step.label}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
          <section className="businessSidebarGroup businessSidebarGroupBaseData" aria-label="基础资料">
            <h2 className="businessSidebarGroupLabel">基础资料</h2>
            <div className="businessSidebarGroupItems">
              {businessBaseDataSteps.map((step) => (
                <button
                  key={step.id}
                  aria-label={step.label}
                  aria-pressed={activeStep === step.id}
                  className={activeStep === step.id ? "businessSidebarStep businessSidebarStepActive" : "businessSidebarStep"}
                  title={step.label}
                  type="button"
                  onClick={() => setActiveStep(step.id)}
                  onPointerEnter={() => preloadConsole(step.id)}
                  onFocus={() => preloadConsole(step.id)}
                >
                  <span className="businessSidebarIndex" aria-hidden="true">
                    <BusinessSidebarStepIcon stepId={step.id} />
                  </span>
                  <span className="businessSidebarLabel">{step.label}</span>
                </button>
              ))}
            </div>
          </section>
          <section className="businessSidebarGroup businessSidebarGroupSettings" aria-label="系统">
            <h2 className="businessSidebarGroupLabel">系统</h2>
            <div className="businessSidebarGroupItems">
              <button
                aria-label="设置"
                aria-pressed={activeStep === "settings"}
                className={activeStep === "settings" ? "businessSidebarStep businessSidebarStepActive" : "businessSidebarStep"}
                title="设置"
                type="button"
                onClick={openSettings}
                onPointerEnter={() => preloadConsole("settings")}
                onFocus={() => preloadConsole("settings")}
              >
                <span className="businessSidebarIndex">
                  <Settings aria-hidden="true" size={16} strokeWidth={2} />
                </span>
                <span className="businessSidebarLabel">设置</span>
              </button>
            </div>
          </section>
        </nav>
        <footer className="businessSidebarFooter">
          {signedInAccount() && <div className="businessSidebarAccount" title={signedInAccount()}>{signedInAccount()}</div>}
          <button
            className="businessSidebarLogout"
            aria-label="退出登录"
            title="退出登录"
            type="button"
            onClick={() => {
              navigationDrawer.current?.close();
              void requestLeave(() => signOut()).catch(() => undefined);
            }}
          >
            <LogOut aria-hidden="true" size={16} strokeWidth={2} />
            <span className="businessSidebarLabel">退出登录</span>
          </button>
        </footer>
  </>);

  return (
    <main className={`appShell businessShell businessShellWithSidebar ${sidebarCollapsed ? "businessSidebarCollapsed" : ""}`}>
      <aside className="businessSidebar" aria-label="业务导航">
        <div className="businessSidebarBrand">
          <span className="businessSidebarBrandMark" aria-hidden="true">
            <MuMark />
          </span>
          <span className="businessSidebarBrandText">
            <span className="eyebrow">MuCont</span>
            <strong>业务工作台</strong>
          </span>
        </div>
        <button
          aria-label={sidebarCollapsed ? "展开侧边栏" : "收起侧边栏"}
          className="businessSidebarToggle"
          type="button"
          onClick={toggleSidebar}
        >
          {sidebarCollapsed ? (
            <PanelLeftOpen aria-hidden="true" size={16} strokeWidth={2} />
          ) : (
            <PanelLeftClose aria-hidden="true" size={16} strokeWidth={2} />
          )}
        </button>
        {navigation}
      </aside>

      <dialog
        className="businessNavigationDrawer"
        aria-label="业务导航"
        id="business-navigation-drawer"
        ref={navigationDrawer}
        onClick={(event) => {
          if (event.target === event.currentTarget) navigationDrawer.current?.close();
        }}
      >
        <div className="businessNavigationDrawerContent">
          <div className="businessNavigationDrawerHeader">
            <strong>业务导航</strong>
            <button type="button" className="secondaryButton" aria-label="关闭导航" autoFocus
              onClick={() => navigationDrawer.current?.close()}><X size={17} aria-hidden="true" /></button>
          </div>
          {navigation}
        </div>
      </dialog>

      <section className="businessWorkspaceMain">
        <StorageStatusBar />
        <BusinessScreenStateProvider location={workspaceLocation} onListStateChange={setWorkspaceListState}>
        <header className="businessHeader">
          <div className="businessHeaderTitle">
            <button type="button" className="businessNavigationOpen secondaryButton" aria-label="打开导航"
              aria-haspopup="dialog" aria-controls="business-navigation-drawer" ref={navigationOpener}
              onClick={(event) => {
                event.currentTarget.focus();
                navigationDrawer.current?.showModal();
              }}><Menu size={19} aria-hidden="true" /></button>
            {activeWorkflowStepIndex > 0 ? <span className="businessHeaderStepIndex">{activeWorkflowStepIndex}</span> : null}
            <h1>{headerTitle}</h1>
          </div>
          <div className="businessHeaderActions">
            <span className="versionBadge">v{appVersion}</span>
          </div>
        </header>

        {!locationReady || !storageReady ? (
          <section className="storageInitialSkeleton" aria-label="正在准备业务页面" aria-live="polite">
            <span />
            <span />
            <span />
          </section>
        ) : null}

        <ConsoleBoundary key={activeStep} step={activeStep} version={appVersion}>
        {locationReady && storageReady && activeStep === "products" ? (
          <BusinessProductConsole
            initialProductId={workspaceLocation.focus?.kind === "product" ? workspaceLocation.focus.id : null}
            onProductOpenChange={(productId) => setWorkspaceFocus("product", productId)}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "pi" ? (
          <BusinessPiConsole
            initialDraft={piDraft}
            initialPiId={workspaceLocation.focus?.kind === "pi" ? workspaceLocation.focus.id : null}
            onPiDraftReady={rememberPiDraft}
            onPiOpenChange={(piId) => setWorkspaceFocus("pi", piId)}
            onGoToPurchaseOrder={(piId) => {
              const current = workspaceLocationRef.current;
              if (current.step !== "pi" || (current.focus && current.focus.id !== piId)) return;
              return requestLeave(() => writeWorkspaceLocation({ step: "purchase-order", list: defaultBusinessListUrlState }, "push"));
            }}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "purchase-order" ? (
          <BusinessPurchaseOrderConsole
            initialExpandedOrderNo={workspaceLocation.focus?.kind === "purchase-order" ? workspaceLocation.focus.id : null}
            onExpandedOrderNoChange={(nextOrderNo) => setWorkspaceFocus("purchase-order", nextOrderNo)}
            onGoToContractAttachment={(draft) => {
              return requestLeave(() => {
                rememberAttachmentDraft(draft);
                writeWorkspaceLocation({ step: "contract-attachment", list: defaultBusinessListUrlState }, "push");
              });
            }}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "contract-attachment" ? (
          <BusinessContractAttachmentConsole
            initialDraft={attachmentDraft}
            initialOpenAttachment={
              workspaceLocation.focus?.kind === "attachment-draft" || workspaceLocation.focus?.kind === "attachment-file"
                ? { kind: workspaceLocation.focus.kind, id: workspaceLocation.focus.id }
                : null
            }
            onAttachmentDraftChange={rememberAttachmentDraft}
            onOpenAttachmentChange={(focus) => setWorkspaceFocus(focus?.kind ?? "attachment-draft", focus?.id ?? null)}
            onHandoffConsumed={clearAttachmentHandoff}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "allocation" ? (
          <BusinessShipmentAllocationConsole
            onGoToShipment={(shipmentId) => {
              void requestLeave(() => {
                writeWorkspaceLocation({
                  step: "shipment",
                  list: defaultBusinessListUrlState,
                  focus: { kind: "shipment-order", id: shipmentId },
                }, "push");
              }).catch(() => undefined);
            }}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "shipment" ? (
          <BusinessShipmentOrderConsole
            initialShipmentId={workspaceLocation.focus?.kind === "shipment-order" ? workspaceLocation.focus.id : null}
            onShipmentOpenChange={(shipmentId) => setWorkspaceFocus("shipment-order", shipmentId)}
            onGoToInvoiceBatch={(invoiceBatchId) => {
              void requestLeave(() => {
                writeWorkspaceLocation({
                  step: "commercial-invoice",
                  list: defaultBusinessListUrlState,
                  focus: { kind: "invoice-batch", id: invoiceBatchId },
                }, "push");
              }).catch(() => undefined);
            }}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "commercial-invoice" ? (
          <BusinessCommercialInvoiceConsole
            initialInvoiceBatchId={workspaceLocation.focus?.kind === "invoice-batch" ? workspaceLocation.focus.id : null}
            onInvoiceBatchOpenChange={(invoiceBatchId) => setWorkspaceFocus("invoice-batch", invoiceBatchId)}
          />
        ) : null}
        {locationReady && storageReady && activeStep === "settings" ? <BusinessSettingsConsole /> : null}
        </ConsoleBoundary>
        </BusinessScreenStateProvider>
      </section>
    </main>
  );
}

class ConsoleBoundary extends Component<{children:ReactNode; step:string; version:string}> {
  state = { code: "" };
  static getDerivedStateFromError(error: unknown) {
    const code = error instanceof Error && ["ChunkLoadError", "TypeError", "RangeError", "SecurityError"].includes(error.name)
      ? error.name : "RenderError";
    return { code };
  }
  render() {
    if (!this.state.code) return this.props.children;
    return <section className="businessPanel settingsPanelBody" role="alert">
      <p>当前页面加载失败，可重试或切换到其他页面。</p>
      <small>定位信息 {this.props.version} / {this.props.step} / {this.state.code}</small>
      <button type="button" onClick={() => this.setState({ code: "" })}>重试当前页面</button>
      <button type="button" className="secondaryButton" onClick={() => location.reload()}>重新加载网页</button>
    </section>;
  }
}

function BusinessSidebarStepIcon({ stepId }: { stepId: BusinessStepId }) {
  const props = { "aria-hidden": true as const, size: 16, strokeWidth: 2 };
  switch (stepId) {
    case "pi":
      return <FileSpreadsheet {...props} />;
    case "purchase-order":
      return <ShoppingCart {...props} />;
    case "contract-attachment":
      return <Files {...props} />;
    case "allocation":
      return <PackageCheck {...props} />;
    case "shipment":
      return <Ship {...props} />;
    case "commercial-invoice":
      return <ReceiptText {...props} />;
    case "products":
      return <Boxes {...props} />;
  }
}
