<script setup lang="ts">
import type {
  FileShape,
  ImportFileHandle,
  InputForm,
  TableMapping,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  basename,
  defaultQualityThreshold,
  DEFAULT_NAME,
  FILE_SHAPE_OPTIONS,
  fileShapesFor,
  getFilePathFromHandle,
  INPUT_FORM_OPTIONS,
  isManyReadsForm,
  isTableForm,
  tableCheckRequest,
  tableIssues,
} from "@platforma-open/milaboratories.clone-annotation.model";
import {
  PlAlert,
  PlBtnGhost,
  PlBtnPrimary,
  PlBtnSecondary,
  PlDialogModal,
  PlDropdown,
  PlFileDialog,
  PlProgressCell,
  PlRow,
  PlTextField,
} from "@platforma-sdk/ui-vue";
import { computed, reactive, watch } from "vue";
import { useApp } from "./app";
import ParsedFilesList from "./ParsedFilesList.vue";
import FieldValues from "./FieldValues.vue";
import PatternBuilder from "./PatternBuilder.vue";
import PatternHelp from "./PatternHelp.vue";
import { startMapping, withForm } from "./table_form";
import { tableState } from "./table_state";
import TableMappingForm from "./TableMappingForm.vue";
import TableNotices from "./TableNotices.vue";
import { checkSelection, pooledFiles, summarizeFields } from "./selection_summary";
import {
  addToSelection,
  ALL_EXTENSIONS,
  compilePattern,
  describeCombined,
  describeSelection,
  isMultiRecordForm,
} from "./trace_set";

const app = useApp();

// The early commits below write a combined set's files, or a table and its mapping,
// straight to the live model, so prerun can read their headers or columns. The form
// rides along, because prerun reads by it. If the scientist cancels instead of
// importing, these fields are put back to what they were before the dialog.
const resumed = app.beforeImport !== undefined;
const saved = (app.beforeImport ??= {
  form: app.model.data.form,
  fileShape: app.model.data.fileShape,
  traceFiles: app.model.data.traceFiles,
  fastaHeaders: app.model.data.fastaHeaders,
  tableMapping: app.model.data.tableMapping,
  tableChecked: app.model.data.tableChecked,
  startedFor:
    isTableForm(app.model.data.form) && app.model.data.tableMapping !== undefined
      ? app.model.data.traceFiles[0]
      : undefined,
});
let imported = false;

function pickedShape(shape: FileShape | undefined): "perFile" | "combined" | undefined {
  return shape === "perFile" || shape === "combined" ? shape : undefined;
}

// A table's columns are changed here, so an imported table opens on its form. So does a set
// this dialog had begun to read when its page was left.
const opensOnForm =
  app.model.data.traceFiles.length > 0 &&
  (isTableForm(app.model.data.form) || (resumed && app.model.data.fileShape === "combined"));

// The component is mounted only while importing, so its state starts fresh each
// time: otherwise the picker is open, the form is not. The form appears once files
// arrive, and its input type is guessed from what was selected.
const draft = reactive({
  name: app.model.data.name || DEFAULT_NAME,
  form: (app.model.data.form ?? "trace") as InputForm,
  // The pick the scientist makes for a FASTA or FASTQ set. A nanopore set's or a
  // table's shape is fixed, so it does not carry over into a switch to another form.
  fileShape: pickedShape(app.model.data.fileShape),
  pattern: app.model.data.namePattern ?? "",
  tableMapping: app.model.data.tableMapping as TableMapping | undefined,
  files: [...(app.model.data.traceFiles ?? [])],
  filePickerOpen: !opensOnForm,
  formOpen: opensOnForm,
});

// A combined FASTA keys on the record header, so its example is a header; the
// other shapes key on the file path. Vue reads `{{` as interpolation, so the
// token examples live here, not in the template.
const example = computed(() => {
  if (isMultiRecordForm(draft.form)) {
    const ext = draft.form === "fastqNt" ? ".fastq" : ".fasta";
    return draft.fileShape === "combined"
      ? "{{Name}}_{{Chain}}"
      : `{{Plate}}/{{Well}}_{{Chain}}${ext}`;
  }
  if (isManyReadsForm(draft.form)) return "{{Plate}}/{{Well}}_{{Chain}}.fastq";
  return "{{Plate}}_{{Chain}}_{{Direction}}_{{Well}}.ab1";
});

const isCombined = computed(() => isMultiRecordForm(draft.form) && draft.fileShape === "combined");

// The formats this input type can be read in. A trace has one (one file per clone)
// and a nanopore type has one (many reads per clone); both show it, locked.
const fileShapeOptions = computed(() =>
  FILE_SHAPE_OPTIONS.filter((o) => fileShapesFor(draft.form).includes(o.value)),
);

// The dropdown stays on screen for every type, so the row does not reflow when the
// input type changes.
const fileShapeShown = computed({
  get: () => (isMultiRecordForm(draft.form) ? draft.fileShape : fileShapesFor(draft.form)[0]),
  set: (v) => {
    if (isMultiRecordForm(draft.form)) draft.fileShape = v as "perFile" | "combined";
  },
});

// Closing both is how the scientist cancels out of importing altogether.
watch(
  () => draft.filePickerOpen || draft.formOpen,
  (anyOpen) => {
    if (anyOpen) return;
    // Cancelled without importing: undo the early commit so the model does not
    // keep a set the scientist backed out of.
    if (!imported) {
      app.model.data.form = saved.form;
      app.model.data.fileShape = saved.fileShape;
      app.model.data.traceFiles = saved.traceFiles;
      app.model.data.fastaHeaders = saved.fastaHeaders;
      app.model.data.tableMapping = saved.tableMapping;
      app.model.data.tableChecked = saved.tableChecked;
    }
    app.showImportDialog = false;
  },
);

const compiled = computed(() => compilePattern(draft.pattern));

// Switching the input type or file shape changes what the pattern matches: a file
// path versus a record header. The old pattern no longer fits, so it is cleared
// and the builder re-derives from the new example. This does not fire on mount, so
// a reopened dialog keeps the saved pattern.
watch([() => draft.form, () => draft.fileShape], () => {
  draft.pattern = "";
});

// A combined set commits its files as soon as they are picked, so prerun reads
// the record headers and the scientist can build the pattern against them. The
// headers come back in BlockData.fastaHeaders. Every other shape waits for Import.
watch(
  [() => isCombined.value, () => draft.files, () => draft.form],
  () => {
    if (!isCombined.value) return;
    app.model.data.form = draft.form;
    app.model.data.fileShape = "combined";
    const current = app.model.data.traceFiles ?? [];
    const changed =
      current.length !== draft.files.length || draft.files.some((f, i) => f !== current[i]);
    app.model.data.traceFiles = [...draft.files];
    // The headers belong to the previous selection. Dropping them makes Import
    // wait for prerun to read the current files, so a removed file cannot be
    // imported and an emptied selection disables Import.
    if (changed) app.model.data.fastaHeaders = [];
  },
  { immediate: true, deep: true },
);

const isTable = computed(() => isTableForm(draft.form));

// A table and its mapping commit as they are picked, for the same reason. The row check is
// marked as running here, by the pick that asks for it, so Run waits for its answer.
watch(
  [isTable, () => draft.files, () => draft.form, () => draft.tableMapping],
  () => {
    if (!isTable.value) return;
    const data = app.model.data;
    data.form = draft.form;
    data.fileShape = "table";
    data.traceFiles = [...draft.files];
    data.tableMapping = draft.tableMapping;
    const key =
      draft.files.length === 1
        ? tableCheckRequest(draft.files[0], draft.form, draft.tableMapping)?.key
        : undefined;
    if (key !== undefined && data.tableChecked?.key !== key)
      data.tableChecked = { key, verdict: "checking" };
  },
  { immediate: true },
);

const table = computed(() =>
  isTable.value && draft.files.length === 1
    ? tableState(app.model.data, app.model.outputs, app.model.outputErrors)
    : undefined,
);

// Once a newly picked table's columns are read, they set what the mapping starts from.
// Once per file, so nothing the scientist changes after that is overridden.
let formPicked = false;
watch(
  () => table.value?.columns,
  (columns) => {
    const file = draft.files[0];
    if (columns === undefined || saved.startedFor === file) return;
    saved.startedFor = file;
    const start = startMapping(draft.tableMapping, draft.form, columns);
    draft.tableMapping = start.mapping;
    if (!formPicked) draft.form = start.form;
  },
  { immediate: true },
);

function pickForm(form: InputForm | undefined) {
  if (form === undefined) return;
  formPicked = true;
  draft.form = form;
  const columns = table.value?.columns;
  if (isTableForm(form) && columns && draft.tableMapping)
    draft.tableMapping = withForm(draft.tableMapping, form, columns);
}

// A set imported by another path (a script, another window) while nothing is picked here
// replaces what this dialog would import. A table sets no pattern, which is what `app.ts`
// watches for the other forms.
watch(
  () => app.model.data.traceFiles,
  (files) => {
    if (files.length > 0 && draft.files.length === 0 && isTableForm(app.model.data.form))
      app.showImportDialog = false;
  },
);

const headers = computed(() => (isCombined.value ? (app.model.data.fastaHeaders ?? []) : []));
const headersReady = computed(() => !isCombined.value || headers.value.length > 0);

// A multi-record form shows nothing and imports nothing until its file format is
// picked. A trace is always one file per clone, so it needs no pick.
const formatChosen = computed(
  () => !isMultiRecordForm(draft.form) || draft.fileShape !== undefined,
);
const ready = computed(() => formatChosen.value && headersReady.value);

// For combined, match each record header; otherwise match each file's path.
const parsed = computed(() =>
  isCombined.value
    ? describeCombined(headers.value, compiled.value.pattern)
    : describeSelection(draft.files, compiled.value.pattern),
);
const matchedCount = computed(() => parsed.value.filter((f) => f.match).length);

const fields = computed(() =>
  compiled.value.pattern ? summarizeFields(parsed.value, compiled.value.pattern) : [],
);

// A nanopore set pools every file of a well (and chain); the wells that touches are
// listed with the other checks.
const warnings = computed(() => {
  if (!compiled.value.pattern) return [];
  const pooled = isManyReadsForm(draft.form) ? pooledFiles(parsed.value) : undefined;
  return [...checkSelection(parsed.value, compiled.value.pattern), ...(pooled ? [pooled] : [])];
});

const canImport = computed(() => {
  if (draft.name.trim() === "") return false;
  // The table is already in the model, so this is the same gate Run has. A mapping kept from
  // an earlier file says nothing until the new file's columns are read.
  if (isTable.value)
    return table.value?.columns !== undefined && tableIssues(app.model.data).length === 0;
  return compiled.value.pattern !== undefined && ready.value && matchedCount.value > 0;
});

/** What the scientist should know about the table itself, before its columns are mapped. */
const columnNotes = computed(() => {
  const columns = table.value?.columns;
  if (columns === undefined) return [];
  const notes: string[] = [];
  if ((columns.sheets ?? 1) > 1)
    notes.push(`The workbook has ${columns.sheets} sheets. Only "${columns.sheet}" is read.`);
  if (columns.repeatedHeaders.length > 0)
    notes.push(
      `These headers are used more than once, so their columns cannot be selected: ${columns.repeatedHeaders.join(", ")}.`,
    );
  if (columns.withoutHeader > 0)
    notes.push(
      columns.withoutHeader === 1
        ? "One column has values and no header, so it cannot be selected."
        : `${columns.withoutHeader} columns have values and no header, so they cannot be selected.`,
    );
  return notes;
});

function fileName(handle: ImportFileHandle): string {
  return basename(getFilePathFromHandle(handle));
}

function addFiles(handles: ImportFileHandle[]) {
  const { files, form: guess } = addToSelection(draft.files, draft.form, handles);
  // The first selection guesses the input type; a later addition keeps the form
  // the scientist set, so adding a file to an amino-acid set does not revert it
  // to nucleotide (guessForm cannot tell protein from DNA). The dropdown corrects it.
  // A table picked after a table keeps its form too, until its columns are read.
  if (guess !== undefined) {
    if (!(isTableForm(guess) && isTable.value)) draft.form = guess;
    formPicked = false;
  }
  draft.files = files;
  draft.formOpen = true;
}

function removeFiles(handles: ImportFileHandle[]) {
  const drop = new Set(handles);
  draft.files = draft.files.filter((h) => !drop.has(h));
}

function doImport() {
  // The close watcher must not roll back once the set is actually imported.
  imported = true;
  app.model.data.name = draft.name.trim();
  // A new input type starts at its own quality threshold
  if (draft.form !== saved.form || app.model.data.qualityThreshold === undefined) {
    app.model.data.qualityThreshold = defaultQualityThreshold(draft.form);
  }
  app.model.data.form = draft.form;
  // Only a FASTA or FASTQ set can be combined; a trace is one record per file and a
  // nanopore set many reads of one clone per file.
  app.model.data.fileShape = isMultiRecordForm(draft.form)
    ? draft.fileShape
    : fileShapesFor(draft.form)[0];
  app.model.data.namePattern = isTable.value ? undefined : draft.pattern;
  app.model.data.traceFiles = draft.files;
  if (!isTable.value) {
    app.model.data.tableMapping = undefined;
    app.model.data.tableChecked = undefined;
  }
  draft.formOpen = false;
  // The settings decide what the run does with the files, so they come next.
  app.showSettings = true;
}
</script>

<template>
  <PlDialogModal
    v-model="draft.formOpen"
    width="70%"
    :close-on-outside-click="false"
    data-testid="import-dialog"
  >
    <template #title>Import files</template>

    <PlRow alignCenter>
      <PlTextField
        v-model="draft.name"
        label="Dataset Name"
        data-testid="import-dataset-name"
        :clearable="() => ''"
        class="flex-grow-1"
      />
      <PlDropdown
        :model-value="draft.form"
        :options="INPUT_FORM_OPTIONS"
        :required="true"
        label="Input type"
        data-testid="import-input-type"
        :style="{ flexBasis: '260px', flexShrink: 0 }"
        @update:model-value="pickForm"
      >
        <template #tooltip>
          What kind of sequence files you are loading; all of them are read as this one type. A
          Sanger trace is a chromatogram from Sanger sequencing. FASTA holds plain sequences,
          nucleotide or amino acid. FASTQ holds reads with a quality score for each base. FASTQ,
          nanopore holds many Nanopore reads of one clone per file, which the block builds into
          consensus sequences. A table is a CSV, TSV or Excel file with one clone per row.
        </template>
      </PlDropdown>
      <PlDropdown
        v-model="fileShapeShown"
        :disabled="fileShapeOptions.length < 2"
        :options="fileShapeOptions"
        :required="true"
        label="File format"
        data-testid="import-file-format"
        :style="{ flexBasis: '220px', flexShrink: 0 }"
      >
        <template #tooltip>
          How your sequences are stored. Choose "One sequence per file" when each file holds a
          single sequence. Choose "Multi sequence file" when one file holds many sequences, each
          with its own header line. "Many reads per clone" is the only format of the nanopore type:
          each file holds many reads of one clone. "One clone per row" is the only format of a
          table.
        </template>
      </PlDropdown>
    </PlRow>

    <template v-if="isTable">
      <PlAlert v-if="draft.files.length > 1" type="error" label="Select one table">
        A run reads a single file. Selected: {{ draft.files.map(fileName).join(", ") }}.
      </PlAlert>
      <template v-else-if="draft.files.length === 1">
        <div class="table-file" data-testid="table-file">
          {{ fileName(draft.files[0]) }}
          <template v-if="table?.columns">
            ({{ table.columns.rows }} rows, {{ table.columns.headers.length }} columns to select
            from)
          </template>
        </div>
        <PlAlert v-if="columnNotes.length" type="info">
          <div v-for="note in columnNotes" :key="note">{{ note }}</div>
        </PlAlert>
        <TableMappingForm
          v-if="table?.columns && draft.tableMapping"
          v-model="draft.tableMapping"
          :form="draft.form"
          :columns="table.columns"
          :sheet-properties="app.model.data.properties.map((p) => p.name)"
        />
        <div v-if="table?.waiting" class="loader">
          <PlProgressCell
            stage="running"
            :step="table.waiting === 'columns' ? 'Reading the columns…' : 'Checking the rows…'"
          />
        </div>
        <TableNotices v-if="table" :notices="table.notices" />
      </template>
    </template>

    <!-- One group, so its parts sit closer than the dialog's own gap between sections. -->
    <div v-else class="pattern">
      <PlTextField
        v-model="draft.pattern"
        label="Pattern"
        data-testid="import-pattern"
        :placeholder="example"
        :error="compiled.error"
        clearable
      >
        <template #append>
          <PatternHelp />
        </template>
      </PlTextField>

      <PatternBuilder v-if="ready" v-model="draft.pattern" :files="parsed" />

      <!-- PlProgressCell is height:100% with an absolute body, so it needs a sized parent. -->
      <div v-if="isCombined && !headersReady" class="loader">
        <PlProgressCell stage="running" step="Reading record headers…" />
      </div>

      <FieldValues v-if="ready && matchedCount > 0" :fields="fields" />

      <ul v-if="ready && warnings.length" class="warnings" data-testid="pattern-warnings">
        <li v-for="w in warnings" :key="w">{{ w }}</li>
      </ul>
    </div>

    <ParsedFilesList
      v-if="!isTable"
      :items="parsed"
      :unit="isCombined ? 'header' : 'file'"
      :pooled="isManyReadsForm(draft.form)"
      @remove="removeFiles"
    />

    <PlBtnSecondary
      data-testid="import-add-more-files"
      @click="() => (draft.filePickerOpen = true)"
    >
      {{ isTable ? "Select another table" : "+ add more files" }}
    </PlBtnSecondary>

    <template #actions>
      <PlBtnPrimary :disabled="!canImport" data-testid="import-submit" @click="doImport">
        Import
      </PlBtnPrimary>
      <PlBtnGhost data-testid="import-cancel" @click.stop="() => (draft.formOpen = false)">
        Cancel
      </PlBtnGhost>
    </template>
  </PlDialogModal>

  <PlFileDialog
    v-model="draft.filePickerOpen"
    :multi="true"
    :allow-folders="true"
    :extensions="ALL_EXTENSIONS"
    title="Select files to import"
    @import:files="(e) => addFiles(e.files)"
  />
</template>

<style scoped>
.pattern {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.warnings {
  margin: 0;
  padding-left: 18px;
  font-size: 14px;
  color: var(--warn-01, #b36b00);
}

.loader {
  flex-shrink: 0;
  height: 40px;
}

.table-file {
  font-weight: 600;
}
</style>
