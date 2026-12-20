"""Request-local Ledger customer visibility for customer-bound documents.

Use persisted keys, never a submitted customer name, order number or owner.
A composite is eligible only when all of its source rows have a binding.
"""

from functools import cached_property
from weakref import ref

from fastapi import HTTPException
from sqlalchemy import bindparam, case, func, select
from sqlalchemy.exc import DontWrapMixin

from mu_contract_api.core.database import Base

from .models import Account
from .ownership import KINDS
from .staff import staff_call


def prepare_worker_scope():
    """Register the entire permission graph before either generation lane claims a job."""
    # A separate worker does not import API routers. Missing models must stop startup
    # rather than failing the first employee job or silently omitting a scope filter.
    from ..customers import models as customers  # noqa: F401
    from ..documents import models as documents  # noqa: F401
    from ..file_storage import models as storage  # noqa: F401
    from ..inbound_orders import models as inbound  # noqa: F401
    from ..invoice_sync import models as publications  # noqa: F401
    from ..orders import models as orders  # noqa: F401
    from ..products import models as products  # noqa: F401
    from ..real_flow import models as pi  # noqa: F401
    from ..sales import models as sales  # noqa: F401
    from ..shipments import models as shipments  # noqa: F401

    missing = KINDS.keys() - {mapper.local_table.name for mapper in Base.registry.mappers}
    if missing:
        raise RuntimeError(f"Missing document authorization models: {sorted(missing)}")


def directory_ids(settings, handle):
    """Read all pages under this employee session. Never reuse a partial directory."""
    result = set()
    cursors = set()
    args = {"search": "", "limit": 100}
    while True:
        page = staff_call(settings, "customers", args, handle)
        rows = page.get("customers")
        if not isinstance(rows, list) or len(rows) > 100 or "nextCursor" not in page:
            raise HTTPException(503, "客户授权列表不完整")
        for row in rows:
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or not key.strip() or key.startswith("local:"):
                raise HTTPException(503, "客户授权标识异常")
            result.add(key)
        cursor = page.get("nextCursor")
        if cursor is None:
            return tuple(result)
        if not isinstance(cursor, str) or not cursor or cursor in cursors or not rows:
            raise HTTPException(503, "客户授权分页异常")
        cursors.add(cursor)
        args = {**args, "cursor": cursor}


def _all_rows(parent, permitted):
    return (
        select(parent)
        .group_by(parent)
        .having(func.min(case((permitted, 1), else_=0)) == 1)
        .correlate(None)
    )


class CustomerScopeError(HTTPException, DontWrapMixin):
    """Preserve the authorization failure through SQLAlchemy's lazy bind parameter."""


class CustomerWorkflow:
    def __init__(self, settings, handle, dialect):
        self._load = lambda: directory_ids(settings, handle)
        self.dialect = dialect

    @cached_property
    def ids(self):
        try:
            return self._load()
        except HTTPException as exc:
            if exc.status_code in (401, 403):
                raise CustomerScopeError(exc.status_code, exc.detail) from None
            # A partial directory is neither an empty result nor a revocation.
            # Abort the statement before it can return incomplete records or write.
            raise CustomerScopeError(
                503,
                "暂时无法核实客户访问权限，请稍后重试",
                headers={"X-MuCont-Customer-Scope": "unavailable"},
            ) from None

    def _text(self, column, *path):
        if self.dialect == "postgresql":
            return func.json_extract_path_text(column, *path)
        return func.json_extract(column, "$." + ".".join(path))

    def _every_id(self, column, allowed):
        if self.dialect == "postgresql":
            elements = func.json_array_elements_text(
                case((func.json_typeof(column) == "array", column), else_=None)
            )
        else:
            elements = func.json_each(case((func.json_type(column) == "array", column), else_=None))
        values = elements.table_valued("value")
        present = select(1).select_from(values).correlate(column.table)
        return (
            present.exists()
            & ~present.where(values.c.value.is_(None) | values.c.value.not_in(allowed)).exists()
        )

    def attachment_sources(self, kind, permitted_lines):
        """A cover-order owner cannot inherit access to unrelated lines in a merge."""
        tables = Base.metadata.tables
        # Keep the source check in the same query but outside nested file and
        # batch aggregates, which exhaust the SQLite 3.45 parser stack.
        permitted_lines = permitted_lines.cte().select()
        if kind == "contract_attachment_drafts":
            draft = tables[kind].c
            return (
                select(draft.id)
                .where(self._every_id(draft.line_ids, permitted_lines))
                .correlate(None)
            )
        refs = tables["contract_attachment_file_lines"].c
        files = tables["contract_attachment_files"].c
        all_lines = _all_rows(refs.file_id, refs.purchase_order_line_id.in_(permitted_lines))
        batches = _all_rows(files.batch_id, files.id.in_(all_lines))
        if kind == "contract_attachment_batches":
            return batches
        if kind == "contract_attachment_files":
            return select(files.id).where(files.batch_id.in_(batches)).correlate(None)
        return select(refs.id).where(refs.file_id.in_(all_lines)).correlate(None)

    @cached_property
    def authorized_codes(self):
        # Resolve Ledger only for statements actually involving this scope.
        # A cached SQL compiler must not retain the employee session.
        request = ref(self)

        def resolve():
            current = request()
            return current.ids if current is not None else ()

        return bindparam("workflow_customers", callable_=resolve, expanding=True)

    @cached_property
    def documents(self):
        tables = Base.metadata.tables

        def keys(name, predicate):
            return select(tables[name].c.id).where(predicate).correlate(None)

        codes = self.authorized_codes
        c = tables["customers"].c
        customers = keys("customers", c.is_active.is_(True) & c.muledger_customer_id.in_(codes))
        result = {"customers": customers}
        for name in (
            "customer_addresses",
            "customer_contacts",
            "customer_marks",
            "customer_profile_reads",
            "inquiries",
            "quote_versions",
            "contracts",
            "purchase_orders",
            "shipment_worklist_rows",
            "packing_schemes",
            "details",
        ):
            result[name] = keys(name, tables[name].c.customer_id.in_(customers))
        for name, parent, field in (
            ("inquiry_items", "inquiries", "inquiry_id"),
            ("quote_items", "quote_versions", "quote_version_id"),
            ("quote_comments", "quote_versions", "quote_version_id"),
            ("contract_items", "contracts", "contract_id"),
            ("contract_files", "contracts", "contract_id"),
            ("contract_signatures", "contracts", "contract_id"),
            ("purchase_order_lines", "purchase_orders", "purchase_order_id"),
        ):
            result[name] = keys(name, tables[name].c[field].in_(result[parent]))

        pi = tables["business_pi_records"].c

        def linked_pi(payload):
            local = func.coalesce(
                func.nullif(self._text(payload, "customer", "customer_id"), ""), self._text(payload, "customer_id")
            )
            code = self._text(payload, "customer", "muledger_customer_id")
            return (
                select(1)
                .select_from(tables["customers"])
                .where(
                    c.id == local,
                    c.id.in_(customers),
                    code.is_(None) | (code == "") | (code == c.muledger_customer_id),
                )
                .correlate(payload.table)
                .exists()
            )

        result["business_pi_records"] = keys("business_pi_records", linked_pi(pi.pi_payload))
        version = tables["business_pi_generation_versions"].c
        result["business_pi_generation_versions"] = keys(
            "business_pi_generation_versions",
            version.pi_id.in_(result["business_pi_records"]) & linked_pi(version.pi_payload),
        )
        result["business_workflow_runs"] = result["business_pi_records"]

        draft = tables["contract_attachment_drafts"].c
        lines = result["purchase_order_lines"].cte().select()
        result["contract_attachment_drafts"] = keys(
            "contract_attachment_drafts",
            draft.purchase_order_id.in_(result["purchase_orders"])
            & self._every_id(draft.line_ids, lines),
        )
        refs = tables["contract_attachment_file_lines"].c
        files = tables["contract_attachment_files"].c
        safe_files = _all_rows(refs.file_id, refs.purchase_order_line_id.in_(lines))
        batches = _all_rows(
            files.batch_id,
            files.id.in_(safe_files) & files.purchase_order_id.in_(result["purchase_orders"]),
        )
        result["contract_attachment_batches"] = batches
        result["contract_attachment_files"] = keys(
            "contract_attachment_files", files.batch_id.in_(batches)
        )
        result["contract_attachment_file_lines"] = keys(
            "contract_attachment_file_lines", refs.file_id.in_(result["contract_attachment_files"])
        )

        inbound = tables["inbound_order_document_results"].c
        inbound_batches = _all_rows(
            inbound.batch_id,
            self._every_id(inbound.source_row_ids, result["shipment_worklist_rows"]),
        )
        result["inbound_order_generation_batches"] = inbound_batches
        result["inbound_order_document_results"] = keys(
            "inbound_order_document_results", inbound.batch_id.in_(inbound_batches)
        )

        allocations = tables["shipment_allocations"].c
        # Before choosing a billing customer, a normal row is still attached
        # to its worklist customer. An explicit stock grant never conveys it.
        linked_row = (
            allocations.customer_id.is_(None)
            & (
                self._text(allocations.source_snapshot, "staff_owned_source")
                == ("true" if self.dialect == "postgresql" else 1)
            )
            & self._text(allocations.source_snapshot, "shared_source").is_(None)
            & allocations.worklist_row_id.in_(result["shipment_worklist_rows"])
        )
        shipments = _all_rows(
            allocations.shipment_id, allocations.customer_id.in_(customers) | linked_row
        )
        result["shipments"] = shipments
        result["shipment_allocations"] = keys(
            "shipment_allocations", allocations.shipment_id.in_(shipments)
        )
        result["customer_freight_allocations"] = keys(
            "customer_freight_allocations",
            tables["customer_freight_allocations"].c.shipment_id.in_(shipments)
            & tables["customer_freight_allocations"].c.customer_id.in_(customers),
        )
        items = tables["invoice_draft_lines"].c
        batch = tables["invoice_batches"].c
        permitted_lines = _all_rows(items.invoice_batch_id, items.customer_id.in_(customers))
        # Old customer files, labels or freight may survive a buyer change.
        # Do not let current lines alone open another buyer's records.
        complete = batch.id.in_(permitted_lines)
        for name in (
            "invoice_file_slots",
            "invoice_order_labels",
            "invoice_customer_freight",
            "invoice_sets",
        ):
            related = tables[name].c
            complete &= (
                ~select(1)
                .where(
                    related.invoice_batch_id == batch.id,
                    related.customer_id.is_not(None),
                    related.customer_id.not_in(customers),
                )
                .correlate(batch.id.table)
                .exists()
            )
        invoices = keys("invoice_batches", complete)
        result["invoice_batches"] = invoices
        publication = tables["invoice_generation_publications"].c
        result["invoice_generation_publications"] = (
            select(publication.generation_id)
            .where(publication.invoice_batch_id.in_(invoices))
            .correlate(None)
        )
        for name in (
            "invoice_draft_lines",
            "invoice_file_slots",
            "invoice_order_labels",
            "invoice_customer_freight",
            "invoice_sets",
        ):
            t = tables[name].c
            allowed = t.invoice_batch_id.in_(invoices)
            if name != "invoice_draft_lines":
                allowed &= t.customer_id.is_(None) | t.customer_id.in_(customers)
            result[name] = keys(name, allowed)
        for name in (
            "invoice_lines",
            "packing_list_lines",
            "packing_detail_files",
            "packing_detail_replacement_audits",
        ):
            result[name] = keys(name, tables[name].c.invoice_set_id.in_(result["invoice_sets"]))
        return result


def workflow_for(factory, staff, settings, handle):
    if staff.root_admin or not staff.allows("customer"):
        return None
    return CustomerWorkflow(settings, handle, factory.kw["bind"].dialect.name)


def may_handle(db, owner, *, staff=None, flow=None):
    if owner is None:
        return False
    staff = staff or db.info["staff"]
    account = db.get(Account, owner.owner_id)
    if not account:
        return False
    visible = staff.visible(KINDS[owner.kind], account.muledger_user_id)
    if staff.manages(account.muledger_user_id) and (owner.kind == "document_jobs" or visible):
        return True
    flow = flow or db.info.get("customer_workflow")
    if not flow or not staff.allows(KINDS[owner.kind]):
        return False
    scope = flow.documents.get(owner.kind)
    if scope is None:
        return False
    if visible and KINDS[owner.kind] != "customer":
        return True
    ids = scope.subquery()
    granted = db.connection().scalar(select(select(1).where(ids.c[0] == owner.object_id).exists()))
    return bool(granted)
