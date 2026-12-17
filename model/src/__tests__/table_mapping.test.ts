import { describe, expect, test } from "vitest";
import type { TableMapping } from "@platforma-open/milaboratories.clone-annotation.kind";
import {
  propertyCollisions,
  runTableMapping,
  tableCheckRequest,
  tableMappingIssues,
  tableRowsRequest,
} from "../table_mapping";

const mapping: TableMapping = {
  identity: { kind: "name", column: "ID" },
  chains: "heavyLight",
  sequences: { heavy: "VH", light: "VL" },
  properties: [{ column: "OD", type: "Double" }],
};

describe("tableMappingIssues", () => {
  test.for<{ name: string; mapping: TableMapping | undefined; issues: string[] }>([
    { name: "complete", mapping, issues: [] },
    { name: "no mapping", mapping: undefined, issues: ["Select the columns of the table"] },
    {
      name: "nothing picked",
      mapping: { ...mapping, identity: { kind: "name" }, sequences: {} },
      issues: [
        "Select the Sequence ID column",
        "Select the heavy chain column",
        "Select the light chain column",
      ],
    },
    {
      name: "a well with no plate",
      mapping: { ...mapping, identity: { kind: "well", wellColumn: "Well" } },
      issues: [],
    },
    {
      name: "a plate with no well",
      mapping: { ...mapping, identity: { kind: "well", plateColumn: "Plate" } },
      issues: ["Select the Well column"],
    },
    {
      name: "one column for both chains",
      mapping: { ...mapping, sequences: { heavy: "VH", light: "VH" } },
      issues: ["The heavy and light chains need different columns"],
    },
    {
      name: "one column for the well and the plate",
      mapping: {
        ...mapping,
        identity: { kind: "well", wellColumn: "Well", plateColumn: "Well" },
      },
      issues: ["The well and the plate need different columns"],
    },
    {
      name: "a column of another chain choice does not count",
      mapping: { ...mapping, chains: "detect" },
      issues: ["Select the sequence column"],
    },
  ])("$name", ({ mapping, issues }) => {
    expect(tableMappingIssues(mapping)).toEqual(issues);
  });
});

describe("runTableMapping", () => {
  const genes = { heavy: { v: "V", j: "J" }, light: { v: "LV" } };

  test("drops the columns of a chain choice no longer selected", () => {
    const run = runTableMapping("tableAa", { ...mapping, chains: "heavy", genes });
    expect(run.sequences).toEqual({ heavy: "VH" });
    expect(run.genes).toEqual({ heavy: { v: "V", j: "J" } });
  });

  test("a chain with no gene leaves nothing behind", () => {
    const run = (genes: TableMapping["genes"]) => runTableMapping("tableAa", { ...mapping, genes });
    expect(run({})).toEqual(mapping);
    expect(run({ heavy: {}, light: { v: "LV" } }).genes).toEqual({ light: { v: "LV" } });
  });

  test("a nucleotide table carries no gene columns", () => {
    expect(runTableMapping("tableNt", { ...mapping, genes })).toEqual(mapping);
  });
});

describe("tableCheckRequest", () => {
  const key = (m: TableMapping, form: "tableAa" | "tableNt" = "tableAa", file = "f") =>
    tableCheckRequest(file, form, m)?.key;

  test("waits for a complete mapping", () => {
    expect(tableCheckRequest("f", "tableAa", undefined)).toBeUndefined();
    expect(key({ ...mapping, sequences: { heavy: "VH" } })).toBeUndefined();
  });

  test("the key changes with everything the answer depends on", () => {
    const keys = [
      key(mapping),
      key(mapping, "tableNt"),
      key(mapping, "tableAa", "g"),
      key({ ...mapping, identity: { kind: "name", column: "Other" } }),
      key({ ...mapping, identity: { kind: "well", wellColumn: "ID" } }),
      key({ ...mapping, identity: { kind: "well", wellColumn: "ID", plateColumn: "P" } }),
      key({ ...mapping, sequences: { heavy: "VL", light: "VH" } }),
      key({ ...mapping, chains: "heavy" }),
    ];
    expect(new Set(keys).size).toBe(keys.length);
  });

  test("and with nothing else", () => {
    expect(
      key({
        properties: [],
        sequences: { light: "VL", heavy: "VH", single: "Seq" },
        chains: "heavyLight",
        identity: { column: "ID", kind: "name" },
        genes: { heavy: { v: "V" } },
      }),
    ).toBe(key(mapping));
  });
});

test("propertyCollisions groups names that make one exported column", () => {
  const named = (...columns: string[]): TableMapping => ({
    ...mapping,
    properties: columns.map((column) => ({ column, type: "String" })),
  });
  expect(propertyCollisions(named("KD (nM)", "KD nM", "OD", "od"), ["Yield"])).toEqual([]);
  expect(propertyCollisions(named("KD nM", "KD, nM", "OD"), ["OD"])).toEqual([
    ["KD nM", "KD, nM"],
    ["OD", "OD (property sheet)"],
  ]);
  // Two names of the sheet alone are not the table's to report.
  expect(propertyCollisions(named("OD"), ["A B", "A-B"])).toEqual([]);
});

describe("tableRowsRequest", () => {
  const request = (m: TableMapping) => tableRowsRequest("f", "tableAa", m);

  test("waits for a complete mapping", () => {
    expect(tableRowsRequest("f", "tableAa", undefined)).toBeUndefined();
    expect(request({ ...mapping, sequences: { heavy: "VH" } })).toBeUndefined();
  });

  test("the key changes with the property columns and their order", () => {
    const b = { column: "B", type: "String" as const };
    const keys = [
      request(mapping)?.key,
      request({ ...mapping, properties: [] })?.key,
      request({ ...mapping, properties: [...mapping.properties, b] })?.key,
      request({ ...mapping, properties: [b, ...mapping.properties] })?.key,
      request({ ...mapping, chains: "heavy" })?.key,
    ];
    expect(new Set(keys).size).toBe(keys.length);
  });

  test("a property's type asks nothing new of the listing", () => {
    const text = { ...mapping, properties: [{ column: "OD", type: "String" as const }] };
    expect(request(text)).toEqual(request(mapping));
  });

  test("a property asks nothing new of the row check", () => {
    const check = (m: TableMapping) => tableCheckRequest("f", "tableAa", m);
    expect(check({ ...mapping, properties: [] })).toEqual(check(mapping));
  });
});
