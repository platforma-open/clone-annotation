import type { ImportFileHandle } from "@platforma-open/milaboratories.clone-annotation.model";
import type { PlAgHeaderComponentParams } from "@platforma-sdk/ui-vue";
import { PlAgColumnHeader } from "@platforma-sdk/ui-vue";
import type { ColDef } from "ag-grid-enterprise";
import { useApp } from "./app";
import { ALL_EXTENSIONS } from "./trace_set";

/** The column that shows a row's file and its upload. The grid registers `PlAgCellFile`;
 * the cell's style is in FilesTable.vue. */
export function dataColumn<T>(fileOf: (row: T) => ImportFileHandle): ColDef<T> {
  const app = useApp();
  return {
    headerName: "Data",
    valueGetter: (cell) => (cell.data === undefined ? undefined : fileOf(cell.data)),
    flex: 2,
    minWidth: 160,
    cellClass: "files-data-cell",
    cellStyle: { padding: 0 },
    headerComponent: PlAgColumnHeader,
    headerComponentParams: { type: "File" } satisfies PlAgHeaderComponentParams,
    cellRenderer: "PlAgCellFile",
    cellRendererParams: {
      extensions: ALL_EXTENSIONS,
      resolveProgress: (handle: ImportFileHandle | undefined) =>
        handle ? app.progresses[handle] : undefined,
    },
  };
}
