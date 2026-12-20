"use client";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { useEffect, useRef, useState } from "react";
import { fetchInvoiceOrderConflicts, type InvoiceBatchDetail, type InvoiceOrderConflicts } from "@/lib/shipmentWorkflow";

export function useInvoiceOrderConflicts(detail: InvoiceBatchDetail | null, apiBaseUrl?: string) {
  const latest = useRef(detail); latest.current = detail;
  const key = JSON.stringify(detail ? [detail.batch.id, detail.batch.order_display_numbers,
    [...new Set(detail.lines.map(line => line.order_no))], detail.batch.ledger_delivery?.state] : null);
  const [state,setState] = useState<{key:string;result:InvoiceOrderConflicts | null}>({key:"",result:null});
  useEffect(() => {
    if (!latest.current || (usesStaffLogin() && !(staffCan("finance.read") && staffCan("customer.read")))) return;
    const controller=new AbortController();
    const timer=setTimeout(() => {
      const current=latest.current;
      if (!current) return;
      void fetchInvoiceOrderConflicts({apiBaseUrl,payload:{invoice_batch_id:current.batch.id},signal:controller.signal})
        .then(result => {
          if (controller.signal.aborted) return;
          const matchedVersion=result.source_version===latest.current?.batch.row_version;
          setState({key,result:matchedVersion ? result : {state:"unavailable",source_version:result.source_version,
            items:[],message:"发票资料已变化，请刷新后核对账务订单"}});
        })
        .catch(() => { if (!controller.signal.aborted) setState({key,result:{state:"unavailable",source_version:0,
          items:[],message:"暂时无法核对账务订单，不能据此判断没有重复；可继续编辑"}}); });
    },300);
    return () => {clearTimeout(timer);controller.abort();};
  },[key,apiBaseUrl]);
  return state.key===key ? state.result : null;
}
