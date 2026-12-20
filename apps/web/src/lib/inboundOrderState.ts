import type {
  InboundOrderGenerationState,
  InboundOrderTarget,
  InboundOrderTriggerKind,
} from "./inboundOrders.ts";


export type InboundOrderStateMap = Record<string, InboundOrderGenerationState>;

export type InboundOrderStateRequest = {
  targets: InboundOrderTarget[];
  versions: ReadonlyMap<string, number>;
};

export function inboundOrderStateKey(
  triggerKind: InboundOrderTriggerKind,
  triggerId: string,
): string {
  return `${triggerKind}:${triggerId}`;
}

export class InboundOrderStateController {
  states: InboundOrderStateMap = {};
  readonly #versions = new Map<string, number>();

  begin(targets: InboundOrderTarget[]): InboundOrderStateRequest {
    return {
      targets: [...targets],
      versions: new Map(
        targets.map((target) => {
          const key = inboundOrderStateKey(target.trigger_kind, target.trigger_id);
          return [key, this.#versions.get(key) ?? 0];
        }),
      ),
    };
  }

  invalidate(targets: InboundOrderTarget[]): InboundOrderStateMap {
    const next = { ...this.states };
    for (const target of targets) {
      const key = inboundOrderStateKey(target.trigger_kind, target.trigger_id);
      this.#versions.set(key, (this.#versions.get(key) ?? 0) + 1);
      delete next[key];
    }
    this.states = next;
    return this.states;
  }

  merge(
    request: InboundOrderStateRequest,
    states: InboundOrderGenerationState[],
  ): InboundOrderStateMap {
    const requestedKeys = new Set(
      request.targets.map((target) => inboundOrderStateKey(target.trigger_kind, target.trigger_id)),
    );
    const next = { ...this.states };
    for (const state of states) {
      const key = inboundOrderStateKey(state.trigger_kind, state.trigger_id);
      if (
        requestedKeys.has(key)
        && request.versions.get(key) === (this.#versions.get(key) ?? 0)
      ) {
        next[key] = state;
      }
    }
    this.states = next;
    return this.states;
  }

  replace(request: InboundOrderStateRequest, states: InboundOrderGenerationState[]): InboundOrderStateMap {
    const next = { ...this.states };
    for (const target of request.targets) {
      const key = inboundOrderStateKey(target.trigger_kind, target.trigger_id);
      if (request.versions.get(key) === (this.#versions.get(key) ?? 0)) {
        delete next[key];
      }
    }
    this.states = next;
    return this.merge(request, states);
  }
}
