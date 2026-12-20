"""Read-only SQL catalog. Full ORM records are loaded only for requested children.

Pure database functions retain historical recursive JSON lookup and Unicode
casefold semantics without a materialized projection or synchronisation queue.
"""
import json
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import (
    JSON,
    Float,
    Integer,
    Numeric,
    String,
    and_,
    case,
    cast,
    event,
    exists,
    func,
    literal,
    or_,
    select,
    true,
    union,
)
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord as Batch,
)
from mu_contract_api.modules.orders.models import (
    ContractAttachmentDraftRecord as Draft,
)
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord as FileLine,
)
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileRecord as File,
)
from mu_contract_api.modules.orders.models import (
    PurchaseOrderLineRecord as Line,
)
from mu_contract_api.modules.orders.models import (
    PurchaseOrderRecord as Order,
)
from mu_contract_api.modules.orders.schemas import (
    PurchaseOrderLinePoolChildrenResult,
    PurchaseOrderLinePoolCursorPage,
    PurchaseOrderLinePoolOrderSummary,
    PurchaseOrderLinePoolSummary,
)
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.products.models import ProductAttachmentDefault as Default
from mu_contract_api.modules.real_flow.models import BusinessPiRecord

SQL_FILE = Path(__file__).with_suffix('.sql')


@contextmanager
def _read_snapshot(session_factory):
    with session_factory() as session:
        if session.get_bind().dialect.name == "postgresql":
            # Children summary, selected IDs, and batched display inputs belong
            # to one request snapshot even while another operator edits/deletes.
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            session.connection().exec_driver_sql("SET TRANSACTION READ ONLY")
        yield session


class _Items(FunctionElement):
    inherit_cache = True


@compiles(_Items, 'postgresql')
def _pg_items(element, compiler, **kwargs):
    return 'json_array_elements_text(' + compiler.process(next(iter(element.clauses)), **kwargs) + ')'


@compiles(_Items, 'sqlite')
def _sqlite_items(element, compiler, **kwargs):
    return 'json_each(' + compiler.process(next(iter(element.clauses)), **kwargs) + ')'


class _ObjectAgg(FunctionElement):
    type = JSON()
    inherit_cache = True


@compiles(_ObjectAgg, "postgresql")
def _pg_objectagg(element, compiler, **kwargs):
    return "json_object_agg(" + ",".join(compiler.process(c, **kwargs) for c in element.clauses) + ")"


@compiles(_ObjectAgg, "sqlite")
def _sqlite_objectagg(element, compiler, **kwargs):
    return "json_group_object(" + ",".join(compiler.process(c, **kwargs) for c in element.clauses) + ")"


class _BoundFactorySnapshot(FunctionElement):
    """SELECT-only adapter for the historical display helpers' local factory.

    Both their local and default inputs must use the binding, so an old edit
    marker cannot override it. No persisted snapshot or SQL function changes.
    """
    type = JSON()
    inherit_cache = True


@compiles(_BoundFactorySnapshot, "postgresql")
def _pg_bound_factory_snapshot(element, compiler, **kwargs):
    snapshot, name = (compiler.process(c, **kwargs) for c in element.clauses)
    # Keep JSON member order, including nested objects: historical recursive
    # lookup depends on it. A jsonb_set/merge would reorder unrelated fields.
    return f"""(SELECT json_object_agg(bound_field.key, bound_field.value ORDER BY bound_field.position)
        FROM (
            SELECT field.key, field.value, field.position
            FROM json_each({snapshot}) WITH ORDINALITY AS field(key, value, position)
            WHERE field.key <> 'factory'
            UNION ALL SELECT 'factory', to_json(CAST({name} AS text)), 0
        ) AS bound_field)"""


@compiles(_BoundFactorySnapshot, "sqlite")
def _sqlite_bound_factory_snapshot(element, compiler, **kwargs):
    snapshot, name = (compiler.process(c, **kwargs) for c in element.clauses)
    return f"json_set({snapshot}, '$.factory', {name})"


def _keys(keys):
    return literal(list(keys), type_=JSON)


def _first(doc, *keys):
    return func.mucont_first(doc, _keys(keys), type_=String)


def _coalesce(*values):
    return func.coalesce(*(func.nullif(value, '') for value in values), '')


def _order_no():
    raw = _coalesce(_first(Order.snapshot, 'order_no', 'orderNo'),
                    _first(Order.snapshot['ledger_defaults'], 'order_no', 'orderNo'), Order.purchase_order_no)
    return case((func.lower(raw).like('po-draft-%'), ''), else_=raw)


def _facts(session, status, order_no=None, *, search=False, master_search_marks=None):
    from mu_contract_api.modules.orders import service as rules
    # Modern relation plus historical embedded line references; UNION removes duplicates.
    items = _Items(func.mucont_attachment_lines_json(File.snapshot, type_=JSON)).table_valued('value')
    links = union(select(FileLine.file_id.label('file_id'), FileLine.purchase_order_line_id.label('line_id')),
                  select(File.id, items.c.value).select_from(File).join(items, true())).cte('attachment_links')
    invalid = ('invalid', '附页失效', 'invalidated', 'obsolete')
    raw_status = func.lower(func.mucont_trim(_coalesce(File.snapshot['attachment_status'].as_string(), File.snapshot['status'].as_string())))
    active = select(links.c.line_id, File.id.label('file_id'), File.file_name, File.batch_id,
                    Batch.batch_name, func.row_number().over(partition_by=links.c.line_id,
                    order_by=(File.created_at.desc(), File.file_name)).label('position'))\
        .select_from(links).join(File, File.id == links.c.file_id).outerjoin(Batch, Batch.id == File.batch_id)\
        .where(~raw_status.in_(invalid), ~func.lower(func.mucont_trim(func.coalesce(Batch.status, ''))).in_(invalid)).cte('active_files')
    draft_items = _Items(Draft.line_ids).table_valued('value')
    queued = exists(select(1).select_from(Draft).join(draft_items, true())
                    .where(Draft.status == 'editing', draft_items.c.value == Line.id))
    row_status = case((active.c.file_id.is_not(None), rules.LINE_STATUS_GENERATED),
                      (queued, rules.LINE_STATUS_QUEUED), else_=rules.LINE_STATUS_PENDING)
    customer_key = _coalesce(func.mucont_text(Line.snapshot, _keys(('customer_merge_key','customer_id','customer_name','order_no'))),
                            _first(Order.snapshot,'customer_merge_key','customer_id','customer_name','order_no'),
                            _first(Order.snapshot['ledger_defaults'],'customer_merge_key','customer_id','customer_name','order_no'),Order.customer_id)
    from ..products.standards import actor
    customer_req = select(Default.product_requirements).where(Default.owner_account_id == actor(session)).where(Default.product_id == Line.product_id,
        Default.customer_key == customer_key).limit(1).correlate(Line, Order).scalar_subquery()
    general_req = select(Default.product_requirements).where(Default.owner_account_id == actor(session), Default.product_id == Line.product_id,
        or_(Default.customer_key.is_(None), Default.customer_key == '')).limit(1).correlate(Line).scalar_subquery()
    # Match _purchase_order_line_factory: a binding wins over both the product
    # default and historical local edits. Adapt only the projection input;
    # the original snapshot and all other inheritance markers stay untouched.
    bound_name = Line.snapshot['__factory_binding_name__'].as_string()
    has_binding = and_(Line.factory_profile_id.is_not(None), Line.factory_profile_id != '',
                       bound_name.is_not(None), bound_name != '')
    factory = case((has_binding, bound_name), else_=ProductOverride.default_factory)
    # The old helpers already handle unedited/default and matching-local cases.
    # Rebuild JSON only for a conflicting manual field, not ordinary bound rows.
    conflicting_edit = and_(has_binding, func.mucont_edited(Line.snapshot, 'factory'),
                            Line.snapshot['factory'].as_string().is_distinct_from(bound_name))
    snapshot = case((conflicting_edit, _BoundFactorySnapshot(Line.snapshot, bound_name)), else_=Line.snapshot)
    if search:
        display = func.mucont_purchase_display(snapshot, Line.id, Line.product_name, Line.item_no,
            Line.quantity, Line.unit_price, Order.snapshot, Order.purchase_order_no, Order.confirmed_at,
            ProductOverride.chinese_name, Product.chinese_name, ProductOverride.display_name,
            factory, ProductOverride.chinese_specification, ProductOverride.display_specification,
            Product.raw_snapshot, customer_req, general_req, type_=JSON)
    else:
        display = func.mucont_purchase_summary(snapshot, Line.id, Line.quantity, Line.unit_price,
            Order.snapshot, Order.purchase_order_no, Order.confirmed_at, factory, type_=JSON)
    has_pi = or_(Order.source_pi_id.is_(None), Order.source_pi_id == '',
                 exists(select(1).where(BusinessPiRecord.id == Order.source_pi_id)))
    search_mark = (case(master_search_marks, value=Order.id, else_='')
                   if master_search_marks else display['mark'].as_string())
    statement = select(search_mark.label('search_mark'), Line.id.label('line_id'), Line.purchase_order_id, Order.purchase_order_no,
        row_status.label('status'), has_pi.label('source_pi_exists'), display.label('display'),
        active.c.file_id, active.c.file_name, active.c.batch_id, active.c.batch_name).select_from(Line)\
        .outerjoin(Order, Order.id == Line.purchase_order_id).outerjoin(Product, Product.id == Line.product_id)\
        .outerjoin(ProductOverride, ProductOverride.product_id == Line.product_id)\
        .outerjoin(active, and_(active.c.line_id == Line.id, active.c.position == 1))
    if order_no is not None:
        statement = statement.where(_order_no() == order_no)
    normalized = (status or 'default').strip().lower()
    if normalized not in {'all','全部'}:
        wanted = next((candidate for candidate in (rules.LINE_STATUS_PENDING, rules.LINE_STATUS_QUEUED,
            rules.LINE_STATUS_GENERATED) if rules._line_pool_status_matches(candidate, normalized)), normalized)
        statement = statement.where(row_status == wanted)
    return statement.cte('purchase_facts').prefix_with('MATERIALIZED', dialect='postgresql')


def _groups(facts):
    from mu_contract_api.modules.orders import service as rules
    d = facts.c.display
    order_no = d['order_no'].as_string()
    created = d['line_created_at'].as_string()
    epoch = func.mucont_epoch(created, type_=Float)
    sequence = cast(d['source_pi_sequence'].as_string(), Integer)
    # The first nonempty mark/image follows PI order, exactly as the legacy row list.
    seq_order = (case((sequence > 0, sequence), else_=1000000), epoch, facts.c.line_id)
    ranked = select(facts, order_no.label('order_no'), epoch.label('epoch'),
        func.first_value(created).over(partition_by=order_no, order_by=(epoch, facts.c.line_id)).label('earliest'),
        func.first_value(d['mark_image_path'].as_string()).over(partition_by=order_no,
            order_by=(case((d['mark_image_path'].as_string() != '', 0), else_=1), *seq_order)).label('first_image'),
        func.first_value(d['mark'].as_string()).over(partition_by=order_no,
            order_by=(case((d['mark'].as_string() != '', 0), else_=1), *seq_order)).label('first_mark')).cte('ranked_facts')
    status_rank = case((ranked.c.status == rules.LINE_STATUS_PENDING,0),
                       (ranked.c.status == rules.LINE_STATUS_QUEUED,1),else_=2)
    low, high = func.min(status_rank), func.max(status_rank)
    status = case((high <= 0,rules.LINE_STATUS_PENDING),
        (high == 1,case((low >= 1,rules.LINE_STATUS_QUEUED),else_=rules.LINE_STATUS_PARTIAL_QUEUED)),
        else_=case((low >= 2,rules.LINE_STATUS_GENERATED),else_=rules.LINE_STATUS_PARTIAL_GENERATED))
    marks = func.count(func.distinct(func.nullif(ranked.c.display['mark'].as_string(),'')))
    result = select(ranked.c.order_no, func.min(ranked.c.epoch).label('sort_epoch'),
        func.max(ranked.c.earliest).label('earliest_line_created_at'), func.count().label('line_count'),
        func.sum(cast(ranked.c.display['purchase_total'].as_string(),Numeric(24,2))).label('purchase_total'),
        case((marks>1,'多个'),else_=func.max(ranked.c.first_mark)).label('mark'),
        (marks>1).label('mark_inconsistent'), func.max(ranked.c.first_image).label('mark_image_path'),
        func.sum(case((ranked.c.display['ready'].as_boolean().is_(False), 1), else_=0)).label('missing_line_count'),
        status.label('status'), high.label('status_rank'), func.sum(case((and_(
            ranked.c.status == rules.LINE_STATUS_PENDING, ranked.c.source_pi_exists,
            ranked.c.display['ready'].as_boolean()),1),else_=0)).label('selectable_count'))\
        .group_by(ranked.c.order_no).cte('purchase_groups')
    return result


def _filtered_groups(facts, groups, query, statuses, missing_only):
    statement = select(groups)
    if missing_only:
        statement = statement.where(groups.c.missing_line_count > 0)
    for token in str(query or '').strip().casefold().split():
        d = facts.c.display
        search = _coalesce(facts.c.purchase_order_no)
        for key in ('order_no','english_product_name','chinese_product_name','product_name','factory',
                    'specification','color_detail','product_requirement','line_created_at','missing'):
            search = search + literal('\n') + func.coalesce(d[key].as_string(),'')
        search = func.mucont_casefold(search + literal('\n') + func.coalesce(facts.c.search_mark,'') + literal('\n') + facts.c.status)
        matches = exists(select(1).select_from(facts).where(d['order_no'].as_string() == groups.c.order_no,
                         func.strpos(search, token)>0))
        statement = statement.where(or_(func.strpos(func.mucont_casefold(groups.c.status),token)>0, matches))
    filters = {s.strip() for s in statuses or [] if s.strip()}
    if filters:
        statement = statement.where(or_(groups.c.status.in_(filters), exists(select(1).select_from(facts).where(
            facts.c.display['order_no'].as_string()==groups.c.order_no, facts.c.status.in_(filters)))))
    return statement.cte('matched_groups')


def _summary_row(row):
    values = dict(row)
    values.pop('sort_epoch',None)
    values.pop('position',None)
    values['purchase_total'] = format(Decimal(str(values['purchase_total'])),'.2f')
    # Partial status rank is determined by the public status, not its max child.
    from mu_contract_api.modules.orders import service
    values['status_rank'] = service._line_pool_status_rank(values['status'])
    return PurchaseOrderLinePoolOrderSummary(**values)


def list_page(*, session_factory, status='default', limit=50, cursor=None, query=None, statuses=None, master_search_marks=None, missing_only=False):
    with session_factory() as session:
        facts = _facts(session,status,search=bool(str(query or '').strip()),master_search_marks=master_search_marks)
        groups = _filtered_groups(facts,_groups(facts),query,statuses,missing_only)
        ranked = select(groups,func.row_number().over(order_by=(groups.c.sort_epoch.desc(),groups.c.order_no)).label('position')).cte('paged_groups')
        marker = decode_cursor(cursor).get('order_no','')
        start = select(ranked.c.position).where(ranked.c.order_no==marker).scalar_subquery() if marker else literal(0)
        page = select(ranked).where(ranked.c.position>func.coalesce(start,0))\
            .order_by(ranked.c.position).limit(max(1,min(limit,500))+1).cte('limited_groups')
        counts = select(facts.c.status,func.count().label('count')).where(
            facts.c.display['order_no'].as_string().in_(select(groups.c.order_no))).group_by(facts.c.status).cte('status_counts')
        stats = select(select(func.count()).select_from(groups).scalar_subquery().label('order_count'),
            select(func.sum(groups.c.missing_line_count)).scalar_subquery().label('all_missing_lines'),
            select(func.sum(counts.c.count)).scalar_subquery().label('total'),
            select(_ObjectAgg(counts.c.status,counts.c.count)).scalar_subquery().label('status_counts')).cte('catalog_stats')
        response = session.execute(select(stats,page).select_from(stats).outerjoin(page,true())
            .order_by(page.c.position)).mappings().all()
        rows = [{key:value for key,value in row.items() if key not in {'order_count','total','status_counts','all_missing_lines'}}
                for row in response if row['order_no'] is not None]
        items,next_cursor,has_more = cursor_page([_summary_row(row) for row in rows],page_size=limit,
            cursor_factory=lambda item:{'order_no':item.order_no})
        head = response[0]
        summary = PurchaseOrderLinePoolSummary(
            total=head['total'] or 0, missing_line_count=head['all_missing_lines'] or 0,
            order_count=head['order_count'] or 0, status_counts=head['status_counts'] or {},
        )
        return PurchaseOrderLinePoolCursorPage(items=items,nextCursor=next_cursor,hasMore=has_more,summary=summary)


def list_children(*, session_factory, order_no, status='all', limit=100,cursor=None):
    from mu_contract_api.modules.orders import service
    with _read_snapshot(session_factory) as session:
        facts = _facts(session,status,order_no.strip())
        groups = _groups(facts)
        summary = session.execute(select(groups)).mappings().first()
        d=facts.c.display; sequence=cast(d['source_pi_sequence'].as_string(),Integer)
        ranked=select(facts,func.row_number().over(order_by=(case((sequence>0,sequence),else_=1000000),
            func.mucont_epoch(d['line_created_at'].as_string()),facts.c.line_id)).label('position')).cte('paged_lines')
        marker=decode_cursor(cursor).get('line_id','')
        start=select(ranked.c.position).where(ranked.c.line_id==marker).scalar_subquery() if marker else literal(0)
        selected=session.execute(select(ranked).where(ranked.c.position>func.coalesce(start,0)).order_by(ranked.c.position)
                                 .limit(max(1,min(limit,500))+1)).mappings().all()
        chosen,next_cursor,has_more=cursor_page(selected,page_size=limit,cursor_factory=lambda row:{'line_id':row['line_id']})
        ids=[row['line_id'] for row in chosen]
        lines={line.id:line for line in session.scalars(select(Line).where(Line.id.in_(ids))).all()} if ids else {}
        orders={o.id:o for o in session.scalars(select(Order).where(Order.id.in_({line.purchase_order_id for line in lines.values()}))).all()} if lines else {}
        products=service._products_by_product_id(session,product_ids=list({line.product_id for line in lines.values() if line.product_id}))
        overrides=service._product_overrides_by_product_id(session,product_ids=list(products))
        defaults=service._attachment_defaults_by_line_id(session,lines=list(lines.values()),orders_by_id=orders)
        rows=[service._purchase_order_line_pool_row(session,lines[row['line_id']],order=orders.get(row['purchase_order_id']),
            product=products.get(lines[row['line_id']].product_id),product_override=overrides.get(lines[row['line_id']].product_id),
            attachment_default=defaults.get(row['line_id']), attachment_state={'status':row['status'],
                'file_id':row['file_id'],'file_name':row['file_name'],'batch_id':row['batch_id'],'batch_name':row['batch_name']}, source_pi_exists=row['source_pi_exists']) for row in chosen]
        return PurchaseOrderLinePoolChildrenResult(order_no=order_no.strip(),rows=rows,nextCursor=next_cursor,hasMore=has_more,
            summary=_summary_row(summary) if summary else None)


def _sqlite_display(*args):
    from mu_contract_api.modules.orders import service as s
    (snap,line_id,name,item,qty,price,osnap,order_no,confirmed,override_cn,product_cn,display,factory,
     cn_spec,spec,raw,customer_req,general_req)=args
    parse=lambda value:json.loads(value) if isinstance(value,str) else value
    line=SimpleNamespace(snapshot=parse(snap) or {},id=line_id,product_name=name,item_no=item, factory_profile_id=None,
                         quantity=Decimal(str(qty)),unit_price=Decimal(str(price)))
    order=SimpleNamespace(snapshot=parse(osnap) or {},purchase_order_no=order_no)
    override=SimpleNamespace(chinese_name=override_cn,display_name=display,default_factory=factory,
                             chinese_specification=cn_spec,display_specification=spec)
    product=SimpleNamespace(chinese_name=product_cn,raw_snapshot=parse(raw) or {})
    requirements=next(([r for r in parse(value) or [] if str(r.get('text','')).strip()] for value in (customer_req,general_req)
                       if any(str(r.get('text','')).strip() for r in parse(value) or [])),[])
    default=SimpleNamespace(product_requirements=requirements)
    chinese=s._line_chinese_product_name(line,override,product); fac=s._purchase_order_line_factory(line,product_override=override)
    p=s._snapshot_decimal(line.snapshot,'purchaseUnitPrice','purchase_unit_price','default_purchase_unit_price','purchasePrice','purchase_price') or line.unit_price
    deleted=s._purchase_line_source_product_deleted(line)
    return json.dumps({'order_no':s._purchase_order_business_order_no(order),'line_created_at':s._purchase_order_line_created_at(line,fallback_confirmed_at=confirmed),
        'source_pi_sequence':s._purchase_line_source_pi_sequence(line),'english_product_name':s._line_product_name(line),
        'chinese_product_name':chinese,'product_name':chinese or name or item,'factory':fac,
        'specification':s._line_chinese_specification(line,override,product),'color_detail':s._line_snapshot_text(line,'color_detail','colorDetail','colors'),
        'product_requirement':s._line_product_requirement_text(line,default),'mark':s._line_or_order_mark_text(line,order),
        'mark_image_path':s._line_or_order_mark_image_path(line,order),'purchase_total':str(s._money(line.quantity*p)),
        'ready':bool(fac and p>0 and not deleted),'missing':' '.join(x for x in ('工厂' if not fac else '', '采购单价' if p<=0 else '',
            '来源产品已删除' if deleted else '') if x)},ensure_ascii=False)


@event.listens_for(Engine,'connect')
def _register_sqlite_functions(connection,_record):
    if not isinstance(connection,sqlite3.Connection): return
    from mu_contract_api.modules.orders import service
    parse=lambda value:(json.loads(value) or {}) if value is not None else {}
    connection.create_function('mucont_trim',1,lambda value:str(value).strip() if value is not None else None,deterministic=True)
    connection.create_function('mucont_first',2,lambda doc,keys:service._snapshot_first_text(parse(doc),*parse(keys)),deterministic=True)
    connection.create_function('mucont_text',2,lambda doc,keys:service._line_snapshot_text(SimpleNamespace(snapshot=parse(doc)),*parse(keys)),deterministic=True)
    connection.create_function('mucont_edited',2,lambda doc,field:service._field_is_edited(parse(doc),field),deterministic=True)
    connection.create_function('mucont_casefold',1,lambda value:str(value or '').casefold(),deterministic=True)
    connection.create_function('mucont_epoch',1,service._timestamp_sort_value,deterministic=True)
    connection.create_function('mucont_attachment_lines_json',1,lambda doc:json.dumps(service._contract_attachment_snapshot_line_ids(parse(doc))),deterministic=True)
    connection.create_function('mucont_purchase_display',18,_sqlite_display,deterministic=True)
    connection.create_function('mucont_purchase_summary',8,lambda snap,lid,qty,price,osnap,num,created,factory:
        _sqlite_display(snap,lid,'','',qty,price,osnap,num,created,None,None,None,factory,None,None,None,None,None),deterministic=True)
    connection.create_function('strpos',2,lambda text,part:str(text).find(str(part))+1,deterministic=True)
