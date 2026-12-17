<script setup lang="ts">
import { PlAlert } from "@platforma-sdk/ui-vue";
import type { Notice } from "./table_form";

defineProps<{ notices: Notice[] }>();
</script>

<template>
  <PlAlert
    v-for="notice in notices"
    :key="notice.label"
    :type="notice.type"
    :label="notice.label"
    data-testid="table-notice"
  >
    <div v-for="line in notice.lines" :key="line">{{ line }}</div>
  </PlAlert>
</template>
