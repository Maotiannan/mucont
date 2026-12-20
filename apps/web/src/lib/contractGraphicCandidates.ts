import {
  fetchContractGraphicCandidateBatch,
  type ContractGraphicAsset,
  type ContractGraphicCandidateBatch,
  type ContractGraphicCandidateModule,
  type ContractGraphicCandidateReference,
} from "./products.ts";

export type GraphicCandidateGroup = {
  group_id: string;
  product_category: string;
  lines: Array<{ product_id?: string | null; item_no?: string | null }>;
};
const modules: ContractGraphicCandidateModule[] = ["packing", "quality", "other", "side_mark"];

export function graphicCandidateIdentity(customerKey: string, groups: GraphicCandidateGroup[]): string {
  return JSON.stringify([customerKey, groups.map(group => [group.group_id, contextsForGroup(group)])]);
}

function contextsForGroup(group: GraphicCandidateGroup) {
  const contexts = new Map<string, { product_id: string; item_no: string; category: string }>();
  for (const line of group.lines) {
    const context = { product_id: line.product_id?.trim() ?? "", item_no: line.item_no?.trim() ?? "",
      category: group.product_category.trim() };
    if (Object.values(context).some(Boolean)) contexts.set(JSON.stringify(context), context);
  }
  if (!contexts.size && group.product_category.trim()) {
    const context = { product_id: "", item_no: "", category: group.product_category.trim() };
    contexts.set(JSON.stringify(context), context);
  }
  return [...contexts.values()];
}

function firstOccurrence(assets: ContractGraphicAsset[]): ContractGraphicAsset[] {
  const seen = new Set<string>();
  return assets.filter(asset => {
    if (!asset.asset_id || seen.has(asset.asset_id)) return false;
    seen.add(asset.asset_id);
    return true;
  });
}

export async function loadContractGraphicCandidates(input: {
  apiBaseUrl: string; customerKey: string; groups: GraphicCandidateGroup[]; signal: AbortSignal;
  fetchBatch?: typeof fetchContractGraphicCandidateBatch;
}): Promise<{ candidates: Record<string, ContractGraphicAsset[]>; failedBatches: number }> {
  const contextMap = new Map<string, { key: string; customer_key: string; product_id: string; item_no: string; category: string }>();
  const groupKeys = input.groups.map(group => contextsForGroup(group).map(context => {
    const identity = JSON.stringify([input.customerKey, context]);
    if (!contextMap.has(identity)) contextMap.set(identity, { ...context, customer_key: input.customerKey, key: `c${contextMap.size}` });
    return contextMap.get(identity)!.key;
  }));
  const contexts = [...contextMap.values()];
  const chunks = Array.from({ length: Math.max(1, Math.ceil(contexts.length / 100)) }, (_, index) => contexts.slice(index * 100, (index + 1) * 100));
  const responses: Array<ContractGraphicCandidateBatch | undefined> = new Array(chunks.length);
  let next = 0, failedBatches = 0;
  async function consume() {
    while (next < chunks.length && !input.signal.aborted) {
      const index = next++;
      try {
        responses[index] = await (input.fetchBatch ?? fetchContractGraphicCandidateBatch)({
          apiBaseUrl: input.apiBaseUrl, signal: input.signal,
          payload: { contexts: chunks[index], modules, include_globals: index === 0 },
        });
      } catch (error) {
        if (input.signal.aborted) throw error;
        failedBatches++;
      }
    }
  }
  await Promise.all([consume(), consume()]);
  if (input.signal.aborted) throw new Error("candidate request cancelled");
  const assets: Record<string, ContractGraphicAsset> = {};
  const matches: ContractGraphicCandidateBatch["contexts"] = {};
  for (const response of responses) {
    if (!response) continue;
    for (const asset of Object.values(response.assets)) {
      const current = assets[asset.asset_id];
      if (!current || asset.updated_at >= current.updated_at) assets[asset.asset_id] = asset;
    }
    Object.assign(matches, response.contexts);
  }
  const decode = (refs: ContractGraphicCandidateReference[]) => refs.map(ref => {
    const asset = assets[ref.asset_id];
    if (!asset) throw new Error("图库响应缺少资产元信息");
    return { ...asset, match_level: ref.match_level };
  });
  const candidates: Record<string, ContractGraphicAsset[]> = {};
  for (const module of modules) {
    const global = responses[0]?.globals[module];
    const all = global ? decode(global.all) : undefined;
    const other = global ? decode(global.otherGlobal).filter(asset => asset.asset_type === "其它图"
      && asset.categories.some(category => category.trim() === "全部品类")) : undefined;
    const documentAssets: ContractGraphicAsset[] = [];
    let documentComplete = true;
    input.groups.forEach((group, index) => {
      if (groupKeys[index].every(key => matches[key]?.[module] !== undefined)) {
        const direct = firstOccurrence(groupKeys[index].flatMap(key => decode(matches[key][module])));
        candidates[`${group.group_id}:${module}:current`] = direct;
        documentAssets.push(...direct);
      } else documentComplete = false;
      if (all) candidates[`${group.group_id}:${module}:all`] = all;
      if (other) candidates[`${group.group_id}:${module}:otherGlobal`] = other;
    });
    if (module === "other") {
      if (documentComplete) candidates["document:other:current"] = firstOccurrence(documentAssets);
      if (all) candidates["document:other:all"] = all;
      if (other) candidates["document:other:otherGlobal"] = other;
    }
  }
  return { candidates, failedBatches };
}
