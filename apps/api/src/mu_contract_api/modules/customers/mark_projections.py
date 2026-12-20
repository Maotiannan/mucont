"""Business projections of live marks; never mutate persisted source snapshots."""
from collections import defaultdict
from copy import deepcopy
from sqlalchemy import select
from . import master_marks
from .document_identity import DocumentCustomerRef, pi_profile_evidence
from .master_marks import local_customer_marks, mark_snapshot


def invoice_detail(value, *, session_factory):
    marks = local_customer_marks([line.customer_id for line in value.lines], session_factory=session_factory)
    profiles = deepcopy(value.customer_profiles)
    lines = []
    for line in value.lines:
        mark = marks[line.customer_id]
        lines.append(line.model_copy(update={"snapshot":mark_snapshot(line.snapshot, mark)}))
        profile = profiles.get(line.customer_id)
        if profile is not None:
            profile["mark_sync"] = mark.metadata()
            if mark.available: profile["text"] = {**profile.get("text",{}), "mark":mark.mark or ""}
    return value.model_copy(update={"lines":lines,"customer_profiles":profiles,
        "mark_sync":{identity:mark.metadata() for identity,mark in marks.items()}})


def pi_customer_mark(order_no, customer_id, *, pi_id="", read_id=None, ledger_id=None, session_factory, strict, settings=None):
    read = master_marks.generation_marks if strict else local_customer_marks
    marks = read({customer_id: DocumentCustomerRef(customer_id, order_no, profile=pi_profile_evidence(pi_id, read_id, ledger_id, customer_id))},
                 session_factory=session_factory, settings=settings)
    return marks[customer_id] if marks is not None else None


def pi_payload(value, *, pi_id="", session_factory, strict=False, settings=None):
    if getattr(session_factory,"kw",{}).get("info",{}).get("staff") and not strict:
        return value
    customer = value.get("customer") or {}
    mark = pi_customer_mark(value.get("order_no") or "", customer.get("customer_id") or "",
                            pi_id=pi_id, read_id=customer.get("profile_read_id"),
                            ledger_id=customer.get("muledger_customer_id"), session_factory=session_factory,
                            strict=strict, settings=settings)
    if mark is None:
        return value
    return {**value,"customer":{**customer,"mark_sync":mark.metadata(),**({"mark":mark.mark or ""} if mark.available else {})}}


def workflow_rows(value, *, session_factory, worklist_refs=None):
    rows = value.rows if hasattr(value,"rows") else value.lines if hasattr(value,"lines") else value.items
    sources = worklist_refs if worklist_refs is not None else [row.customer_id for row in rows if row.customer_id]
    marks = local_customer_marks(sources, session_factory=session_factory)
    projected = []
    for row in rows:
        mark = marks.get(row.row_id if worklist_refs is not None else row.customer_id)
        if mark is None: projected.append(row); continue
        field = "source_snapshot" if hasattr(row,"source_snapshot") else "snapshot"
        projected.append(row.model_copy(update={field:mark_snapshot(getattr(row,field),mark)}))
    field = "rows" if hasattr(value,"rows") else "lines" if hasattr(value,"lines") else "items"
    return value.model_copy(update={field:projected})


def purchase_result(value, *, session_factory):
    from mu_contract_api.modules.orders.document_customers import purchase_document_refs
    data = value.model_dump(mode="json")
    rows = data.get("rows",data.get("orders",[]))
    summaries = data.get("items",data.get("order_summaries",[]))
    if data.get("summary") and isinstance(data["summary"],dict) and data["summary"].get("order_no"):
        summaries = [*summaries,data["summary"]]
    if session_factory.kw.get("info", {}).get("staff"):
        for row in (*rows, *summaries):
            row.pop("mark_sync", None)
        return data
    ids = {row["purchase_order_id"] for row in rows if row.get("purchase_order_id")}
    order_nos = {row["order_no"] for row in summaries if row.get("order_no")}
    with session_factory() as session:
        refs, _ = purchase_document_refs(session, order_ids=ids, order_nos=order_nos)
    by_order = {}
    for order_id, ref in refs.items():
        by_order.setdefault(ref.order_no, set()).add(order_id)
    marks = local_customer_marks(refs, session_factory=session_factory)
    for row in rows:
        mark=marks.get(row.get("purchase_order_id"))
        if mark:
            row["mark_sync"]=mark.metadata()
            if mark.available:
                row["mark"]=mark.mark or ""
                row["mark_image_path"] = _current_image(row.get("mark_image_path",""))
    for row in summaries:
        selected = [marks[identity] for identity in by_order.get(row.get("order_no"),[]) if identity in marks]
        row["mark_sync"] = {"state":"current" if selected and all(mark.available for mark in selected) else "unavailable"}
        if selected and all(mark.available for mark in selected):
            texts=list(dict.fromkeys(mark.mark or "" for mark in selected))
            row["mark"]="多个" if len(texts)>1 else texts[0]
            row["mark_inconsistent"]=len(texts)>1
            row["mark_image_path"]=_current_image(row.get("mark_image_path",""))
    # Return the JSON projection: optional sync metadata is not persisted.
    return data


def _current_image(path):
    from mu_contract_api.modules.orders.service import _is_system_mark_image_path
    return "" if _is_system_mark_image_path(path) else path


def attachment_draft(draft, *, session_factory, strict=False):
    from mu_contract_api.modules.orders.document_customers import purchase_document_refs

    # Staff reads deliberately defer the live lookup to issue time. Discard
    # previously projected warnings too, even when reopening a saved snapshot.
    if not strict and getattr(session_factory, "kw", {}).get("info", {}).get("staff"):
        return draft.model_copy(update={"mark_sync": {}})
    data = draft.model_dump(mode="json")
    lines = [line for group in data["groups"] for line in group["lines"]]
    order_ids = {data["purchase_order_id"], *(data["snapshot"].get("purchase_order_ids") or ())}
    order_ids.update(line["purchase_order_id"] for line in lines if line["purchase_order_id"])
    single_order = len(order_ids) == 1 and len({line["order_no"] for line in lines if line["order_no"]}) <= 1
    with session_factory() as session:
        refs, owners = purchase_document_refs(
            session, line_ids={line["line_id"] for line in lines}, order_ids=order_ids,
        )
    staff = session_factory.kw.get("info", {}).get("staff")
    sources = {}
    for line in lines:
        line_id = line["line_id"]
        if staff and (line_id not in owners or owners[line_id] not in refs):
            from fastapi import HTTPException
            raise HTTPException(403, "无法核实附页明细的采购来源，请重新选择明细")
        owner = owners.get(line_id) or line["purchase_order_id"]
        if not owner and single_order:
            owner = data["purchase_order_id"]
        # A combined draft's header only represents its first order.
        sources[line_id] = refs.get(owner) or DocumentCustomerRef(
            data["customer_id"] if single_order else "", line["order_no"],
        )
    read = master_marks.generation_marks if strict else local_customer_marks
    marks = read(sources, session_factory=session_factory)
    if marks is None:
        return draft
    all_texts = []
    has_empty_mark = False
    for group in data["groups"]:
        group_texts = []
        for line in group["lines"]:
            mark = marks[line["line_id"]]
            line["mark_from_master"] = mark.available
            if not mark.available:
                continue
            line["mark"] = mark.mark or ""
            line["mark_image_path"] = _current_image(line.get("mark_image_path", "")) if mark.mark else ""
            group_texts.append(line["mark"])
        if len(group_texts) == len(group["lines"]):
            group["mark_text"] = "\n\n".join(dict.fromkeys(text for text in group_texts if text))
            if "" in group_texts:
                has_empty_mark = True
                group["mark_image_path"] = ""
                group["mark_image_paths"] = []
            else:
                group["mark_image_path"] = _current_image(group.get("mark_image_path", ""))
                group["mark_image_paths"] = [path for path in group.get("mark_image_paths", []) if _current_image(path)]
            all_texts.extend(group_texts)
    if marks and all(mark.available for mark in marks.values()):
        data["mark_section"]["mark_text"] = "\n\n".join(dict.fromkeys(text for text in all_texts if text))
        data["mark_section"]["mark_image_path"] = (
            "" if has_empty_mark else _current_image(data["mark_section"].get("mark_image_path", ""))
        )
    if staff:
        data["mark_sync"] = {line_id: mark.metadata() for line_id, mark in marks.items()}
        return type(draft).model_validate(data)
    # Existing consumers key metadata by local customer. Only split by line
    # when the same placeholder actually denotes multiple customers or states.
    by_customer = defaultdict(set)
    for line_id, ref in sources.items():
        by_customer[ref.customer_id].add(marks[line_id])
    data["mark_sync"] = {
        (ref.customer_id if ref.customer_id and len(by_customer[ref.customer_id]) == 1 else line_id):
        marks[line_id].metadata() for line_id, ref in sources.items()
    }
    return type(draft).model_validate(data)


def attachment_directory(value, *, session_factory):
    from mu_contract_api.modules.orders.document_customers import purchase_document_refs
    data=value.model_dump(mode="json")
    if session_factory.kw.get("info", {}).get("staff"):
        for item in data["items"]:
            item["directory_summary"].pop("mark_sync", None)
        return data
    line_ids={identity for item in data['items'] for identity in item.get('line_ids',[])}
    with session_factory() as session:
        refs, bindings = purchase_document_refs(session, line_ids=line_ids,
            order_ids={item['purchase_order_id'] for item in data['items']})
    marks=local_customer_marks(refs,session_factory=session_factory)
    for item in data['items']:
        identities={bindings.get(line_id) for line_id in item.get('line_ids',[])}
        if not item.get('line_ids'): identities={item['purchase_order_id']}
        selected=[marks[identity] for identity in identities if identity in marks]
        summary=item['directory_summary']
        complete = bool(selected) and len(selected) == len(identities) and all(mark.available for mark in selected)
        summary['mark_sync']={'state':'current' if complete else 'unavailable'}
        if complete:
            texts=list(dict.fromkeys(mark.mark or '' for mark in selected))
            summary['mark_text']='多个' if len(texts)>1 else texts[0]
            summary['mark_image_path']=_current_image(summary.get('mark_image_path',''))
            summary['mark_image_paths']=[path for path in summary.get('mark_image_paths',[]) if _current_image(path)]
    return data


class MarkSearchMapping(dict):
    def __init__(self, marks):
        super().__init__({identity:mark.mark or '' if mark.available else '' for identity,mark in marks.items()})
        self.incomplete = any(not mark.available for mark in marks.values())


def purchase_search_marks(query, *, session_factory):
    if not str(query or '').strip(): return None
    from mu_contract_api.modules.orders.document_customers import purchase_document_refs
    with session_factory() as session:
        refs, _ = purchase_document_refs(session, all_orders=True)
    result=local_customer_marks(refs,session_factory=session_factory,fresh=True)
    return MarkSearchMapping(result)


def attachment_search_marks(query, *, session_factory):
    values=purchase_search_marks(query,session_factory=session_factory)
    if values is None: return None
    from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
    with session_factory() as session:
        bindings=dict(session.execute(select(PurchaseOrderLineRecord.id,PurchaseOrderLineRecord.purchase_order_id)).all())
        bindings.update({order_id: order_id for order_id in values})
        return bindings, values
