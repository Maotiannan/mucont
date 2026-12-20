"use client";

import {
  createContext,
  createElement,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";

import {
  defaultBusinessListUrlState,
  nextBusinessListUrlState,
} from "@/lib/businessWorkflow";
import type {
  BusinessListUrlState,
  BusinessScreenId,
  BusinessWorkspaceLocation,
} from "@/lib/businessWorkflow";
import {
  emptyBusinessWorkspaceState,
  pruneBusinessWorkspaceStateIds,
  readBusinessWorkspaceState,
  writeBusinessWorkspaceState,
} from "@/lib/businessWorkspaceState";
import type {
  BusinessWorkspaceState,
  BusinessWorkspaceStateValidIds,
} from "@/lib/businessWorkspaceState";

type BusinessScreenStateContextValue = {
  location: BusinessWorkspaceLocation;
  onListStateChange: (screenId: BusinessScreenId, state: BusinessListUrlState) => void;
};

const BusinessScreenStateContext = createContext<BusinessScreenStateContextValue | null>(null);

export function BusinessScreenStateProvider({
  children,
  location,
  onListStateChange,
}: {
  children: ReactNode;
  location: BusinessWorkspaceLocation;
  onListStateChange: BusinessScreenStateContextValue["onListStateChange"];
}) {
  const value = useMemo(
    () => ({ location, onListStateChange }),
    [location, onListStateChange],
  );
  return createElement(BusinessScreenStateContext.Provider, { value }, children);
}

export function useBusinessScreenState(screenId: BusinessScreenId, tableKey: string) {
  const context = useContext(BusinessScreenStateContext);
  if (!context) {
    throw new Error("useBusinessScreenState must be used inside BusinessScreenStateProvider");
  }

  const storageKey = useMemo(() => `${screenId}:${tableKey}`, [screenId, tableKey]);
  const [currentTabState, setCurrentTabState] = useState<BusinessWorkspaceState>(emptyBusinessWorkspaceState);
  const [currentTabStateReady, setCurrentTabStateReady] = useState(false);
  const currentTabStateRef = useRef(currentTabState);
  const scrollElementRef = useRef<HTMLElement | null>(null);
  const detachScrollRef = useRef<(() => void) | null>(null);
  const restoreFrameRef = useRef<number | null>(null);
  const restoringScrollRef = useRef(false);

  const persistCurrentTabState = useCallback((next: BusinessWorkspaceState, publish: boolean) => {
    currentTabStateRef.current = next;
    if (publish) {
      setCurrentTabState(next);
    }
    try { writeBusinessWorkspaceState(window.sessionStorage, screenId, tableKey, next); } catch { /* Restricted storage. */ }
  }, [screenId, tableKey]);

  const restoreScrollPosition = useCallback(() => {
    const element = scrollElementRef.current;
    if (!element || !currentTabStateReady) {
      return;
    }
    if (restoreFrameRef.current !== null) {
      window.cancelAnimationFrame(restoreFrameRef.current);
    }
    restoreFrameRef.current = window.requestAnimationFrame(() => {
      restoreFrameRef.current = window.requestAnimationFrame(() => {
        restoreFrameRef.current = null;
        const state = currentTabStateRef.current;
        restoringScrollRef.current = true;
        element.scrollLeft = Math.min(state.scrollLeft, Math.max(0, element.scrollWidth - element.clientWidth));
        window.scrollTo({
          top: Math.min(state.scrollTop, Math.max(0, document.documentElement.scrollHeight - window.innerHeight)),
        });
        window.requestAnimationFrame(() => {
          restoringScrollRef.current = false;
        });
      });
    });
  }, [currentTabStateReady]);

  const scrollContainerRef = useCallback((element: HTMLElement | null) => {
    detachScrollRef.current?.();
    detachScrollRef.current = null;
    scrollElementRef.current = element;
    if (!element) {
      return;
    }

    let scrollFrame: number | null = null;
    const captureScroll = () => {
      if (restoringScrollRef.current || scrollFrame !== null) {
        return;
      }
      scrollFrame = window.requestAnimationFrame(() => {
        scrollFrame = null;
        persistCurrentTabState(
          {
            ...currentTabStateRef.current,
            scrollLeft: element.scrollLeft,
          },
          false,
        );
      });
    };
    element.addEventListener("scroll", captureScroll, { passive: true });
    const resizeObserver = typeof ResizeObserver === "undefined"
      ? null
      : new ResizeObserver(() => restoreScrollPosition());
    resizeObserver?.observe(element);
    if (element.firstElementChild instanceof HTMLElement) {
      resizeObserver?.observe(element.firstElementChild);
    }
    detachScrollRef.current = () => {
      element.removeEventListener("scroll", captureScroll);
      resizeObserver?.disconnect();
      if (scrollFrame !== null) {
        window.cancelAnimationFrame(scrollFrame);
      }
    };
    restoreScrollPosition();
  }, [persistCurrentTabState, restoreScrollPosition]);

  useEffect(() => {
    let restored = emptyBusinessWorkspaceState();
    try { restored = readBusinessWorkspaceState(window.sessionStorage, screenId, tableKey); } catch { /* Restricted storage. */ }
    currentTabStateRef.current = restored;
    setCurrentTabState(restored);
    setCurrentTabStateReady(true);
  }, [screenId, storageKey, tableKey]);

  useEffect(() => {
    restoreScrollPosition();
  }, [currentTabStateReady, restoreScrollPosition]);

  useEffect(() => {
    if (!currentTabStateReady) {
      return;
    }
    let scrollFrame: number | null = null;
    const capturePageScroll = () => {
      if (restoringScrollRef.current || scrollFrame !== null) {
        return;
      }
      scrollFrame = window.requestAnimationFrame(() => {
        scrollFrame = null;
        persistCurrentTabState(
          { ...currentTabStateRef.current, scrollTop: Math.max(0, window.scrollY) },
          false,
        );
      });
    };
    window.addEventListener("scroll", capturePageScroll, { passive: true });
    restoreScrollPosition();
    return () => {
      window.removeEventListener("scroll", capturePageScroll);
      if (scrollFrame !== null) {
        window.cancelAnimationFrame(scrollFrame);
      }
    };
  }, [currentTabStateReady, persistCurrentTabState, restoreScrollPosition]);

  useEffect(() => () => {
    detachScrollRef.current?.();
    if (restoreFrameRef.current !== null) {
      window.cancelAnimationFrame(restoreFrameRef.current);
    }
  }, []);

  const setExpandedIds = useCallback((expandedIds: string[]) => {
    persistCurrentTabState({ ...currentTabStateRef.current, expandedIds }, true);
  }, [persistCurrentTabState]);

  const setSelectedIds = useCallback((selectedIds: string[]) => {
    persistCurrentTabState({ ...currentTabStateRef.current, selectedIds }, true);
  }, [persistCurrentTabState]);

  const pruneIds = useCallback((validIds: BusinessWorkspaceStateValidIds) => {
    const next = pruneBusinessWorkspaceStateIds(currentTabStateRef.current, validIds);
    if (next !== currentTabStateRef.current) {
      persistCurrentTabState(next, true);
    }
    return next;
  }, [persistCurrentTabState]);

  const listState = context.location.step === screenId
    ? context.location.list
    : defaultBusinessListUrlState;
  const setListState = useCallback((patch: Partial<BusinessListUrlState>) => {
    context.onListStateChange(screenId, nextBusinessListUrlState(listState, patch));
  }, [context, listState, screenId]);

  return {
    currentTabState,
    currentTabStateReady,
    listState,
    pruneIds,
    restoreScrollPosition,
    scrollContainerRef,
    setExpandedIds,
    setListState,
    setSelectedIds,
  };
}
