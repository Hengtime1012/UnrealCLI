import { describe, it, expect, vi } from "vitest";
import { coerceParam, safeJsonParse, isStructuredEnvelope, type ParamSpec } from "../src/utils.js";

// ── coerceParam tests ─────────────────────────────────────────────────

describe("coerceParam", () => {
  it("returns default when value is undefined", () => {
    const spec: ParamSpec = { remoteName: "X", type: "string", default: "hello" };
    expect(coerceParam(undefined, spec)).toBe("hello");
  });

  it("returns type zero-value when no default and value is undefined", () => {
    expect(coerceParam(undefined, { remoteName: "X", type: "string" })).toBe("");
    expect(coerceParam(undefined, { remoteName: "X", type: "int" })).toBe(0);
    expect(coerceParam(undefined, { remoteName: "X", type: "float" })).toBe(0);
    expect(coerceParam(undefined, { remoteName: "X", type: "bool" })).toBe(false);
  });

  it("coerces null the same as undefined", () => {
    const spec: ParamSpec = { remoteName: "X", type: "int", default: 42 };
    expect(coerceParam(null, spec)).toBe(42);
  });

  it("coerces string to int via Math.round", () => {
    expect(coerceParam("3.7", { remoteName: "X", type: "int" })).toBe(4);
    expect(coerceParam("5", { remoteName: "X", type: "int" })).toBe(5);
  });

  it("coerces NaN string to 0 for int with warning", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(coerceParam("abc", { remoteName: "X", type: "int" })).toBe(0);
    expect(spy).toHaveBeenCalledWith(expect.stringContaining("non-numeric"));
    spy.mockRestore();
  });

  it("coerces NaN string to 0 for float with warning", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(coerceParam("xyz", { remoteName: "X", type: "float" })).toBe(0);
    expect(spy).toHaveBeenCalledWith(expect.stringContaining("non-numeric"));
    spy.mockRestore();
  });

  it("coerces string 'false' to boolean false (not truthy)", () => {
    expect(coerceParam("false", { remoteName: "X", type: "bool" })).toBe(false);
    expect(coerceParam("False", { remoteName: "X", type: "bool" })).toBe(false);
    expect(coerceParam("FALSE", { remoteName: "X", type: "bool" })).toBe(false);
  });

  it("coerces string '0' and 'no' to boolean false", () => {
    expect(coerceParam("0", { remoteName: "X", type: "bool" })).toBe(false);
    expect(coerceParam("no", { remoteName: "X", type: "bool" })).toBe(false);
    expect(coerceParam("No", { remoteName: "X", type: "bool" })).toBe(false);
  });

  it("coerces empty string to boolean false", () => {
    expect(coerceParam("", { remoteName: "X", type: "bool" })).toBe(false);
  });

  it("coerces truthy strings to boolean true", () => {
    expect(coerceParam("true", { remoteName: "X", type: "bool" })).toBe(true);
    expect(coerceParam("yes", { remoteName: "X", type: "bool" })).toBe(true);
    expect(coerceParam("1", { remoteName: "X", type: "bool" })).toBe(true);
  });

  it("coerces actual boolean values correctly", () => {
    expect(coerceParam(true, { remoteName: "X", type: "bool" })).toBe(true);
    expect(coerceParam(false, { remoteName: "X", type: "bool" })).toBe(false);
  });

  it("coerces number to string", () => {
    expect(coerceParam(42, { remoteName: "X", type: "string" })).toBe("42");
  });

  it("coerces valid float string", () => {
    expect(coerceParam("3.14", { remoteName: "X", type: "float" })).toBe(3.14);
  });
});

// ── safeJsonParse tests ───────────────────────────────────────────────

describe("safeJsonParse", () => {
  it("parses valid JSON", () => {
    expect(safeJsonParse('{"ok":true,"value":"hello"}')).toEqual({ ok: true, value: "hello" });
  });

  it("returns undefined for invalid JSON", () => {
    expect(safeJsonParse("not json")).toBeUndefined();
  });

  it("returns undefined for empty string", () => {
    expect(safeJsonParse("")).toBeUndefined();
  });

  it("parses arrays", () => {
    expect(safeJsonParse("[1,2,3]")).toEqual([1, 2, 3]);
  });

  it("parses null", () => {
    expect(safeJsonParse("null")).toBeNull();
  });
});

// ── isStructuredEnvelope tests ────────────────────────────────────────

describe("isStructuredEnvelope", () => {
  it("detects success envelope", () => {
    expect(isStructuredEnvelope({ ok: true, value: "/Game/Test" })).toBe(true);
  });

  it("detects failure envelope", () => {
    expect(isStructuredEnvelope({ ok: false, error: "Not found", hint: "Try X" })).toBe(true);
  });

  it("rejects non-object values", () => {
    expect(isStructuredEnvelope("string")).toBe(false);
    expect(isStructuredEnvelope(42)).toBe(false);
    expect(isStructuredEnvelope(null)).toBe(false);
    expect(isStructuredEnvelope(undefined)).toBe(false);
  });

  it("rejects objects without ok field", () => {
    expect(isStructuredEnvelope({ error: "test" })).toBe(false);
    expect(isStructuredEnvelope({})).toBe(false);
  });

  it("rejects objects where ok is not boolean", () => {
    expect(isStructuredEnvelope({ ok: "true" })).toBe(false);
    expect(isStructuredEnvelope({ ok: 1 })).toBe(false);
  });
});
