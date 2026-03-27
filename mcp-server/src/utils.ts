// ── Registry types ────────────────────────────────────────────────────

export interface ParamSpec {
  remoteName: string;
  type: "string" | "int" | "float" | "bool";
  default?: string | number | boolean;
}

export interface CommandSpec {
  library: string;
  functionName: string;
  returns: string;
  params: Record<string, ParamSpec>;
}

// ── Structured response types ─────────────────────────────────────────

interface StructuredOk { ok: true; value: string }
interface StructuredFail { ok: false; error: string; hint?: string }
export type StructuredEnvelope = StructuredOk | StructuredFail;

export function isStructuredEnvelope(v: unknown): v is StructuredEnvelope {
  if (typeof v !== "object" || v === null) return false;
  const obj = v as Record<string, unknown>;
  return typeof obj.ok === "boolean";
}

export function safeJsonParse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

// ── Param coercion ─────────────────────────────────────────────────────

export function coerceParam(value: unknown, spec: ParamSpec): unknown {
  if (value === undefined || value === null) {
    if (spec.default !== undefined) return spec.default;
    switch (spec.type) {
      case "string": return "";
      case "int":    return 0;
      case "float":  return 0;
      case "bool":   return false;
    }
  }
  switch (spec.type) {
    case "string": return String(value);
    case "int": {
      const n = Number(value);
      if (Number.isNaN(n)) {
        console.error(`[UCLI] WARNING: coercing non-numeric value "${value}" to 0 for int param`);
        return 0;
      }
      return Math.round(n);
    }
    case "float": {
      const n = Number(value);
      if (Number.isNaN(n)) {
        console.error(`[UCLI] WARNING: coercing non-numeric value "${value}" to 0 for float param`);
        return 0;
      }
      return n;
    }
    case "bool": {
      if (typeof value === "string") {
        const lower = value.toLowerCase();
        if (lower === "false" || lower === "0" || lower === "no" || lower === "") return false;
        return true;
      }
      return Boolean(value);
    }
  }
}
