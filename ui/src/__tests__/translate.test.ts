import { describe, expect, test } from "vitest";
import { translateDNA } from "../translate";

describe("translateDNA", () => {
  test("reads codons from the first base and drops a partial one", () => {
    expect(translateDNA("ATGTGGTAAgc")).toBe("MW*");
  });

  test("an unreadable codon is X", () => {
    expect(translateDNA("ATGNNN")).toBe("MX");
  });
});
