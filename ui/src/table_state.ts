import type {
  BlockData,
  ImportFileHandle,
  TableCheck,
  TableColumns,
  TableError,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { tableCheckRequest } from "@platforma-open/milaboratories.clone-annotation.model";
import type { Notice } from "./table_form";
import { checkNotices } from "./table_form";
import { uploadErrorReason } from "./upload_error";

type TableOutputs = {
  /** The table the outputs and errors below are about. */
  tableFile?: ImportFileHandle;
  tableColumns?: (TableColumns | TableError) & { file: ImportFileHandle };
  tableCheck?: (TableCheck | TableError) & { key: string };
};

type TableOutputErrors = Partial<
  Record<
    "tableFile" | "tableImports" | "tableColumns" | "tableCheck",
    { message: string } | undefined
  >
>;

export type TableState = {
  /** The selected table's columns, once they are read. */
  columns?: TableColumns;
  /** What the backend is doing with the table, if anything. */
  waiting?: "columns" | "rows";
  notices: Notice[];
};

/**
 * What is known about the selected table. Outputs and errors keep the last answer while a new
 * one is computed, so each is used only when it is about the file and the mapping selected now.
 */
export function tableState(
  data: Pick<BlockData, "form" | "traceFiles" | "tableMapping">,
  outputs: TableOutputs,
  errors: TableOutputErrors,
): TableState {
  const file = data.traceFiles[0];
  if (file === undefined || data.form === undefined) return { notices: [] };

  // Without a readable file name an error cannot be told from an earlier table's, so it shows.
  if (outputs.tableFile !== file && errors.tableFile === undefined)
    return { waiting: "columns", notices: [] };
  const upload = errors.tableImports?.message;
  if (upload !== undefined)
    return { notices: [failure(`The table cannot be read: ${uploadErrorReason(upload)}.`)] };
  if (errors.tableColumns !== undefined)
    return { notices: [failure("Reading the columns of the table failed.")] };

  const columns = outputs.tableColumns?.file === file ? outputs.tableColumns : undefined;
  if (columns === undefined) return { waiting: "columns", notices: [] };
  if ("error" in columns) return { notices: [failure(columns.error)] };

  const request = tableCheckRequest(file, data.form, data.tableMapping);
  if (request === undefined || data.tableMapping === undefined) return { columns, notices: [] };
  if (errors.tableCheck !== undefined)
    return { columns, notices: [failure("Checking the rows of the table failed.")] };
  const check = outputs.tableCheck?.key === request.key ? outputs.tableCheck : undefined;
  if (check === undefined) return { columns, waiting: "rows", notices: [] };
  return {
    columns,
    notices:
      "error" in check ? [failure(check.error)] : checkNotices(check, data.tableMapping, data.form),
  };
}

function failure(line: string): Notice {
  return { type: "error", label: "The table cannot be used", lines: [line] };
}
