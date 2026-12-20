"use client";

import { useEffect, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import { BusinessDialog } from "./page/BusinessDialog";
import { captureCustomerProfile, fetchCustomerOptions } from "@/lib/customers";
import type { CustomerOption, CustomerProfileRead, CustomerReadTarget } from "@/lib/customers";

export function CustomerIdentityPicker({apiBaseUrl, onSelect, prepareTarget, onCancel,
  boundCustomerId, initialQuery = ""}: {
  apiBaseUrl?: string; onSelect: (read: CustomerProfileRead) => void | Promise<void>;
  prepareTarget: () => CustomerReadTarget | Promise<CustomerReadTarget>;
  onCancel: () => void; boundCustomerId?: string; initialQuery?: string;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [items, setItems] = useState<CustomerOption[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selecting, setSelecting] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [rebind, setRebind] = useState<CustomerOption | null>(null);
  const requestIds = useRef(new Map<string, string>());
  const sequence = useRef(0);

  useEffect(() => {
    const id = ++sequence.current;
    const controller = new AbortController();
    setItems([]); setCursor(null); setLoading(true); setError("");
    const timer = window.setTimeout(() => {
      void fetchCustomerOptions({apiBaseUrl, q: query, signal: controller.signal}).then(page => {
        if (id !== sequence.current) return;
        setItems(page.items); setCursor(page.nextCursor);
      }).catch(caught => {
        if (!controller.signal.aborted && id === sequence.current) setError(String(caught.message));
      }).finally(() => { if (id === sequence.current) setLoading(false); });
    }, 250);
    return () => { ++sequence.current; controller.abort(); window.clearTimeout(timer); };
  }, [apiBaseUrl, query]);

  async function more() {
    if (!cursor || loading) return;
    const id = sequence.current;
    setLoading(true); setError("");
    try {
      const page = await fetchCustomerOptions({apiBaseUrl, q: query, cursor});
      if (id !== sequence.current) return;
      setItems(current => [...new Map([...current, ...page.items].map(item => [item.customerId, item])).values()]);
      setCursor(page.nextCursor);
    } catch (caught) { if (id === sequence.current) setError((caught as Error).message); }
    finally { if (id === sequence.current) setLoading(false); }
  }

  async function choose(customer: CustomerOption, confirmedRebind = false) {
    if (selecting) return;
    if (boundCustomerId && boundCustomerId !== customer.customerId && !confirmedRebind) {
      setRebind(customer); return;
    }
    setSelecting(customer.customerId); setError("");
    try {
      const target = await prepareTarget();
      let requestId = requestIds.current.get(customer.customerId);
      if (!requestId) { requestId = crypto.randomUUID(); requestIds.current.set(customer.customerId, requestId); }
      const read = await captureCustomerProfile({apiBaseUrl, customerId: customer.customerId, requestId,
        target: {...target, allow_rebind: confirmedRebind}});
      await onSelect(read);
      onCancel();
    } catch (caught) { setError((caught as Error).message); }
    finally { setSelecting(null); }
  }

  return <BusinessDialog title="选择客户" size="large" onCancel={selecting ? undefined : onCancel}
    headerAction={<button type="button" className="iconMiniButton" aria-label="关闭客户选择" disabled={Boolean(selecting)} onClick={onCancel}><X size={16}/></button>}>
    <div className="compactActionLine"><Search size={16}/><input aria-label="搜索客户" placeholder="姓名、公司、电话、唛头或订单别名"
      value={query} disabled={Boolean(selecting)} onChange={event => setQuery(event.target.value)}/></div>
    {error ? <p role="alert">{error}</p> : null}
    {rebind ? <div className="formSection"><p>将当前单据的客户更换为 {rebind.companyName || rebind.name || rebind.mark}。仅修改当前单据，已保存的上游单据保持原客户。</p>
      <button type="button" className="primaryButton" disabled={Boolean(selecting)} onClick={() => void choose(rebind, true)}>确认更换客户</button>
      <button type="button" className="secondaryButton" onClick={() => setRebind(null)}>取消更换</button></div> : null}
    <div className="denseBusinessTableWrap"><table className="denseBusinessTable"><thead><tr><th>唛头</th><th>姓名</th><th>公司</th><th>订单名及别名</th><th>客户编码</th><th>操作</th></tr></thead><tbody>
      {items.map(customer => <tr key={customer.customerId}><td>{customer.mark || "—"}</td><td>{customer.name || "—"}</td><td>{customer.companyName || "—"}</td>
        <td>{customer.orderNames?.join(" / ") || "—"}</td><td>{customer.customerId}</td><td><button type="button" className="secondaryButton denseTableButton" disabled={Boolean(selecting)}
          onClick={() => void choose(customer)}>{selecting === customer.customerId ? "读取中" : "选择"}</button></td></tr>)}
      {!loading && !items.length ? <tr><td colSpan={6}>未找到客户</td></tr> : null}
    </tbody></table></div>
    {loading ? <p role="status">正在搜索客户…</p> : null}
    {cursor ? <button type="button" className="secondaryButton" disabled={loading || Boolean(selecting)} onClick={() => void more()}>加载更多</button> : null}
  </BusinessDialog>;
}
