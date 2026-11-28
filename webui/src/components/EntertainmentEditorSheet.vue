<script setup>
import { reactive, ref } from 'vue'
import Sheet from './Sheet.vue'
import FieldInput from './base/FieldInput.vue'
import Checkbox from './base/Checkbox.vue'
import AppButton from './base/AppButton.vue'
import DragBar from './base/DragBar.vue'
import { identifyLamp } from '../store/index.js'
import { useI18n } from '../composables/useI18n.js'

const props = defineProps({
  isNew: { type: Boolean, default: false },
  initialName: { type: String, default: '' },
  lamps: { type: Array, required: true }, // [{ service, device, name, x, z, width }], x null = not in the area
})
const emit = defineEmits(['save', 'cancel', 'delete'])

const { t } = useI18n()

const name = ref(props.initialName || 'Lumen')
// x is -1 (left edge of the screen) .. +1 (right edge); the slider works in 0..100.
const rows = reactive(props.lamps.map((l) => ({ ...l, selected: l.x !== null, pct: Math.round(((l.x ?? 0) + 1) * 50) })))

// Height is the area's own z (-1 floor .. +1 ceiling), which the official app
// sees too; the thresholds match sync.channel_regions. A z left by the
// official app is kept as is unless a chip is clicked.
const HEIGHTS = [
  { key: 'ent_top', z: 1 },
  { key: 'ent_full_height', z: 0 },
  { key: 'ent_bottom', z: -1 },
]
const WIDTHS = [
  { key: 'ent_narrow', value: 'narrow' },
  { key: 'ent_normal', value: 'normal' },
  { key: 'ent_full_width', value: 'full' },
]

function heightOf(z) {
  return z > 1 / 3 ? 1 : z < -1 / 3 ? -1 : 0
}

function save() {
  const members = rows
    .filter((r) => r.selected)
    .map((r) => ({ service: r.service, x: r.pct / 50 - 1, z: r.z, width: r.width }))
  emit('save', { name: name.value.trim() || 'Lumen', members })
}
</script>

<template>
  <Sheet @close="emit('cancel')">
    <div class="title">{{ isNew ? t('ent_new_title') : t('edit_group_title_fmt', { name: initialName }) }}</div>
    <div class="hint">{{ t('ent_hint') }}</div>

    <div class="field-block">
      <label class="field-label">{{ t('name') }}</label>
      <FieldInput v-model="name" :placeholder="t('name')" />
    </div>

    <div class="field-block">
      <div class="field-label lamps-head">
        <span>{{ t('ent_lamps_label') }}</span>
        <span class="ends">{{ t('ent_left') }} &larr;&rarr; {{ t('ent_right') }}</span>
      </div>
      <div class="member-list">
        <div v-for="r in rows" :key="r.service" class="member-row" :class="{ selected: r.selected }" @click="r.selected = !r.selected">
          <div class="line">
            <Checkbox :model-value="r.selected" @click.stop @update:model-value="r.selected = $event" />
            <span class="member-name">{{ r.name }}</span>
            <!-- A position, not an amount: a knob on the track rather than a fill. -->
            <div v-if="r.selected" class="position" :class="{ unused: r.width === 'full' }" @click.stop>
              <DragBar v-model="r.pct" fill="transparent" height="8px" radius="4px" />
              <span class="knob" :style="{ left: r.pct + '%' }" />
            </div>
            <button type="button" class="chip identify" :title="t('ent_identify_tt')" @click.stop="identifyLamp(r.device)">
              {{ t('ent_identify') }}
            </button>
          </div>
          <div v-if="r.selected" class="line options" @click.stop>
            <div class="chips" :title="t('ent_height_tt')">
              <span class="opt-label">{{ t('ent_height_label') }}</span>
              <button
                v-for="h in HEIGHTS"
                :key="h.key"
                type="button"
                class="chip"
                :class="{ on: heightOf(r.z) === h.z }"
                @click="r.z = h.z"
              >
                {{ t(h.key) }}
              </button>
            </div>
            <div class="chips" :title="t('ent_width_tt')">
              <span class="opt-label">{{ t('ent_width_label') }}</span>
              <button
                v-for="w in WIDTHS"
                :key="w.key"
                type="button"
                class="chip"
                :class="{ on: r.width === w.value }"
                @click="r.width = w.value"
              >
                {{ t(w.key) }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="footer">
      <AppButton v-if="!isNew" variant="danger" @click="emit('delete')">{{ t('delete_btn') }}</AppButton>
      <div class="spacer" />
      <AppButton variant="pill" @click="emit('cancel')">{{ t('cancel') }}</AppButton>
      <AppButton variant="accent" @click="save">{{ t('save') }}</AppButton>
    </div>
  </Sheet>
</template>

<style scoped>
.title {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink);
}
.hint {
  font-size: 11px;
  color: var(--ink-4);
  text-wrap: pretty;
}
.field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field-label {
  font-family: var(--font-ui);
  font-size: 10px;
  letter-spacing: 0.12em;
  color: var(--ink-4);
}
.lamps-head {
  display: flex;
  justify-content: space-between;
}
.member-list {
  max-height: 280px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.member-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--row-off);
  cursor: pointer;
}
.line {
  display: flex;
  align-items: center;
  gap: 10px;
}
.options {
  padding-left: 28px;
  flex-wrap: wrap;
  gap: 6px 16px;
  cursor: default;
}
.chips {
  display: flex;
  align-items: center;
  gap: 4px;
}
.opt-label {
  font-size: 12px;
  color: var(--ink-3);
  margin-right: 4px;
}
.chip {
  padding: 4px 9px;
  border-radius: 6px;
  font-size: 12px;
  background: var(--inset);
  color: var(--ink-3);
  border: none;
  cursor: pointer;
  white-space: nowrap;
}
.chip.on {
  background: var(--accent);
  color: var(--on-accent);
}
.identify {
  flex: none;
}
.position.unused {
  opacity: 0.35;
}
.member-row.selected {
  background: var(--pill);
}
.member-name {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.position {
  flex: 0 0 45%;
  position: relative;
  margin: 0 7px;
  cursor: default;
}
.knob {
  position: absolute;
  top: 50%;
  width: 14px;
  height: 14px;
  border-radius: 7px;
  background: var(--accent);
  transform: translate(-50%, -50%);
  pointer-events: none;
}
.footer {
  display: flex;
  align-items: center;
  gap: 8px;
}
.spacer {
  flex: 1;
}
</style>
