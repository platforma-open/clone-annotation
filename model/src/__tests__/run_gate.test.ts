import type { Receptor, Species } from "@platforma-open/milaboratories.clone-annotation.kind";
import { expect, test } from "vitest";

/** What the model answers when a block made from these params asks to run. */
async function runArgs(params: { receptor?: Receptor; species: Species }) {
  const model: Record<string, (...args: string[]) => unknown> = {};
  (globalThis as Record<string, unknown>).cfgRenderCtx ??= { callbackRegistry: model };
  await import("../index");
  const registry = (globalThis as unknown as { cfgRenderCtx: { callbackRegistry: typeof model } })
    .cfgRenderCtx.callbackRegistry;
  const made = registry["__pl_storage_initialFromParams"]!(JSON.stringify(params), "{}") as {
    error?: string;
    storageJson?: string;
  };
  if (made.storageJson === undefined) throw new Error(`the params were refused: ${made.error}`);
  return registry["__pl_args_derive"]!(made.storageJson);
}

test("a species without the receptor's genes keeps Run off, however the block was made", async () => {
  expect(await runArgs({ receptor: "TCRGD", species: "rat" })).toMatchObject({
    error: expect.stringContaining("No T-cell receptor genes"),
  });
  expect(await runArgs({ receptor: "TCRAB", species: "rat" })).toMatchObject({
    value: { receptor: "TCRAB", species: "rat" },
  });
  expect(await runArgs({ species: "rabbit" })).toMatchObject({ value: { species: "rabbit" } });
});
