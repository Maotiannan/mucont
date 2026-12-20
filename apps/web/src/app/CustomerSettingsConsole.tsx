"use client";

import { LocalCustomerEditor } from "./LocalCustomerEditor";
import { usesStaffLogin } from "@/lib/auth";
import { useEffect, useRef, useState } from "react";

import { useBusinessNotice } from "@/components/page";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import { fetchCustomerMasterDataPage, type CustomerMasterRow } from "@/lib/customers";

export function CustomerSettingsConsole({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [editing, setEditing] = useState<CustomerMasterRow | null | undefined>();
  const local = !usesStaffLogin() && process.env.NEXT_PUBLIC_EXTERNAL_DIRECTORY !== "true";
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<CustomerMasterRow[]>([]);
  const [loadedQuery, setLoadedQuery] = useState("");
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const activeRead = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useBusinessNotice({ error });

  async function loadCustomers(nextQuery = query, cursor: string | null = null) {
    activeRead.current?.abort();
    const controller = new AbortController();
    activeRead.current = controller;
    setLoading(true);
    setError(null);
    try {
      const page = await fetchCustomerMasterDataPage({ apiBaseUrl, query: nextQuery, cursor, signal: controller.signal });
      if (controller.signal.aborted) return;
      setRows(current => cursor
        ? Array.from(new Map([...current, ...page.items].map(row => [row.customer_id, row])).values())
        : page.items);
      setLoadedQuery(nextQuery.trim());
      setNextCursor(page.nextCursor ?? null);
    } catch (caught) {
      if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "客户信息读取失败");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    void loadCustomers("");
    return () => activeRead.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl]);

  return (
    <div className="businessPanel settingsPanelBody customerSettings">
      {editing !== undefined && <LocalCustomerEditor row={editing} apiBaseUrl={apiBaseUrl} onClose={()=>setEditing(undefined)}
        onSaved={()=>{setEditing(undefined); setQuery("");void loadCustomers("");}} />}
      <div className="compactActionLine">
        <input
          className="cellInput" aria-label="搜索客户"
          value={query}
          placeholder="搜索姓名、公司、电话、唛头或订单别名"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void loadCustomers();
            }
          }}
        />
        <button className="secondaryButton" disabled={loading} type="button" onClick={() => void loadCustomers()}>
          搜索
        </button>
        {local && <button className="primaryButton" type="button" onClick={()=>setEditing(null)}>新建客户</button>}
      </div>
      {error ? <p className="formError">{error}</p> : null}
      <div className="denseBusinessTableWrap">
        <table className="denseBusinessTable">
          <thead>
            <tr>
              <th>客户</th>
              <th>公司名称</th>
              <th>唛头</th>
              <th>客户编号</th>
              <th>ORDER NO</th>
              <th>电话</th>
              <th>地址</th>
              <th>最近更新</th>
              <th>状态</th>{local && <th>操作</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.customer_id}>
                <td>{row.display_name || "—"}</td>
                <td>{row.legal_name || "—"}</td>
                <td>{row.marks?.join(" / ")}</td>
                <td>{row.customer_code || (local ? row.customer_id.slice(0,8).toUpperCase() : row.muledger_customer_id)}</td>
                <td>{row.order_names.join(" / ")}</td>
                <td>{row.phone || ""}</td>
                <td>{row.shipping_address || row.billing_address || ""}</td>
                <td>{formatBusinessDateTime(row.source_updated_at)}</td>
                <td>{row.has_formal_ledger_code ? (row.is_active ? "启用" : "停用") : "历史临时记录"}</td>
                {local && <td><button className="secondaryButton" type="button" disabled={!row.is_active || !row.muledger_customer_id.startsWith("mc-")} onClick={()=>setEditing(row)}>编辑</button></td>}
              </tr>
            ))}
            {!loading && !error && rows.length === 0 ? <tr><td colSpan={local ? 10 : 9}>暂无客户信息</td></tr> : null}
          </tbody>
        </table>
      </div>
      {nextCursor && query.trim() === loadedQuery ? (
        <button className="secondaryButton" disabled={loading} type="button"
          onClick={() => void loadCustomers(loadedQuery, nextCursor)}>加载更多客户</button>
      ) : null}
    </div>
  );
}
