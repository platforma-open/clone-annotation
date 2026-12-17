import type {
  ImportFileHandle,
  TableCheck,
  TableColumns,
  TableMapping,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { tableCheckRequest } from "@platforma-open/milaboratories.clone-annotation.model";
import { describe, expect, test } from "vitest";
import { tableState } from "../table_state";

const file = "index://index/a" as ImportFileHandle;
const other = "index://index/b" as ImportFileHandle;

const columns: TableColumns = {
  headers: ["ID", "VH"],
  types: { ID: "String", VH: "String" },
  aminoAcid: ["VH"],
  nucleotide: [],
  repeatedHeaders: [],
  withoutHeader: 0,
  rows: 1,
};

const tableMapping: TableMapping = {
  identity: { kind: "name", column: "ID" },
  chains: "heavy",
  sequences: { heavy: "VH" },
  properties: [],
};

const none = { count: 0, rows: [] };
const check: TableCheck = {
  rows: 1,
  clones: 1,
  conflictingIds: { count: 0, ids: [] },
  noId: none,
  noSequence: none,
  repeats: none,
  missing: { heavy: none, light: none },
  unreadable: none,
  absent: [],
};

const data = { form: "tableAa" as const, traceFiles: [file], tableMapping };
const key = tableCheckRequest(file, "tableAa", tableMapping)!.key;
const read = { tableFile: file, tableColumns: { file, ...columns } };

describe("tableState", () => {
  test("waits for the columns, then for the rows", () => {
    expect(tableState(data, {}, {})).toEqual({ waiting: "columns", notices: [] });
    expect(tableState(data, read, {})).toMatchObject({ waiting: "rows", notices: [] });
    const done = tableState(data, { ...read, tableCheck: { key, ...check } }, {});
    expect(done.waiting).toBeUndefined();
    expect(done.notices).toEqual([]);
  });

  test("an answer about another file or mapping is not used", () => {
    expect(
      tableState(data, { tableFile: file, tableColumns: { file: other, ...columns } }, {}).waiting,
    ).toBe("columns");
    const stale = { ...read, tableCheck: { key: "another", ...check } };
    expect(tableState(data, stale, {}).waiting).toBe("rows");
  });

  test("an earlier table's failure is not this one's", () => {
    const errors = { tableImports: { message: "boom" }, tableColumns: { message: "boom" } };
    expect(tableState(data, { tableFile: other }, errors)).toEqual({
      waiting: "columns",
      notices: [],
    });
  });

  test("an incomplete mapping waits for nothing", () => {
    const state = tableState({ ...data, tableMapping: undefined }, read, {});
    expect(state.waiting).toBeUndefined();
    expect(state.columns?.headers).toEqual(["ID", "VH"]);
  });

  test("a failure is a notice, never an endless wait", () => {
    const message = "boom";
    for (const state of [
      tableState(data, { tableFile: file }, { tableImports: { message } }),
      tableState(data, { tableFile: file }, { tableColumns: { message } }),
      tableState(data, {}, { tableFile: { message }, tableColumns: { message } }),
      tableState(data, { tableFile: file, tableColumns: { file, error: message } }, {}),
      tableState(data, read, { tableCheck: { message } }),
      tableState(data, { ...read, tableCheck: { key, error: message } }, {}),
    ]) {
      expect(state.waiting).toBeUndefined();
      expect(state.notices).toHaveLength(1);
      expect(state.notices[0].type).toBe("error");
    }
  });
});
