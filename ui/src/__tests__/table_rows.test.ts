import type { TableRow } from "@platforma-open/milaboratories.clone-annotation.model";
import { describe, expect, test } from "vitest";
import { cellValue, rowStatus } from "../table_rows";

const row: TableRow = {
  row: 2,
  plate: "",
  name: "a",
  issue: null,
  unreadable: [],
  lengths: { heavy: 120, light: 110 },
  values: [],
};
const named = { identity: { kind: "name", column: "ID" }, chains: "heavyLight" } as const;
const wells = { identity: { kind: "well", wellColumn: "W" }, chains: "heavyLight" } as const;

describe("rowStatus", () => {
  test.for<{ name: string; row: Partial<TableRow>; tag: string; note?: string }>([
    { name: "a whole row", row: {}, tag: "OK" },
    {
      name: "one chain of two",
      row: { issue: "missing", lengths: { heavy: 120 } },
      tag: "ALERT",
      note: "No light chain",
    },
    {
      name: "an unreadable chain is not a missing one",
      row: { issue: "unreadable", unreadable: ["light"], lengths: { heavy: 120 } },
      tag: "ALERT",
      note: "Light chain has letters that are not amino acids",
    },
    {
      name: "an unreadable chain with no partner",
      row: { issue: "unreadable", unreadable: ["light"], lengths: {} },
      tag: "ALERT",
      note: "Light chain has letters that are not amino acids. No heavy chain",
    },
    { name: "no id", row: { issue: "noId" }, tag: "HOLD", note: "Left out: no Sequence ID" },
    { name: "empty", row: { issue: "noSequence" }, tag: "HOLD", note: "Left out: no sequence" },
    {
      name: "a copy",
      row: { issue: "repeat" },
      tag: "HOLD",
      note: "Repeats an earlier row, read once",
    },
    {
      name: "a clash",
      row: { issue: "conflict" },
      tag: "ALERT",
      note: "Same Sequence ID as a row that differs",
    },
  ])("$name", ({ row: change, tag, note }) => {
    expect(rowStatus({ ...row, ...change }, named, "tableAa", [])).toEqual(
      note === undefined ? { tag } : { tag, note },
    );
  });

  test("a chain no row has is missing from none", () => {
    const heavy: TableRow = { ...row, issue: "missing", lengths: { heavy: 120 } };
    expect(rowStatus(heavy, named, "tableAa", ["light"])).toEqual({ tag: "OK" });
  });

  test("a table of wells speaks of wells", () => {
    expect(rowStatus({ ...row, issue: "noId" }, wells, "tableNt", []).note).toBe(
      "Left out: no well",
    );
  });
});

test("a cell of a number column is a number or nothing", () => {
  expect(cellValue("1.5", true)).toBe(1.5);
  expect(cellValue("0", true)).toBe(0);
  expect(cellValue("NA", true)).toBeUndefined();
  expect(cellValue("", true)).toBeUndefined();
  expect(cellValue("007", false)).toBe("007");
  expect(cellValue(undefined, false)).toBeUndefined();
});
