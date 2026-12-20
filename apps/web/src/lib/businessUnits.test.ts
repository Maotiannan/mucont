import assert from "node:assert/strict";
import test from "node:test";

import { translateUnitToEnglishSeed } from "./businessUnits.ts";

test("translateUnitToEnglishSeed maps common Chinese units to business English abbreviations", () => {
  assert.equal(translateUnitToEnglishSeed("件"), "pc");
  assert.equal(translateUnitToEnglishSeed("箱"), "ctn");
  assert.equal(translateUnitToEnglishSeed("码"), "yd");
  assert.equal(translateUnitToEnglishSeed("公斤"), "kg");
});

test("translateUnitToEnglishSeed normalizes existing English units", () => {
  assert.equal(translateUnitToEnglishSeed(" PCS "), "pc");
  assert.equal(translateUnitToEnglishSeed("(Cartons)"), "ctn");
  assert.equal(translateUnitToEnglishSeed("YARDS"), "yd");
});

test("translateUnitToEnglishSeed keeps unknown Chinese text for manual maintenance", () => {
  assert.equal(translateUnitToEnglishSeed("扎"), "扎");
  assert.equal(translateUnitToEnglishSeed(""), "");
});
