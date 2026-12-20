import assert from "node:assert/strict";
import test from "node:test";

import { applyGridPaste, parseClipboardGrid, parseGridClipboardText } from "./gridClipboard.ts";

test("含 tab 的文本判定为区域粘贴", () => {
  assert.equal(Boolean(parseGridClipboardText("a\tb")), true);
  assert.equal(parseGridClipboardText("红色x100\n蓝色x200"), null);
  assert.equal(parseGridClipboardText("plain"), null);
});

test("解析 Excel TSV，丢弃末尾空行，保留行内空格", () => {
  assert.deepEqual(parseClipboardGrid("a\tb\nc\td\n"), [
    ["a", "b"],
    ["c", "d"],
  ]);
  assert.deepEqual(parseClipboardGrid("a\t\nb\t2"), [
    ["a", ""],
    ["b", "2"],
  ]);
});

test("applyGridPaste 从起始列按视觉顺序应用单元格", () => {
  const applied: Array<{ rowOffset: number; fieldKey: string; value: string }> = [];

  const count = applyGridPaste({
    grid: [
      ["1", "2"],
      ["3", "4"],
    ],
    startFieldKey: "b",
    fieldOrder: ["a", "b", "c"],
    apply: (rowOffset, fieldKey, value) => applied.push({ rowOffset, fieldKey, value }),
  });

  assert.equal(count, 4);
  assert.deepEqual(applied, [
    { rowOffset: 0, fieldKey: "b", value: "1" },
    { rowOffset: 0, fieldKey: "c", value: "2" },
    { rowOffset: 1, fieldKey: "b", value: "3" },
    { rowOffset: 1, fieldKey: "c", value: "4" },
  ]);
});

test("applyGridPaste 丢弃超出字段范围的列", () => {
  const applied: Array<{ rowOffset: number; fieldKey: string; value: string }> = [];

  const count = applyGridPaste({
    grid: [["1", "2", "3"]],
    startFieldKey: "b",
    fieldOrder: ["a", "b", "c"],
    apply: (rowOffset, fieldKey, value) => applied.push({ rowOffset, fieldKey, value }),
  });

  assert.equal(count, 2);
  assert.deepEqual(applied, [
    { rowOffset: 0, fieldKey: "b", value: "1" },
    { rowOffset: 0, fieldKey: "c", value: "2" },
  ]);
});

test("Excel TSV 保留包裹字段内的 CRLF、LF、Tab 和转义引号", () => {
  assert.deepEqual(parseClipboardGrid('"line 1\r\nline 2\t""quoted"""\tSpec A\r\n"line 3\nline 4"\tSpec B\r\n\r\n'), [
    ['line 1\r\nline 2\t"quoted"', "Spec A"],
    ["line 3\nline 4", "Spec B"],
  ]);
  assert.deepEqual(parseClipboardGrid('raw "quoted"\t1\r\n\r\n""\t\r\n'), [
    ['raw "quoted"', "1"], [""], ["", ""],
  ]);
});

test("单字段内的 Tab 与普通多行文本不触发区域粘贴", () => {
  assert.equal(parseGridClipboardText('"packing\tlabel\nsecond line"\r\n'), null);
  assert.equal(parseGridClipboardText("red\nblue"), null);
  assert.equal(parseGridClipboardText('a\t"unclosed'), null);
  assert.deepEqual(parseGridClipboardText("a\t"), [["a", ""]]);
});

test("重排列按可见位置写入，夹在中间的可见只读列占位", () => {
  const applied: Array<[number, string, string]> = [];
  applyGridPaste({
    grid: [["packing", "ignored", "spec"], ["other packing", "ignored", "other spec"]],
    startFieldKey: "packing",
    fieldOrder: ["packing", undefined, "spec"],
    apply: (row, field, value) => applied.push([row, field, value]),
  });
  assert.deepEqual(applied, [
    [0, "packing", "packing"], [0, "spec", "spec"],
    [1, "packing", "other packing"], [1, "spec", "other spec"],
  ]);
});
