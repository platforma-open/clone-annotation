import { describe, expect, test } from "vitest";
import type { ImportFileHandle } from "@platforma-open/milaboratories.clone-annotation.model";
import { pathTail } from "@platforma-open/milaboratories.clone-annotation.model";
import { addToSelection, guessForm } from "../trace_set";

describe("pathTail", () => {
  test("a one-segment pattern sees only the file name", () => {
    expect(pathTail("/traces/Plate1/A10.ab1", 1)).toBe("A10.ab1");
  });

  test("a two-segment pattern keeps the plate directory", () => {
    expect(pathTail("/traces/Plate1/A10.ab1", 2)).toBe("Plate1/A10.ab1");
  });

  test("the plate survives even when every file sits in that one folder", () => {
    const paths = ["/d/Plate1/A1.ab1", "/d/Plate1/A2.ab1"];
    expect(paths.map((p) => pathTail(p, 2))).toEqual(["Plate1/A1.ab1", "Plate1/A2.ab1"]);
  });

  test("asking for more segments than exist returns what there is", () => {
    expect(pathTail("A10.ab1", 3)).toBe("A10.ab1");
  });

  test("windows separators are handled", () => {
    expect(pathTail("C:\\data\\P1\\A10.ab1", 2)).toBe("P1/A10.ab1");
  });
});

const handles = (...names: string[]) =>
  names.map(
    (path) =>
      `index://index/${encodeURIComponent(JSON.stringify({ storageId: "s", path }))}` as ImportFileHandle,
  );

describe("addToSelection", () => {
  const traces = handles("a.ab1", "b.ab1");

  test("a first pick guesses the form, and leaves out the tables beside the reads", () => {
    expect(addToSelection([], "trace", [...traces, ...handles("samples.xlsx", "n.txt")])).toEqual({
      files: traces,
      form: "trace",
    });
  });

  test("a later pick adds each file once and keeps the form", () => {
    const more = handles("b.ab1", "c.ab1", "samples.csv");
    expect(addToSelection(traces, "trace", more)).toEqual({
      files: handles("a.ab1", "b.ab1", "c.ab1"),
    });
  });

  test("a table starts a new set, and so does anything picked after one", () => {
    const table = handles("panel.csv");
    const form = "tableAa";
    expect(addToSelection(traces, "trace", table)).toEqual({ files: table, form });
    expect(addToSelection(table, "tableNt", handles("new.csv"))).toEqual({
      files: handles("new.csv"),
      form,
    });
    expect(addToSelection(table, form, traces)).toEqual({ files: traces, form: "trace" });
  });
});

describe("guessForm", () => {
  test.for<[string[], string]>([
    [["a.ab1"], "trace"],
    [["a.fasta"], "fastaNt"],
    [["a.faa"], "fastaAa"],
    [["a.fastq.gz"], "fastqNt"],
    [["a.csv"], "tableAa"],
    [["a.TSV"], "tableAa"],
    [["a.xlsx"], "tableAa"],
    [["a.txt.gz"], "tableAa"],
    [["a.fa", "b.fa", "c.csv"], "fastaNt"],
    [["a.faa", "b.fasta"], "fastaNt"],
    [["a.csv", "b.ab1"], "trace"],
    [["a.pdf"], "trace"],
  ])("%s", ([names, form]) => {
    expect(guessForm(handles(...names))).toBe(form);
  });
});
