import { kind } from "@platforma-open/milaboratories.clone-annotation.kind";
import {
  BlockStorageFacadeCallbacks,
  createBlockStorage,
  getStorageData,
  normalizeBlockStorage,
  stringifyJson,
} from "@platforma-sdk/model";
import { beforeAll, describe, expect, test } from "vitest";
import type { BlockData, ImportFileHandle, TableMapping, TableVerdict } from "../index";
import { tableCheckRequest } from "../table_mapping";

const callbackRegistry: Record<string, (storageJson: string) => unknown> = {};

beforeAll(async () => {
  Object.assign(globalThis, { cfgRenderCtx: { callbackRegistry } });
  await import("../index");
});

const file = (path: string) =>
  `index://index/${encodeURIComponent(JSON.stringify({ storageId: "s", path }))}` as ImportFileHandle;

const mapping: TableMapping = {
  identity: { kind: "name", column: "ID" },
  chains: "heavyLight",
  sequences: { heavy: "VH", light: "VL" },
  properties: [{ column: "OD", type: "Double" }],
};

/** What a v5 project holds, as far as the args read it. */
const stored = {
  name: "Set",
  leads: [],
  autoDetectRegions: true,
  properties: [],
  form: "trace",
  qualityThreshold: 20,
  numberingScheme: "imgt",
  species: "hsa",
  exportWells: "passed",
  namePattern: "{{Plate}}/{{Well}}_{{Chain}}.ab1",
  traceFiles: [file("/traces/P1/A1_H.ab1")],
};

const table = (over: Partial<BlockData> = {}) => ({
  ...stored,
  form: "tableAa",
  traceFiles: [file("/data/panel.csv")],
  tableMapping: mapping,
  ...over,
});

describe("args of a table", () => {
  test("carry the file and the mapping, and no rows", () => {
    const { value, issues } = derive(table());
    expect(issues).toEqual([]);
    expect(value).toMatchObject({
      form: "tableAa",
      fileShape: "table",
      identity: ["well"],
      identityIsName: true,
      traces: [],
      tagProperties: [],
      declaredFields: { plate: false, chain: true, direction: false },
      table: { file: file("/data/panel.csv"), name: "panel.csv", mapping },
    });
    // A pattern left over from an earlier set plays no part.
    expect(value.namePattern).toBeUndefined();
  });

  test("a well and plate mapping keys on both", () => {
    const { value } = derive(
      table({
        tableMapping: {
          ...mapping,
          identity: { kind: "well", wellColumn: "Well", plateColumn: "Plate" },
        },
      }),
    );
    expect(value).toMatchObject({ identity: ["plate", "well"], identityIsName: false });
  });

  test("a detected chain is not a declared one", () => {
    const { value } = derive(
      table({ tableMapping: { ...mapping, chains: "detect", sequences: { single: "Seq" } } }),
    );
    expect(value.declaredFields).toMatchObject({ chain: false });
  });

  test.for<{ name: string; data: Partial<BlockData>; message: string }>([
    { name: "no file", data: { traceFiles: [] }, message: "Select a table" },
    {
      name: "two files",
      data: { traceFiles: [file("/a.csv"), file("/b.csv")] },
      message: "Select one table: a run reads a single file",
    },
    {
      name: "no mapping",
      data: { tableMapping: undefined },
      message: "Select the columns of the table",
    },
    {
      name: "a property the sheet also has",
      data: { properties: [{ name: "OD", type: "Double", values: {} }] },
      message: "Properties with the same column name: OD, OD (property sheet)",
    },
  ])("$name keeps Run off", ({ data, message }) => {
    expect(derive(table(data)).issues).toEqual([{ severity: "error", message }]);
  });

  test.for<[TableVerdict, string | undefined]>([
    ["checking", "Checking the rows of the table"],
    ["conflict", "The same Sequence ID is on rows that differ"],
    ["empty", "No row of the table has both an ID and a sequence"],
    ["error", "The table cannot be read with the selected columns"],
    ["ok", undefined],
  ])("a row check that says %s", ([verdict, message]) => {
    const { key } = tableCheckRequest(file("/data/panel.csv"), "tableAa", mapping)!;
    const checked = derive(table({ tableChecked: { key, verdict } }));
    expect(checked.issues).toEqual(message === undefined ? [] : [{ severity: "error", message }]);
    // The same answer for another mapping or another file holds nothing back.
    const other = { ...mapping, chains: "heavy" as const };
    expect(derive(table({ tableMapping: other, tableChecked: { key, verdict } })).issues).toEqual(
      [],
    );
  });

  test("a verdict changes neither the args nor the prerun args", () => {
    const { key } = tableCheckRequest(file("/data/panel.csv"), "tableAa", mapping)!;
    const checked = table({ tableChecked: { key, verdict: "ok" } });
    expect(derive(checked).value).toEqual(derive(table()).value);
    expect(derivePrerun(checked)).toEqual(derivePrerun(table()));
  });
});

describe("prerun args of a table", () => {
  test("read the columns at once, and check the rows once they are mapped", () => {
    const unmapped = derivePrerun(table({ tableMapping: undefined }));
    expect(unmapped.table).toEqual({ file: file("/data/panel.csv") });
    expect(derivePrerun(table()).table).toMatchObject({
      file: file("/data/panel.csv"),
      check: { aminoAcid: true, mapping: { chains: "heavyLight" } },
      rows: { aminoAcid: true, mapping: { properties: [{ column: "OD" }] } },
    });
  });

  test("a shape left from a combined set asks for no headers", () => {
    expect(derivePrerun(table({ fileShape: "combined" }))).toMatchObject({
      fileShape: "table",
      traceFiles: [],
    });
  });

  test("another form, or a table form without one file, has none", () => {
    expect(derivePrerun(stored)).not.toHaveProperty("table");
    expect(derivePrerun(table({ traceFiles: [] }))).not.toHaveProperty("table");
    const two = [file("/a.csv"), file("/b.csv")];
    expect(derivePrerun(table({ traceFiles: two }))).not.toHaveProperty("table");
  });
});

describe("args of the other forms", () => {
  test("a trace set is unchanged, and a mapping left over plays no part", () => {
    const plain = derive(stored);
    expect(plain.issues).toEqual([]);
    expect(plain.value).not.toHaveProperty("table");
    expect(plain.value).toMatchObject({
      fileShape: "perFile",
      identity: ["plate", "well"],
      identityIsName: false,
      declaredFields: { plate: true, chain: true, direction: false },
      namePattern: stored.namePattern,
    });
    expect(plain.value.traces).toHaveLength(1);
    expect(derive({ ...stored, tableMapping: mapping }).value).toEqual(plain.value);
  });
});

test("a v5 project opens as it was stored", () => {
  const run = callbackRegistry[BlockStorageFacadeCallbacks.StorageMigrate];
  const result = run(stringifyJson(createBlockStorage(stored, "v5"))) as { newStorageJson: string };
  const storage = normalizeBlockStorage(JSON.parse(result.newStorageJson));
  expect(storage.__dataVersion).toBe("v5");
  expect(getStorageData(storage)).toEqual(stored);
});

describe("the kind's table mapping", () => {
  const parse = (tableMapping: unknown) =>
    kind.parseInitializationParams({ form: "tableNt", fileShape: "table", tableMapping })
      .tableMapping;

  test("survives a template file", () => {
    const full = { ...mapping, genes: { heavy: { v: "V", j: "J" } } };
    expect(parse(JSON.parse(JSON.stringify(full)))).toEqual(full);
  });

  test("may be incomplete", () => {
    expect(
      parse({ identity: { kind: "well" }, chains: "heavy", sequences: {}, properties: [] }),
    ).toMatchObject({ chains: "heavy", sequences: {} });
  });

  test.for<{ name: string; value: unknown; error: string }>([
    {
      name: "an unknown identity",
      value: { ...mapping, identity: { kind: "row" } },
      error: "identity.kind must be one of",
    },
    { name: "an unknown chain choice", value: { ...mapping, chains: "TCR" }, error: "chains must" },
    {
      name: "an unknown slot",
      value: { ...mapping, sequences: { alpha: "A" } },
      error: "sequences key must be one of",
    },
    {
      name: "a property with no type",
      value: { ...mapping, properties: [{ column: "OD" }] },
      error: "properties[0].type is required",
    },
  ])("refuses $name", ({ value, error }) => {
    expect(() => parse(value)).toThrow(error);
  });
});

// Internals

type Derived = {
  value: Record<string, unknown> & { traces?: unknown[] };
  issues: unknown[];
};

/** The args the app would run with, and what keeps them from running. */
function derive(data: unknown): Derived {
  const run = callbackRegistry[BlockStorageFacadeCallbacks.ArgsDerive];
  const result = run(stringifyJson(createBlockStorage(data))) as Partial<Derived> & {
    error?: unknown;
  };
  if (result.error !== undefined && result.issues === undefined)
    throw new Error(`The args were not derived: ${JSON.stringify(result.error)}`);
  return { value: result.value ?? {}, issues: result.issues ?? [] };
}

function derivePrerun(data: unknown): Record<string, unknown> {
  const run = callbackRegistry[BlockStorageFacadeCallbacks.PrerunArgsDerive];
  const result = run(stringifyJson(createBlockStorage(data))) as {
    value: Record<string, unknown>;
  };
  return result.value;
}
