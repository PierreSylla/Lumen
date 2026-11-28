<script setup>
import { computed } from 'vue'
import Icon from './icons/Icon.vue'
import ToggleSwitch from './base/ToggleSwitch.vue'
import DragBar from './base/DragBar.vue'
import { useTheme } from '../composables/useTheme.js'
import { dimmed, glyphColor, readoutColor, isLit } from '../lib/colors.js'
import { lampKind } from '../lib/lampKind.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  lamp: { type: Object, required: true }, // { id, name, archetype, on, bri, color, reachable }
})
const emit = defineEmits(['click-name', 'update:bri', 'update:on'])

const { theme } = useTheme()

const ROW_ALPHA = { dark: 0.13, light: 0.22 }
const ROW_BASE = { dark: '#191c22', light: '#ffffff' }
const READOUT_HI = '#26282c'
const READOUT_LO = '#dfe3ea'

const lit = computed(() => isLit(props.lamp))
const unreachable = computed(() => props.lamp.reachable === false)

function onClickName() {
  if (!unreachable.value) emit('click-name', props.lamp)
}

const rowBg = computed(() => {
  if (!lit.value) return 'var(--row-off)'
  const alpha = ROW_ALPHA[theme.value]
  const [r, g, b] = hexToRgbNums(props.lamp.color)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
})

function hexToRgbNums(hex) {
  const n = parseInt(hex.replace('#', ''), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

const glyphHex = computed(() =>
  lit.value ? glyphColor(props.lamp.color, props.lamp.bri, theme.value) : 'var(--ink-4)',
)

const readoutHex = computed(() => {
  if (!lit.value) return 'var(--readout-off)'
  return readoutColor(props.lamp.color, ROW_ALPHA[theme.value], ROW_BASE[theme.value], READOUT_HI, READOUT_LO)
})

const sliderFill = computed(() => dimmed(props.lamp.color, props.lamp.bri))
</script>

<template>
  <div class="lamp-row" :class="{ unreachable }" :style="{ background: rowBg }">
    <div class="name-zone" @click="onClickName">
      <Icon :name="lampKind(lamp.archetype)" :size="22" :style="{ color: glyphHex }" />
      <span class="name">{{ lamp.name }}</span>
    </div>
    <!-- Commands to an unreachable lamp are accepted by the bridge and then
         lost, so it gets no controls at all rather than ones that lie. -->
    <span v-if="unreachable" class="unreachable-tag">{{ t('unreachable_label') }}</span>
    <template v-else>
      <DragBar
        class="slider"
        :model-value="lamp.bri"
        :fill="sliderFill"
        height="18px"
        radius="9px"
        @update:model-value="emit('update:bri', $event)"
      />
      <span class="readout" :style="{ color: readoutHex }">{{ lamp.on ? `${lamp.bri}%` : t('state_off') }}</span>
      <ToggleSwitch
        :model-value="lamp.on"
        :width="38"
        :height="21"
        :knob="15"
        @update:model-value="emit('update:on', $event)"
      />
    </template>
  </div>
</template>

<style scoped>
.lamp-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 9px;
  border-radius: 10px;
}
.name-zone {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
}
.name {
  font-weight: 500;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.slider {
  width: 100px;
  flex: 0 0 100px;
}
.readout {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  width: 30px;
  text-align: right;
  flex: none;
}
.unreachable .name-zone {
  cursor: default;
}
.unreachable .name {
  color: var(--ink-4);
}
.unreachable-tag {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  letter-spacing: 0.06em;
  color: var(--ink-4);
  flex: none;
  padding-right: 4px;
}
</style>
