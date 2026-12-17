<script setup lang="ts">
import type { TableRows } from "@platforma-open/milaboratories.clone-annotation.model";
import {
  DEFAULT_NAME,
  defaultQualityThreshold,
  EXPORT_WELLS_OPTIONS,
  identityInfo,
  isManyReadsForm,
  isTableForm,
  NUMBERING_SCHEME_OPTIONS,
  recordCheckKeyFor,
  recordCheckPending,
  SPECIES_OPTIONS,
  tableIssues,
  tableRowsRequest,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  PlAlert,
  PlBlockPage,
  PlBtnGhost,
  PlDropdown,
  PlEditableTitle,
  PlNumberField,
  PlSlideModal,
  ReactiveFileContent,
} from "@platforma-sdk/ui-vue";
import { computed } from "vue";
import { useApp } from "./app";
import FilesTable from "./FilesTable.vue";
import ImportDialog from "./ImportDialog.vue";
import LeadsSettings from "./LeadsSettings.vue";
import PropertiesDialog from "./PropertiesDialog.vue";
import { tableState } from "./table_state";
import TableNotices from "./TableNotices.vue";
import TableRowsTable from "./TableRowsTable.vue";
import { compilePattern, describeCombined, describeSelection } from "./trace_set";
import { uploadErrorReason } from "./upload_error";

const app = useApp();

const compiled = computed(() => compilePattern(app.model.data.namePattern ?? ""));

// A combined set shows one row per record, matched on its header; every other
// shape shows one row per file, matched on its path.
const files = computed(() =>
  (app.model.data.fileShape ?? "perFile") === "combined"
    ? describeCombined(app.model.data.fastaHeaders ?? [], compiled.value.pattern)
    : describeSelection(app.model.data.traceFiles ?? [], compiled.value.pattern),
);

// Prerun reads a few files of a "One sequence per file" set and names the first one
// holding a second record. Shown only for the files selected now, so a result from
// before a format or file change does not linger.
const multiRecordFile = computed(() => {
  const result = app.model.outputs.recordCheck;
  const key = recordCheckKeyFor(app.model.data);
  return key !== undefined && result?.key === key ? result.file : undefined;
});

// Run is off until the check is done (the model's args); this says why.
const checkingFiles = computed(() => recordCheckPending(app.model.data));

// A checked file that can't be uploaded (moved, deleted or changed after it was
// picked) fails for good, so the check never runs and Run stays off. Says why,
// instead of "Checking" with no end.
const uploadError = computed(() => {
  const message = app.model.outputErrors.recordCheckImports?.message;
  return message === undefined ? undefined : uploadErrorReason(message);
});

const isTable = computed(() => isTableForm(app.model.data.form));

// A table: why Run is off. The other findings are in the import dialog.
const table = computed(() =>
  isTable.value ? tableState(app.model.data, app.model.outputs, app.model.outputErrors) : undefined,
);
const tableErrors = computed(() => table.value?.notices.filter((n) => n.type === "error") ?? []);
const tableIssue = computed(() =>
  app.model.data.traceFiles.length > 0 ? tableIssues(app.model.data)[0] : undefined,
);

// A table whose rows have names holds sequences, not wells.
const namedTable = computed(() => isTable.value && identityInfo(app.model.data).isName);
const exportOptions = computed(() =>
  EXPORT_WELLS_OPTIONS.map((o) =>
    namedTable.value ? { ...o, label: o.label.replace("wells", "sequences") } : o,
  ),
);

// The rows of the table, for the columns mapped now. Until they are listed, the file is
// one row of the files table.
const reactiveFileContent = ReactiveFileContent.useGlobal();
const tableRows = computed(() => {
  const { form, traceFiles, tableMapping } = app.model.data;
  const file = traceFiles[0];
  if (form === undefined || !isTableForm(form) || file === undefined) return undefined;
  const key = tableRowsRequest(file, form, tableMapping)?.key;
  const listed = reactiveFileContent.getContentJson<TableRows>(
    app.model.outputs.tableRows?.handle,
  )?.value;
  if (tableMapping === undefined || key === undefined || listed?.key !== key) return undefined;
  const { rows, absent } = listed;
  return rows.length > 0
    ? { rows, absent, total: listed.total, mapping: tableMapping, file }
    : undefined;
});
</script>

<template>
  <PlBlockPage>
    <template #title>
      <PlEditableTitle
        v-model="app.model.data.name"
        max-width="600px"
        :placeholder="DEFAULT_NAME"
        :max-length="40"
      />
    </template>

    <template #append>
      <PlBtnGhost
        icon="dna-import"
        data-testid="add-files"
        @click.stop="() => (app.showImportDialog = true)"
      >
        Add Files
      </PlBtnGhost>
      <PlBtnGhost
        icon="table"
        data-testid="add-properties"
        @click.stop="() => (app.showPropertiesDialog = true)"
      >
        Add Properties
      </PlBtnGhost>
      <PlBtnGhost
        icon="settings"
        data-testid="open-settings"
        @click.stop="() => (app.showSettings = true)"
      >
        Settings
      </PlBtnGhost>
    </template>

    <PlAlert
      v-if="checkingFiles && uploadError"
      type="error"
      data-testid="record-check-upload-error"
    >
      The files can't be checked: {{ uploadError }}. Run stays off until the files are imported
      again.
    </PlAlert>
    <PlAlert v-else-if="checkingFiles" type="info" data-testid="record-check-alert">
      Checking the input files. Run is available once the check is done.
    </PlAlert>
    <PlAlert v-else-if="multiRecordFile" type="warn" data-testid="multi-record-alert">
      Some files hold more than one record ({{ multiRecordFile }}). "One sequence per file" format
      might not be the best choice for this data
    </PlAlert>

    <TableNotices v-if="tableErrors.length" :notices="tableErrors" />
    <PlAlert v-else-if="tableIssue" type="info" data-testid="table-issue-alert">
      <template v-if="table?.waiting">
        Checking the table. Run is available once the check is done.
      </template>
      <template v-else>Run is off: {{ tableIssue }}. Open Add Files to change it.</template>
    </PlAlert>

    <PlAlert
      v-if="tableRows && tableRows.total > tableRows.rows.length"
      type="info"
      data-testid="table-cut-alert"
    >
      The first {{ tableRows.rows.length }} of {{ tableRows.total }} rows are listed. The run reads
      all of them.
    </PlAlert>

    <div class="grid-area">
      <TableRowsTable
        v-if="tableRows"
        :rows="tableRows.rows"
        :absent="tableRows.absent"
        :mapping="tableRows.mapping"
        :file="tableRows.file"
      />
      <FilesTable v-else :files="files" />
    </div>

    <ImportDialog v-if="app.showImportDialog" />
    <PropertiesDialog v-if="app.showPropertiesDialog" />
  </PlBlockPage>

  <PlSlideModal
    v-model="app.showSettings"
    close-on-outside-click
    shadow
    width="40%"
    data-testid="settings-panel"
  >
    <template #title>Settings</template>

    <PlDropdown
      v-model="app.model.data.species"
      :options="SPECIES_OPTIONS"
      :required="true"
      :error="!app.model.data.species ? 'Species is required' : undefined"
      label="Species"
      data-testid="settings-species"
    >
      <template #tooltip>
        The germline library to align against. Regions, chain and translation do not depend on it,
        so material no library covers still annotates.
      </template>
    </PlDropdown>

    <PlDropdown
      v-model="app.model.data.numberingScheme"
      :options="NUMBERING_SCHEME_OPTIONS"
      :required="true"
      :error="!app.model.data.numberingScheme ? 'Numbering scheme is required' : undefined"
      label="Numbering scheme"
      data-testid="settings-numbering-scheme"
    >
      <template #tooltip>
        Where the framework and CDR boundaries fall. The three conventions draw them differently, so
        pick the one your data and collaborators use.
      </template>
    </PlDropdown>

    <PlNumberField
      v-if="!isTable"
      v-model="app.model.data.qualityThreshold"
      label="Quality threshold"
      data-testid="settings-quality-threshold"
      :min-value="0"
      :max-value="60"
      :placeholder="String(defaultQualityThreshold(app.model.data.form))"
    >
      <template #tooltip>
        <template v-if="isManyReadsForm(app.model.data.form)">
          Reads whose mean quality is below this are dropped before they are grouped. At 10, the
          default cut-off, it allows about 1 error in 10 bases. Raise it to keep only better reads,
          or set 0 to keep every read.
        </template>
        <template v-else>
          The error rate allowed in the part of each read that is kept. At 20, the default, that is
          about 1 error in 100 bases. The block cuts off the read ends and keeps the stretch that
          stays within this rate. Raise it for fewer errors, or lower it to keep longer reads.
        </template>
      </template>
    </PlNumberField>

    <PlDropdown
      v-model="app.model.data.exportWells"
      :options="exportOptions"
      :required="true"
      :error="!app.model.data.exportWells ? 'Export is required' : undefined"
      label="Export"
      data-testid="settings-export-wells"
    >
      <template #tooltip>
        <template v-if="namedTable">
          Which sequences to pass on to the next blocks, based on their verdict in Sequence QC.
        </template>
        <template v-else>
          Which wells to pass on to the next blocks, based on their verdict in Plate View.
        </template>
      </template>
    </PlDropdown>

    <LeadsSettings />
  </PlSlideModal>
</template>

<style scoped>
.grid-area {
  flex: 1;
  min-height: 300px;
}
</style>
