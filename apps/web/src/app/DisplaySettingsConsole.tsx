"use client";

import { ArrowDown, ArrowUp, PanelLeft, PanelRight, PinOff, RotateCcw } from "lucide-react";
import { useMemo, useState, useRef, useLayoutEffect, type CSSProperties } from "react";

import { usePersistentBusinessTableColumns } from "@/components/PersistentBusinessTable";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";
import { useChangeBusinessTableLayout } from "@/components/useChangeBusinessTableLayout";
import type { BusinessTableLayoutChange } from "@/lib/businessTableLayout";
import {
  resolveColumnPins,
  type BusinessColumnPin,
} from "@/lib/businessTableColumns";
import {
  type ColumnFormat,
  type CellAlign,
  type CellVAlign,
  type DisplayPreferences,
  type GridLineWidth,
  type TableDensity,
  type TableScrollbar,
  DEFAULT_GRID_LINE_COLOR,
  GRID_LINE_COLOR_PRESETS,
  clampDecimals,
  columnDecimalLimit,
  clampFontScale,
  defaultDisplayPreferences,
  formatColumnNumber,
  isColumnHidden,
  normalizeGridLineColor,
  publishDisplayPreferences,
  resolveColumnFormat,
  resolveColumnOrder,
  resolveTableGridLineWidth,
} from "@/lib/displayPreferences";
import {
  TABLE_FIELD_REGISTRY,
  TABLE_LAYOUT_REGISTRY,
  type LayoutColumn,
  type TableFieldKind,
  getLayoutTableDefinition,
} from "@/lib/tableFieldRegistry";

type SegmentOption<T> = { value: T; label: string };

const DENSITY_OPTIONS: SegmentOption<TableDensity>[] = [
  { value: "ultraCompact", label: "超紧凑" },
  { value: "compact", label: "紧凑" },
  { value: "standard", label: "标准" },
  { value: "relaxed", label: "宽松" },
];

const GRID_LINE_WIDTH_OPTIONS: SegmentOption<GridLineWidth>[] = [
  { value: 1, label: "细 1px" },
  { value: 2, label: "标准 2px" },
  { value: 3, label: "粗 3px" },
];

const ALIGN_OPTIONS: { value: CellAlign; label: string; title: string }[] = [
  { value: "left", label: "左", title: "左对齐" },
  { value: "center", label: "中", title: "居中" },
  { value: "right", label: "右", title: "右对齐" },
];

const VALIGN_OPTIONS: { value: CellVAlign; label: string; title: string }[] = [
  { value: "top", label: "顶", title: "顶端对齐" },
  { value: "middle", label: "中", title: "垂直居中" },
  { value: "bottom", label: "底", title: "底端对齐" },
];

const SAMPLE_BY_KIND: Record<TableFieldKind, number> = {
  currency: 1234.5,
  quantity: 1200,
  percent: 18.4234,
  measure: 0.062734,
};

const PREFERENCE_TABLE_OPTIONS = [
  ...TABLE_LAYOUT_REGISTRY.map((table) => ({ key: table.tableKey, label: table.label })),
  ...TABLE_FIELD_REGISTRY
    .filter((table) => !TABLE_LAYOUT_REGISTRY.some((layout) => layout.tableKey === (table.preferenceTableKey ?? table.key)))
    .map((table) => ({ key: table.preferenceTableKey ?? table.key, label: table.label })),
];

function Segmented<T extends string | number>({
  legend,
  value,
  options,
  onChange,
}: {
  legend: string;
  value: T;
  options: SegmentOption<T>[];
  onChange: (next: T) => void;
}) {
  return (
    <div className="displayPrefField">
      <span className="displayPrefLabel">{legend}</span>
      <div className="segmentedControl" role="group" aria-label={legend}>
        {options.map((option) => (
          <button
            key={String(option.value)}
            aria-pressed={value === option.value}
            className={value === option.value ? "segmentedOption segmentedOptionActive" : "segmentedOption"}
            type="button"
            onClick={() => onChange(option.value)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function DisplaySettingsConsole() {
  const preferences = useDisplayPreferences();
  const changeTableLayout = useChangeBusinessTableLayout(preferences);
  const [selectedPreferenceTableKey, setSelectedPreferenceTableKey] = useState<string>(
    "pi-lines",
  );

  function changeLayout(tableKey: string, change: BusinessTableLayoutChange) {
    const geometry = preview.columnSettings?.getGeometry();
    if (!geometry || geometry.tableKey !== tableKey) return;
    changeTableLayout({
      ...geometry,
      viewportWidth: document.querySelector<HTMLElement>(".businessWorkspaceMain")?.clientWidth || window.innerWidth,
    }, change);
  }

  function moveColumn(tableKey: string, columnKey: string, direction: "up" | "down") {
    updatePreferences((current) => {
      const definition = getLayoutTableDefinition(tableKey);
      if (!definition) {
        return current;
      }
      const orderedKeys = resolveColumnOrder(current, tableKey, definition.columns).map((column) => column.key);
      const fromIndex = orderedKeys.indexOf(columnKey);
      const toIndex = direction === "up" ? fromIndex - 1 : fromIndex + 1;
      if (fromIndex < 0 || toIndex < 0 || toIndex >= orderedKeys.length) {
        return current;
      }
      [orderedKeys[fromIndex], orderedKeys[toIndex]] = [orderedKeys[toIndex], orderedKeys[fromIndex]];
      const existing = current.columnLayout[tableKey] ?? { hidden: [], order: [], pins: {} };
      const next: DisplayPreferences = {
        ...current,
        columnLayout: { ...current.columnLayout, [tableKey]: { ...existing, order: orderedKeys } },
      };
      return next;
    });
  }

  function setColumnPin(tableKey: string, key: string, pin: BusinessColumnPin) {
    changeLayout(tableKey, { kind: "pin", key, pin });
  }

  function updatePreferences(build: (current: DisplayPreferences) => DisplayPreferences) {
    const next = build(preferences);
    if (next !== preferences) publishDisplayPreferences(next);
  }

  function update(patch: Partial<DisplayPreferences>) {
    updatePreferences((current) => {
      const next = { ...current, ...patch };
      return next;
    });
  }

  function updateDensity(density: TableDensity) {
    update({ density, densityExplicitlySet: true });
  }

  function updateGridLineColor(gridLineColor: string) {
    update({ gridLineColor: normalizeGridLineColor(gridLineColor) });
  }

  function updateTableGridLineWidth(tableKey: string, width: GridLineWidth) {
    updatePreferences((current) => {
      const next: DisplayPreferences = {
        ...current,
        tableGridLineWidths: { ...current.tableGridLineWidths, [tableKey]: width },
      };
      return next;
    });
  }

  function resetTableGridLineWidth(tableKey: string) {
    updatePreferences((current) => {
      const tableGridLineWidths = { ...current.tableGridLineWidths };
      delete tableGridLineWidths[tableKey];
      const next: DisplayPreferences = { ...current, tableGridLineWidths };
      return next;
    });
  }

  function setFieldFormat(tableKey: string, keys: string[], patch: Partial<ColumnFormat>) {
    const formats = { ...preferences.columnFormats[tableKey] };
    for (const key of keys) formats[key] = { ...resolveColumnFormat(preferences, tableKey, key), ...patch };
    update({ columnFormats: { ...preferences.columnFormats, [tableKey]: formats } });
  }

  function resetField(tableKey: string, fieldKey: string) {
    updatePreferences((current) => {
      const tableEntry = { ...current.columnFormats[tableKey] };
      delete tableEntry[fieldKey];
      const columnFormats = { ...current.columnFormats };
      if (Object.keys(tableEntry).length > 0) {
        columnFormats[tableKey] = tableEntry;
      } else {
        delete columnFormats[tableKey];
      }
      const next = { ...current, columnFormats };
      return next;
    });
  }

  const selectedTable = useMemo(
    () => TABLE_FIELD_REGISTRY.find((table) => (table.preferenceTableKey ?? table.key) === selectedPreferenceTableKey),
    [selectedPreferenceTableKey],
  );
  const selectedLayoutTable = useMemo(
    () => getLayoutTableDefinition(selectedPreferenceTableKey),
    [selectedPreferenceTableKey],
  );
  const orderedLayoutColumns = useMemo(
    () => (selectedLayoutTable ? resolveColumnOrder(preferences, selectedLayoutTable.tableKey, selectedLayoutTable.columns) : []),
    [preferences, selectedLayoutTable],
  );
  const key = selectedPreferenceTableKey;
  const fields = selectedTable?.fields ?? [];
  const columns: LayoutColumn[] = [...orderedLayoutColumns, ...fields.filter(field => !orderedLayoutColumns.some(c => c.key === field.key))];
  const previewColumns: LayoutColumn[] = selectedLayoutTable?.columns ?? fields;
  const preview = usePersistentBusinessTableColumns(key, previewColumns.map(column => ({ ...column, width: column.width ?? 120 })));
  const [matrix, setMatrix] = useState(false);
  const [filter, setFilter] = useState("");
  const [selection, setSelection] = useState<string[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const pins = resolveColumnPins(orderedLayoutColumns, preferences.columnLayout[key]?.pins);
  const shown = columns.filter(c => c.label.toLowerCase().includes(filter.trim().toLowerCase()));
  const current = columns.find(c => c.key === active);
  const width = resolveTableGridLineWidth(preferences, selectedPreferenceTableKey);

  function switchTable(value: string) {
    setActive(null);
    setFilter("");
    setSelection([]);
    setSelectedPreferenceTableKey(value);
  }

  useLayoutEffect(() => {
    const box = panel.current;
    const trigger = anchor.current;
    if (!active || !box || !trigger) return;
    function place() {
      if (!trigger?.isConnected || !box) return;
      const rect = trigger.getBoundingClientRect();
      const left = rect.left > box.offsetWidth + 20 ? rect.left - box.offsetWidth - 8 : rect.right + 8;
      box.style.left = Math.max(8, Math.min(left, innerWidth - box.offsetWidth - 8)) + "px";
      box.style.top = Math.max(8, Math.min(innerWidth < 650 ? rect.bottom + 6 : rect.top, innerHeight - box.offsetHeight - 8)) + "px";
    }
    function outside(event: Event) {
      if (!box?.contains(event.target as Node) && !trigger?.contains(event.target as Node)) setActive(null);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") { setActive(null); trigger?.focus({ preventScroll: true }); }
    }
    place();
    box.focus({ preventScroll: true });
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [active]);

  function cellStyle(column: string): CSSProperties {
    const pin = preview.pins[column];
    return {
      borderColor: preferences.gridLineColor, borderWidth: width,
      ...(pin ? { position: "sticky", [pin]: preview.pinnedOffsets[pin][column], zIndex: 1 } : {}),
    };
  }

  function sample(column: LayoutColumn, row: number) {
    const field = fields.find(f => f.key === column.key);
    if (field && selectedTable) {
      const { align, vAlign, bold, italic } = resolveColumnFormat(preferences, selectedTable.key, field.key);
      return <span style={{ textAlign: align, alignSelf: vAlign === "middle" ? "center" : vAlign === "top" ? "start" : "end",
        fontWeight: bold ? 700 : 400, fontStyle: italic ? "italic" : "normal" }}>
        {formatColumnNumber(SAMPLE_BY_KIND[field.kind] * (1 + row / 10), preferences, selectedTable.key, field.key)}
        {field.kind === "percent" && "%"}
      </span>;
    }
    const examples: Record<string, string> = {
      seq: String(row + 1), syncToProduct: "□", orderNo: "DEMO-0" + (row + 1), itemNo: "KY-01" + row,
      englishName: ["Cotton twill", "Linen blend", "Satin", "Poplin", "Canvas", "Voile"][row],
      specification: (150 + row * 2) + " cm", englishPacking: "In rolls", unit: "YDS", images: "▧",
      colorDetail: ["米白", "深蓝", "浅灰", "白色", "咖色", "粉色"][row], status: "已确认",
    };
    return <span>{examples[column.key] ?? "—"}</span>;
  }

  function layoutControls(column: LayoutColumn) {
    const index = orderedLayoutColumns.findIndex(c => c.key === column.key);
    if (index < 0) return null;
    const hidden = !column.locked && isColumnHidden(preferences, key, column.key);
    const pin = pins[column.key] ?? null;
    const suspended = !matrix && !hidden && pin && !preview.pins[column.key];
    return <>
      <label><input type="checkbox" checked={!hidden} disabled={column.locked} aria-label={`显示${column.label}`}
        onChange={() => { changeLayout(key, { kind: "visibility", key: column.key }); setActive(null); }} />
        {column.locked ? "必显" : "显示"}</label>
      <div className="cellFormatGroup" aria-label="固定位置" role="group">
        {([["left", "固定到左侧", PanelLeft], [null, "取消固定", PinOff], ["right", "固定到右侧", PanelRight]] as const).map(([value, title, Icon]) =>
          <button type="button" key={title} className="cellFormatBtn" title={title} aria-label={column.label + title}
            disabled={hidden && value !== null} aria-pressed={value === pin} onClick={() => setColumnPin(key, column.key, value)}><Icon size={15} /></button>)}
      </div>
      {suspended && <small>预览区较窄，暂不固定</small>}
      <div className="cellFormatGroup">
        <button type="button" className="cellFormatBtn" aria-label={`上移${column.label}`} disabled={!index} onClick={() => moveColumn(key, column.key, "up")}><ArrowUp size={14} /></button>
        <button type="button" className="cellFormatBtn" aria-label={`下移${column.label}`} disabled={index === orderedLayoutColumns.length - 1} onClick={() => moveColumn(key, column.key, "down")}><ArrowDown size={14} /></button>
      </div>
    </>;
  }

  function numberControls(keys: string[], label: string) {
    if (!selectedTable || !keys.length) return null;
    const table = selectedTable.key;
    const values = keys.map(k => resolveColumnFormat(preferences, table, k));
    const limit = Math.min(...keys.map(k => columnDecimalLimit(table, k)));
    const shared = (name: keyof ColumnFormat) => values.every(v => v[name] === values[0][name]) ? values[0][name] : undefined;
    const apply = (patch: Partial<ColumnFormat>) => setFieldFormat(table, keys, patch);
    return <>
      <input className="cellFormatStepper" aria-label={label + " 小数位"} type="number" min={0} max={limit}
        placeholder="—" value={String(shared("decimals") ?? "")} onChange={event => apply({ decimals: clampDecimals(Number(event.target.value), limit), trimDefaultZeros: false })} />
      <select aria-label={label + " 水平对齐"} value={String(shared("align") ?? "")} onChange={e => apply({ align: e.target.value as CellAlign })}>
        <option value="" disabled>混合</option>{ALIGN_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.title}</option>)}
      </select>
      <select aria-label={label + " 垂直对齐"} value={String(shared("vAlign") ?? "")} onChange={e => apply({ vAlign: e.target.value as CellVAlign })}>
        <option value="" disabled>混合</option>{VALIGN_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.title}</option>)}
      </select>
      <div className="cellFormatGroup">
        {([["thousands", "千分位分隔", ","], ["bold", "加粗", <b key="b">B</b>], ["italic", "斜体", <i key="i">I</i>]] as const).map(([name, title, text]) =>
          <button key={name} className="cellFormatBtn" title={title} aria-label={label + " " + title} type="button"
            aria-pressed={shared(name) === undefined ? "mixed" : shared(name) === true} onClick={() => apply({ [name]: shared(name) !== true })}>{text}</button>)}
      </div>
    </>;
  }

  return (
    <div className="businessPanel displaySettingsPanel" aria-label="显示偏好">
      <div className="displayPrefGlobalControls">
        <Segmented legend="表格密度" value={preferences.density} options={DENSITY_OPTIONS} onChange={updateDensity} />
        <div className="displayPrefField">
          <span className="displayPrefLabel">
            字号 <em className="displayPrefValue">{Math.round(preferences.fontScale * 100)}%</em>
          </span>
          <input
            aria-label="表格字号"
            className="displayPrefSlider"
            max={1.25}
            min={0.85}
            step={0.05}
            type="range"
            value={preferences.fontScale}
            onChange={(event) => update({ fontScale: clampFontScale(Number(event.target.value)) })}
          />
        </div>
        <div className="displayPrefField">
          <span className="displayPrefLabel">表格线颜色</span>
          <div className="displayPrefGridColorControls" role="group" aria-label="表格线颜色">
            {GRID_LINE_COLOR_PRESETS.map((preset) => (
              <button
                key={preset.strength}
                aria-label={preset.ariaLabel}
                aria-pressed={preferences.gridLineColor === preset.value}
                className="displayPrefGridColorSwatch"
                style={{ backgroundColor: preset.value }}
                title={preset.ariaLabel}
                type="button"
                onClick={() => update({ gridLines: preset.strength, gridLineColor: preset.value })}
              />
            ))}
            <label className="displayPrefGridColorPicker" title="自定义表格线颜色">
              <input
                aria-label="自定义表格线颜色"
                type="color"
                value={preferences.gridLineColor}
                onChange={(event) => updateGridLineColor(event.target.value)}
              />
            </label>
            <button
              aria-label="恢复默认表格线颜色"
              className="iconMiniButton displayPrefGridColorReset"
              title="恢复默认表格线颜色"
              type="button"
              onClick={() => update({ gridLines: "standard", gridLineColor: DEFAULT_GRID_LINE_COLOR })}
            >
              <RotateCcw aria-hidden="true" size={14} />
            </button>
          </div>
        </div>
        <label className="displayPrefField">
          <span className="displayPrefLabel">表格横向滚动条</span>
          <select
            value={preferences.tableScrollbar}
            onChange={(event) => update({ tableScrollbar: event.currentTarget.value as TableScrollbar })}
          >
            <option value="hidden">隐藏</option>
            <option value="system">跟随系统</option>
            <option value="thin">显示细滚动条</option>
          </select>
        </label>
        <label className="displayPrefToggle">
          <input checked={preferences.zebra} type="checkbox" onChange={(event) => update({ zebra: event.target.checked })} />
          <span>斑马纹</span>
        </label>
        <button className="secondaryButton" type="button" onClick={() => update({ ...defaultDisplayPreferences })}>
          恢复默认偏好
        </button>
      </div>

      <section className="displayPrefTableEditor" aria-label="按表格设置">
        <header className="prefTools">
          <label className="displayPrefTablePicker">
            <span>选择表格</span>
            <select value={selectedPreferenceTableKey} onChange={(event) => switchTable(event.target.value)}>
              {PREFERENCE_TABLE_OPTIONS.map((table) => (
                <option key={table.key} value={table.key}>
                  {table.label}
                </option>
              ))}
            </select>
          </label>
          <button className="secondaryButton" type="button" onClick={() => { setActive(null); setMatrix(!matrix); }}>
            {matrix ? "返回表头预览" : "管理全部列"}
          </button>
          {selectedLayoutTable && <>
            <button className="ghostButton" type="button" onClick={preview.resetWidths}>重置列宽</button>
            <button className="ghostButton" type="button" onClick={() => changeLayout(key, { kind: "reset" })}>恢复默认列布局</button>
          </>}
        </header>
        <div className="displayPrefTableAppearance">
          <Segmented
            legend="表格线粗细"
            value={resolveTableGridLineWidth(preferences, selectedPreferenceTableKey)}
            options={GRID_LINE_WIDTH_OPTIONS}
            onChange={(width) => updateTableGridLineWidth(selectedPreferenceTableKey, width)}
          />
          <button
            className="secondaryButton"
            disabled={!preferences.tableGridLineWidths[selectedPreferenceTableKey]}
            type="button"
            onClick={() => resetTableGridLineWidth(selectedPreferenceTableKey)}
          >
            恢复默认线宽
          </button>
        </div>

        {matrix ? <>
          <div className="prefTools">
            <input type="search" aria-label="搜索列名" placeholder="搜索列名" value={filter} onChange={e => setFilter(e.target.value)} />
            {shown.some(c => fields.some(f => f.key === c.key)) && <button className="ghostButton" type="button"
              onClick={() => setSelection([...new Set([...selection, ...fields.filter(f => shown.some(c => c.key === f.key)).map(f => f.key)])])}>选中筛选内数值列</button>}
            {selection.length > 0 && <button className="ghostButton" type="button" onClick={() => setSelection([])}>清空选择</button>}
          </div>
          {!!selection.length && <div className="prefTools batchEdits" role="group" aria-label="批量数字字段格式">
            <strong>已选 {selection.length} 列</strong>{numberControls(selection, "已选列")}
            <small>修改即时应用到全部已选列</small>
          </div>}
          <div className="matrixViewport" tabIndex={0}>
            <div className="prefMatrix">
              <div className="matrixRow matrixLabels"><span>列名</span><span>显示</span><span>固定位置</span><span>顺序</span><span>小数位</span><span>水平</span><span>垂直</span><span>格式</span><span>示例</span><span /></div>
              {shown.map(c => {
                const field = fields.find(f => f.key === c.key);
                const checked = selection.includes(c.key);
                return <div key={c.key} data-selected={checked} className={"matrixRow columnLayoutRow" + (field ? " fieldFormatRow" : "")}>
                  <label>{field && <input type="checkbox" aria-label={"选择" + field.label} checked={checked}
                    onChange={() => setSelection(checked ? selection.filter(k => k !== c.key) : [...selection, c.key])} />}
                    <strong>{field?.label ?? c.label}</strong>
                  </label>
                  {layoutControls(c) || <span style={{gridColumn:"span 3"}}>—</span>}
                  {field ? numberControls([c.key], field.label) : <span style={{gridColumn:"span 4"}}>—</span>}
                  {sample(c, 0)}
                  {field && selectedTable && <button type="button" className="cellFormatBtn" title="恢复数字格式" aria-label={"恢复" + field.label + "数字格式"}
                    onClick={() => resetField(selectedTable.key, c.key)}><RotateCcw size={14} /></button>}
                </div>;
              })}
            </div>
            {!shown.length && <p>没有匹配的列</p>}
          </div>
        </> : <>
          <div className="prefHelp">点击表头设置列，拖动调整顺序或列宽。隐藏列在「管理全部列」中找回。</div>
          <div className="displayPrefColumnPreview" ref={preview.attachScrollContainer} key={key} tabIndex={0}>
            <table aria-label="列显示预览" style={{width: preview.widths.reduce((sum, w) => sum + w, 0), fontSize: "var(--table-font-size)",
              borderColor: preferences.gridLineColor, borderWidth: width}}>
              <colgroup>{preview.columns.map((c, i) => <col key={c.key} style={{width:preview.widths[i]}} />)}</colgroup>
              <thead><tr>{preview.columns.map((c, i) => <th key={c.key} data-column-key={c.key} data-column-locked={!!c.locked} draggable={!c.locked}
                style={cellStyle(c.key)} data-current={active === c.key}>
                <button type="button" title={c.label} aria-expanded={active === c.key} onClick={e => {
                  anchor.current = e.currentTarget; setActive(active === c.key ? null : c.key);
                }}>{c.label}</button>
                <span className="previewResize" onPointerDown={e => preview.startResize(i, e)} />
              </th>)}</tr></thead>
              <tbody>{Array.from({ length: 6 }, (_, i) => <tr key={i} data-stripe={preferences.zebra && i % 2 === 1}>
                {preview.columns.map(c => <td key={c.key} data-current={active === c.key} style={cellStyle(c.key)}>
                  <div style={{height: "calc(var(--table-control-height) + 2 * var(--table-cell-pad-y))"}}>{sample(c, i)}</div>
                </td>)}
              </tr>)}</tbody>
            </table>
          </div>
          {current && <div className="prefInspector" ref={panel} role="dialog" aria-label={current.label + " 列设置"} tabIndex={-1}>
            <div className="prefTools"><strong>{current.label}</strong><button type="button" className="ghostButton" onClick={() => { setActive(null); anchor.current?.focus(); }}>完成</button></div>
            <div className="prefTools">{layoutControls(current)}</div>
            {fields.some(f => f.key === current.key) && selectedTable && <>
              <div className="prefNumbers">
                <span>小数位</span><span>水平对齐</span><span>垂直对齐</span>
                {numberControls([current.key], current.label)}
                <span className="prefExample">{sample(current, 0)}</span>
              </div>
              <button className="ghostButton" type="button" onClick={() => resetField(selectedTable.key, current.key)}>恢复本列数字格式</button>
            </>}
          </div>}
        </>}
      </section>
    </div>
  );
}
