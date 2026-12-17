import type {
  TableCheck,
  TableColumns,
  TableMapping,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { describe, expect, test } from "vitest";
import {
  checkNotices,
  emptyMapping,
  geneColumns,
  propertyColumns,
  sequenceColumns,
  startMapping,
  withChains,
  withForm,
  withGene,
  withIdentity,
  withProperties,
  withSequence,
} from "../table_form";

const columns: TableColumns = {
  headers: ["ID", "VH", "VL", "VH nt", "OD"],
  types: { ID: "String", VH: "String", VL: "String", "VH nt": "String", OD: "Double" },
  aminoAcid: ["VH", "VL"],
  nucleotide: ["VH nt"],
  repeatedHeaders: [],
  withoutHeader: 0,
  rows: 3,
};

const mapping: TableMapping = {
  identity: { kind: "name", column: "ID" },
  chains: "heavyLight",
  sequences: { heavy: "VH", light: "VL" },
  properties: [{ column: "OD", type: "Double" }],
};

describe("the columns offered", () => {
  test("sequences of the form's alphabet come first, and the other alphabet's not at all", () => {
    expect(sequenceColumns(columns, "tableAa")).toEqual(["VH", "VL", "ID", "OD"]);
    expect(sequenceColumns(columns, "tableNt")).toEqual(["VH nt", "ID", "OD"]);
  });

  test("with none of the alphabet, all but the other alphabet's", () => {
    const short = { ...columns, aminoAcid: [] };
    expect(sequenceColumns(short, "tableAa")).toEqual(["ID", "VH", "VL", "OD"]);
  });

  test("properties are the columns with no other role", () => {
    expect(propertyColumns(columns, mapping)).toEqual(["VH nt", "OD"]);
  });
});

describe("changing the mapping", () => {
  test("a property picked as the id is no longer a property", () => {
    expect(withIdentity(mapping, { kind: "name", column: "OD" }).properties).toEqual([]);
  });

  test("fewer chains drop the column of the chain that went", () => {
    expect(withChains(mapping, "heavy").sequences).toEqual({ heavy: "VH" });
  });

  test("a cleared sequence leaves no empty slot", () => {
    expect(withSequence(mapping, "light", undefined).sequences).toEqual({ heavy: "VH" });
  });

  test("a property takes its column's type", () => {
    expect(withProperties(mapping, ["OD", "ID"], columns).properties).toEqual([
      { column: "OD", type: "Double" },
      { column: "ID", type: "String" },
    ]);
  });

  test("another alphabet drops the sequences of the first", () => {
    expect(withForm(mapping, "tableNt", columns).sequences).toEqual({});
    expect(withForm(mapping, "tableAa", columns)).toEqual(mapping);
  });
});

describe("gene columns", () => {
  const table: TableColumns = { ...columns, headers: [...columns.headers, "V", "J", "LV"] };
  const genes = { heavy: { v: "V", j: "J" }, light: { v: "LV" } };
  const named: TableMapping = { ...mapping, genes };

  test("are offered without the id and the sequences", () => {
    expect(geneColumns(table, named)).toEqual(["VH nt", "OD", "V", "J", "LV"]);
  });

  test("one column can name the genes of both chains, and is no property then", () => {
    const both = withGene(withGene(mapping, "heavy", "v", "OD"), "light", "v", "OD");
    expect(both.genes).toEqual({ heavy: { v: "OD" }, light: { v: "OD" } });
    expect(both.properties).toEqual([]);
    expect(propertyColumns(table, named)).toEqual(["VH nt", "OD"]);
  });

  test("a cleared gene leaves nothing behind", () => {
    const one = withGene(mapping, "light", "j", "J");
    expect(one.genes).toEqual({ light: { j: "J" } });
    expect(withGene(one, "light", "j", undefined)).toEqual(mapping);
  });

  test("go with their chain, with its sequence, and with the amino-acid form", () => {
    expect(withChains(named, "heavy").genes).toEqual({ heavy: genes.heavy });
    expect(withSequence(named, "heavy", undefined).genes).toEqual({ light: genes.light });
    expect(withForm(named, "tableNt", { ...table, aminoAcid: [] }).genes).toBeUndefined();
    expect(withForm(named, "tableAa", table)).toEqual(named);
  });

  test("a gene column picked as the id is no longer a gene", () => {
    expect(withIdentity(named, { kind: "name", column: "V" }).genes).toEqual({
      heavy: { j: "J" },
      light: { v: "LV" },
    });
  });

  test("a file without a gene column starts a new mapping", () => {
    expect(startMapping(named, "tableAa", table).mapping).toEqual(named);
    expect(startMapping(named, "tableAa", columns).mapping).toEqual(emptyMapping());
  });
});

describe("startMapping", () => {
  test("a new table starts empty, under the form its columns suggest", () => {
    expect(startMapping(undefined, "tableAa", { ...columns, aminoAcid: [] })).toEqual({
      form: "tableNt",
      mapping: emptyMapping(),
    });
    const none = { ...columns, aminoAcid: [], nucleotide: [] };
    expect(startMapping(undefined, "tableAa", none).form).toBe("tableAa");
  });

  test("a mapping the file has every column of stays, with the new types", () => {
    const retyped: TableColumns = { ...columns, types: { ...columns.types, OD: "String" } };
    expect(startMapping(mapping, "tableAa", retyped).mapping).toEqual({
      ...mapping,
      properties: [{ column: "OD", type: "String" }],
    });
  });

  test("a mapping that misses a column, or reads the other alphabet, does not", () => {
    const without = { ...columns, headers: columns.headers.filter((h) => h !== "OD") };
    expect(startMapping(mapping, "tableAa", without).mapping).toEqual(emptyMapping());
    expect(startMapping(mapping, "tableNt", columns)).toEqual({
      form: "tableAa",
      mapping: emptyMapping(),
    });
  });
});

describe("checkNotices", () => {
  const none = { count: 0, rows: [] };
  const clean: TableCheck = {
    rows: 9,
    clones: 9,
    conflictingIds: { count: 0, ids: [] },
    noId: none,
    noSequence: none,
    repeats: none,
    missing: { heavy: none, light: none },
    unreadable: none,
    absent: [],
  };

  test("nothing to say about a clean table", () => {
    expect(checkNotices(clean, mapping, "tableAa")).toEqual([]);
  });

  test("repeated ids come alone, the first few named", () => {
    const check = {
      ...clean,
      conflictingIds: { count: 5, ids: ["a", "b", "c", "d"] },
      noId: { count: 1, rows: [4] },
    };
    expect(checkNotices(check, mapping, "tableAa")).toEqual([
      {
        type: "error",
        label: "The same Sequence ID is on rows that differ",
        lines: [
          "a, b, c and 2 more. Each Sequence ID must name one clone. Select another column, or correct the file.",
        ],
      },
    ]);
  });

  test("every other finding is a line with its rows", () => {
    const check = {
      ...clean,
      noId: { count: 1, rows: [4] },
      missing: { heavy: none, light: { count: 2, rows: [5, 9] } },
      unreadable: { count: 4, rows: [2, 3, 6, 7] },
    };
    expect(checkNotices(check, mapping, "tableAa")).toEqual([
      {
        type: "warn",
        label: "Sequences that cannot be read",
        lines: [
          "4 rows (2, 3, 6 and 1 more) have a sequence with letters that are not amino acids. They fail in the results.",
        ],
      },
      {
        type: "info",
        label: "Rows to know about",
        lines: [
          "Row 4 has no Sequence ID. It is left out.",
          '2 rows (5, 9) have no light chain. They fail with "Missing chain", so they are exported only with all sequences.',
        ],
      },
    ]);
  });

  test("a chain no row has is one line, and no row fails for it", () => {
    const check: TableCheck = {
      ...clean,
      missing: { heavy: none, light: { count: 9, rows: [2, 3, 4] } },
      absent: ["light"],
    };
    expect(checkNotices(check, mapping, "tableAa")).toEqual([
      {
        type: "info",
        label: "Rows to know about",
        lines: ["No row has a light chain, so each row is read as a single chain."],
      },
    ]);
  });

  test("a table with no clone is an error", () => {
    expect(checkNotices({ ...clean, clones: 0 }, mapping, "tableAa")[0].type).toBe("error");
  });
});
