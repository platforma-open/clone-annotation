<script setup lang="ts">
import type {
  ImportFileHandle,
  TableMapping,
  TableRow,
  TableSlot,
} from "@platforma-open/milaboratories.clone-annotation.model";
import { TABLE_SLOTS } from "@platforma-open/milaboratories.clone-annotation.model";
import { AgGridTheme, PlAgCellFile, PlAgCellStatusTag } from "@platforma-sdk/ui-vue";
import type { ColDef, GridOptions } from "ag-grid-enterprise";
import { AgGridVue } from "ag-grid-vue3";
import { computed } from "vue";
import { useApp } from "./app";
import { dataColumn } from "./data_column";
import { cloneKey } from "./properties";
import type { RowStatus } from "./table_rows";
import { cellValue, rowStatus } from "./table_rows";

const props = defineProps<{
  rows: TableRow[];
  /** The chains no row has. */
  absent: TableSlot[];
  mapping: TableMapping;
  file: ImportFileHandle;
}>();

const app = useApp();

type Row = TableRow & { status: RowStatus; sheetKey: string };

const isName = computed(() => props.mapping.identity.kind === "name");
const hasPlate = computed(
  () => props.mapping.identity.kind === "well" && !!props.mapping.identity.plateColumn,
);

const rowData = computed<Row[]>(() =>
  props.rows.map((row) => ({
    ...row,
    status: rowStatus(row, props.mapping, app.model.data.form ?? "tableAa", props.absent),
    sheetKey: cloneKey(row.plate, row.name, isName.value, hasPlate.value),
  })),
);

const LENGTH_LABELS: Record<TableSlot, string> = {
  heavy: "Heavy Length",
  light: "Light Length",
  single: "Length",
};

function propertyColumn(
  name: string,
  numeric: boolean,
  valueOf: (row: Row) => string | undefined,
): ColDef<Row> {
  return {
    headerName: name,
    headerTooltip: name,
    flex: 1,
    minWidth: 140,
    type: numeric ? "numericColumn" : undefined,
    valueGetter: (cell) => cell.data && cellValue(valueOf(cell.data), numeric),
  };
}

const fileColumn = dataColumn<Row>(() => props.file);

const columnDefs = computed<ColDef<Row>[]>(() => [
  {
    headerName: "Row",
    field: "row",
    width: 80,
    type: "numericColumn",
    headerTooltip: "The row's number in the file. The first line is row 1.",
  },
  ...(hasPlate.value
    ? [{ headerName: "Plate", field: "plate", flex: 1, minWidth: 100 } satisfies ColDef<Row>]
    : []),
  { headerName: isName.value ? "Sequence ID" : "Well", field: "name", flex: 1, minWidth: 140 },
  ...TABLE_SLOTS[props.mapping.chains].map((slot): ColDef<Row> => ({
    headerName: LENGTH_LABELS[slot],
    width: 130,
    type: "numericColumn",
    valueGetter: (cell) => cell.data?.lengths[slot],
  })),
  {
    headerName: "Status",
    width: 120,
    headerTooltip:
      "OK: every sequence is read. ALERT: a chain is missing or cannot be read, or rows with the same ID differ. HOLD: the row makes no clone of its own.",
    valueGetter: (cell) => cell.data?.status.tag,
    cellRendererSelector: (cell) =>
      cell.data && { component: PlAgCellStatusTag, params: { type: cell.data.status.tag } },
  },
  {
    headerName: "Note",
    flex: 2,
    minWidth: 220,
    valueGetter: (cell) => cell.data?.status.note,
    tooltipValueGetter: (cell) => cell.data?.status.note,
  },
  // In the order of the results: the sheet's properties first, then the table's own.
  ...(app.model.data.properties ?? []).map((p) =>
    propertyColumn(p.name, p.type !== "String", (row) => p.values[row.sheetKey]),
  ),
  ...props.mapping.properties.map((p, i) =>
    propertyColumn(p.column, p.type !== "String", (row) => row.values[i]),
  ),
  fileColumn,
]);

const gridOptions: GridOptions<Row> = {
  getRowId: (row) => String(row.data.row),
  rowHeight: 45,
  getMainMenuItems: () => [],
  getContextMenuItems: () => [
    { name: "Remove the table", action: () => (app.model.data.traceFiles = []) },
  ],
  enableBrowserTooltips: true,
  components: { PlAgCellFile },
};
</script>

<template>
  <AgGridVue
    :theme="AgGridTheme"
    :style="{ height: '100%' }"
    :rowData="rowData"
    :columnDefs="columnDefs"
    :defaultColDef="{ suppressHeaderMenuButton: true }"
    :gridOptions="gridOptions"
    data-testid="table-rows"
  />
</template>
