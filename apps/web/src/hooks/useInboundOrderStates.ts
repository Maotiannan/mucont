"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  fetchInboundOrderStates,
} from "@/lib/inboundOrders";
import type {
  InboundOrderTarget,
} from "@/lib/inboundOrders";
import {
  InboundOrderStateController,
} from "@/lib/inboundOrderState";
import type { InboundOrderStateMap } from "@/lib/inboundOrderState";


export function useInboundOrderStates(input: {
  targets: InboundOrderTarget[];
  apiBaseUrl?: string | null;
  onError?: (error: unknown) => void;
}) {
  const controllerRef = useRef(new InboundOrderStateController());
  const targetsRef = useRef(input.targets);
  const onErrorRef = useRef(input.onError);
  const fullRequestRef = useRef<{ generation: number; controller: AbortController | null }>({
    generation: 0,
    controller: null,
  });
  const [states, setStates] = useState<InboundOrderStateMap>({});
  targetsRef.current = input.targets;
  onErrorRef.current = input.onError;

  const refreshTargets = useCallback(async (targets: InboundOrderTarget[]) => {
    if (!targets.length) {
      return;
    }
    const request = controllerRef.current.begin(targets);
    try {
      const fetched = await fetchInboundOrderStates({
        apiBaseUrl: input.apiBaseUrl,
        targets,
      });
      setStates({ ...controllerRef.current.merge(request, fetched) });
    } catch (error) {
      onErrorRef.current?.(error);
    }
  }, [input.apiBaseUrl]);

  const refreshAll = useCallback(async () => {
    fullRequestRef.current.controller?.abort();
    const generation = fullRequestRef.current.generation + 1;
    const abortController = new AbortController();
    fullRequestRef.current = { generation, controller: abortController };
    const targets = targetsRef.current;
    if (!targets.length) {
      controllerRef.current.states = {};
      setStates({});
      return;
    }
    const request = controllerRef.current.begin(targets);
    try {
      const fetched = await fetchInboundOrderStates({
        apiBaseUrl: input.apiBaseUrl,
        targets,
        signal: abortController.signal,
      });
      if (fullRequestRef.current.generation === generation) {
        setStates({ ...controllerRef.current.replace(request, fetched) });
      }
    } catch (error) {
      if (!abortController.signal.aborted) {
        onErrorRef.current?.(error);
      }
    }
  }, [input.apiBaseUrl]);

  const invalidate = useCallback((targets: InboundOrderTarget[]) => {
    setStates({ ...controllerRef.current.invalidate(targets) });
  }, []);

  const targetSignature = input.targets
    .map((target) => `${target.trigger_kind}:${target.trigger_id}`)
    .join("\n");

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshAll(), 180);
    return () => {
      window.clearTimeout(timer);
      fullRequestRef.current.controller?.abort();
    };
  }, [refreshAll, targetSignature]);

  return { states, invalidate, refreshTargets, refreshAll };
}
