"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  participantsNeedingLeaveWork,
  runBusinessLeaveAttempt,
  type BusinessLeaveFailureChoice,
  type BusinessLeaveParticipant,
} from "../../lib/businessLeaveProtection";
import { userFacingErrorMessage } from "../../lib/userFacingErrors";

import {
  BusinessLeaveFailureDialog,
  type BusinessLeaveFailureRequest,
} from "./BusinessLeaveFailureDialog";
import { useBusinessNoticeService } from "./BusinessNoticeProvider";

type BusinessLeaveProtectionService = {
  register: (participant: BusinessLeaveParticipant) => () => void;
  requestLeave: (action: () => void | Promise<void>) => Promise<boolean>;
};

const BusinessLeaveProtectionContext = createContext<BusinessLeaveProtectionService | null>(null);
const LEAVE_NOTICE_SOURCE = "business-leave-protection";
const LEAVE_NOTICE_ID = "business-leave-save";

export function BusinessLeaveProtectionProvider({ children }: { children: ReactNode }) {
  const businessNotice = useBusinessNoticeService();
  const businessNoticeRef = useRef(businessNotice);
  const participantsRef = useRef<Map<symbol, BusinessLeaveParticipant>>(new Map());
  const activeLeaveRef = useRef<Promise<boolean> | null>(null);
  const failureResolverRef = useRef<((choice: BusinessLeaveFailureChoice) => void) | null>(null);
  const [failureRequest, setFailureRequest] = useState<BusinessLeaveFailureRequest | null>(null);
  businessNoticeRef.current = businessNotice;

  const register = useCallback((participant: BusinessLeaveParticipant) => {
    const token = Symbol(participant.id);
    participantsRef.current.set(token, participant);
    return () => {
      participantsRef.current.delete(token);
    };
  }, []);

  const currentParticipants = useCallback(
    () => Array.from(participantsRef.current.values()),
    [],
  );

  const chooseAfterFailure = useCallback(({
    error,
    labels,
  }: {
    error: unknown;
    labels: string[];
  }): Promise<BusinessLeaveFailureChoice> => {
    failureResolverRef.current?.("stay");
    return new Promise<BusinessLeaveFailureChoice>((resolve) => {
      failureResolverRef.current = resolve;
      setFailureRequest({
        id: leaveRequestId(),
        labels,
        summary: userFacingErrorMessage(error, { action: "保存离开前的修改" }),
      });
    });
  }, []);

  const resolveFailure = useCallback((choice: BusinessLeaveFailureChoice) => {
    const resolve = failureResolverRef.current;
    failureResolverRef.current = null;
    setFailureRequest(null);
    resolve?.(choice);
  }, []);

  const requestLeave = useCallback((action: () => void | Promise<void>): Promise<boolean> => {
    if (activeLeaveRef.current) {
      return activeLeaveRef.current;
    }

    const run = (async () => {
      const activeElement = document.activeElement;
      if (activeElement instanceof HTMLElement) {
        activeElement.blur();
      }
      await Promise.resolve();

      if (!participantsNeedingLeaveWork(currentParticipants()).length) {
        await action();
        return true;
      }

      businessNoticeRef.current.start(LEAVE_NOTICE_SOURCE, {
        id: LEAVE_NOTICE_ID,
        title: "正在保存离开前的修改",
        summary: "保存完成后将自动继续当前操作",
      });
      try {
        return await runBusinessLeaveAttempt({
          getParticipants: currentParticipants,
          action,
          chooseAfterFailure: async (context) => {
            businessNoticeRef.current.clear(LEAVE_NOTICE_SOURCE, LEAVE_NOTICE_ID);
            const choice = await chooseAfterFailure(context);
            if (choice === "retry") {
              businessNoticeRef.current.start(LEAVE_NOTICE_SOURCE, {
                id: LEAVE_NOTICE_ID,
                title: "正在保存离开前的修改",
                summary: "正在重试，保存完成后将自动继续当前操作",
              });
            }
            return choice;
          },
        });
      } finally {
        businessNoticeRef.current.clear(LEAVE_NOTICE_SOURCE, LEAVE_NOTICE_ID);
      }
    })();

    let tracked: Promise<boolean>;
    tracked = run.finally(() => {
      if (activeLeaveRef.current === tracked) {
        activeLeaveRef.current = null;
      }
    });
    activeLeaveRef.current = tracked;
    return tracked;
  }, [chooseAfterFailure, currentParticipants]);

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!participantsNeedingLeaveWork(currentParticipants()).length) {
        return;
      }
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [currentParticipants]);

  useEffect(
    () => () => {
      participantsRef.current.clear();
      failureResolverRef.current?.("stay");
      failureResolverRef.current = null;
    },
    [],
  );

  const service = useMemo<BusinessLeaveProtectionService>(
    () => ({ register, requestLeave }),
    [register, requestLeave],
  );

  return (
    <BusinessLeaveProtectionContext.Provider value={service}>
      {children}
      {failureRequest ? (
        <BusinessLeaveFailureDialog request={failureRequest} onChoose={resolveFailure} />
      ) : null}
    </BusinessLeaveProtectionContext.Provider>
  );
}

export function useBusinessLeaveProtection(): Pick<BusinessLeaveProtectionService, "requestLeave"> {
  const service = useContext(BusinessLeaveProtectionContext);
  if (!service) {
    throw new Error("useBusinessLeaveProtection must be used inside BusinessLeaveProtectionProvider");
  }
  return { requestLeave: service.requestLeave };
}

export function useBusinessLeaveParticipant(participant: BusinessLeaveParticipant | null): void {
  const service = useContext(BusinessLeaveProtectionContext);
  if (!service) {
    throw new Error("useBusinessLeaveParticipant must be used inside BusinessLeaveProtectionProvider");
  }
  const participantRef = useRef(participant);
  participantRef.current = participant;
  const participantId = participant?.id ?? null;

  useEffect(() => {
    if (!participantId) {
      return;
    }
    const initial = participantRef.current;
    if (!initial) {
      return;
    }
    return service.register({
      get id() {
        return participantRef.current?.id ?? initial.id;
      },
      get label() {
        return participantRef.current?.label ?? initial.label;
      },
      isDirty: () => participantRef.current?.isDirty() ?? false,
      isSaving: () => participantRef.current?.isSaving?.() ?? false,
      save: () => participantRef.current?.save() ?? Promise.resolve(),
      discard: () => participantRef.current?.discard?.(),
    });
  }, [participantId, service]);
}

function leaveRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `leave-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
