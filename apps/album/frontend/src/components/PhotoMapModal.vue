<script setup lang="ts">
import { computed, ref } from 'vue';
import type { LocationItem } from '../types';

const props = defineProps<{
  visible: boolean;
  locations: LocationItem[];
  activeCity: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'select-city', city: string): void;
}>();

const viewRegion = ref<'china' | 'world'>('china');

// Fallback coordinate table for major China & global cities when raw EXIF lat/lon is absent
const CITY_COORDS: Record<string, [number, number]> = {
  北京: [39.9, 116.4], 北京市: [39.9, 116.4],
  上海: [31.23, 121.47], 上海市: [31.23, 121.47],
  广州: [23.13, 113.26], 广州市: [23.13, 113.26],
  深圳: [22.54, 114.06], 深圳市: [22.54, 114.06],
  杭州: [30.27, 120.15], 杭州市: [30.27, 120.15],
  成都: [30.57, 104.07], 成都市: [30.57, 104.07],
  重庆: [29.56, 106.55], 重庆市: [29.56, 106.55],
  南京: [32.06, 118.8], 南京市: [32.06, 118.8],
  武汉: [30.59, 114.31], 武汉市: [30.59, 114.31],
  西安: [34.34, 108.94], 西安市: [34.34, 108.94],
  苏州: [31.3, 120.59], 苏州市: [31.3, 120.59],
  天津: [39.08, 117.2], 天津市: [39.08, 117.2],
  青岛: [36.07, 120.38], 青岛市: [36.07, 120.38],
  厦门: [24.48, 118.09], 厦门市: [24.48, 118.09],
  长沙: [28.23, 112.94], 长沙市: [28.23, 112.94],
  昆明: [24.88, 102.83], 昆明市: [24.88, 102.83],
  丽江: [26.86, 100.23], 大理: [25.6, 100.27],
  三亚: [18.25, 109.51], 海口: [20.04, 110.2],
  拉萨: [29.65, 91.17], 乌鲁木齐: [43.83, 87.62],
  哈尔滨: [45.8, 126.53], 沈阳: [41.8, 123.43], 大连: [38.91, 121.61],
  郑州: [34.75, 113.62], 济南: [36.65, 117.12], 合肥: [31.82, 117.23],
  福州: [26.07, 119.3], 南宁: [22.82, 108.37], 贵阳: [26.65, 106.63],
  香港: [22.32, 114.17], 澳门: [22.2, 113.55], 台北: [25.03, 121.57],
  东京: [35.68, 139.69], Tokyo: [35.68, 139.69], 大阪: [34.69, 135.5], 京都: [35.01, 135.77],
  首尔: [37.57, 126.98], Seoul: [37.57, 126.98], 新加坡: [1.35, 103.82], 曼谷: [13.76, 100.5],
  巴黎: [48.86, 2.35], 伦敦: [51.51, -0.13], 纽约: [40.71, -74.01], 洛杉矶: [34.05, -118.24],
  悉尼: [-33.87, 151.21], 温哥华: [49.28, -123.12],
};

function resolveCoords(loc: LocationItem): [number, number] | null {
  if (typeof loc.lat === 'number' && typeof loc.lon === 'number' && (loc.lat !== 0 || loc.lon !== 0)) {
    return [loc.lat, loc.lon];
  }
  const c = (loc.city || '').trim();
  if (CITY_COORDS[c]) return CITY_COORDS[c];
  const bare = c.replace(/[市区县]$/, '');
  if (CITY_COORDS[bare]) return CITY_COORDS[bare];
  return null;
}

const plottedPins = computed(() => {
  const maxCnt = Math.max(1, ...props.locations.map((l) => l.count || 1));
  const out: Array<{ loc: LocationItem; x: number; y: number; r: number; lat: number; lon: number }> = [];
  for (const loc of props.locations) {
    const coords = resolveCoords(loc);
    if (!coords) continue;
    const [lat, lon] = coords;
    let x = 0;
    let y = 0;
    if (viewRegion.value === 'china') {
      // Bounds: lon [72, 136], lat [16, 55] -> SVG 800x460
      if (lon < 70 || lon > 142 || lat < 14 || lat > 56) continue;
      x = ((lon - 72) / (136 - 72)) * 740 + 30;
      y = ((55 - lat) / (55 - 16)) * 400 + 30;
    } else {
      // World equirectangular: lon [-180, 180], lat [-60, 80] -> SVG 800x460
      x = ((lon + 180) / 360) * 760 + 20;
      y = ((80 - lat) / 140) * 400 + 30;
    }
    const r = 6 + Math.round((Math.log(loc.count + 1) / Math.log(maxCnt + 1)) * 14);
    out.push({ loc, x, y, r, lat, lon });
  }
  return out;
});

const totalLocatedPhotos = computed(() =>
  props.locations.reduce((acc, l) => acc + (l.count || 0), 0)
);
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box pm-box">
      <div class="pm-head">
        <div>
          <h3 style="margin: 0;">🗺️ 照片足迹地图</h3>
          <span class="pm-sub">共 {{ locations.length }} 个足迹地点 · {{ totalLocatedPhotos }} 张含定位照片（点击城市光点即可筛选）</span>
        </div>
        <div class="pm-head-right">
          <button class="btn-sm" :class="{ primary: viewRegion === 'china' }" @click="viewRegion = 'china'">🇨🇳 中国视图</button>
          <button class="btn-sm" :class="{ primary: viewRegion === 'world' }" @click="viewRegion = 'world'">🌍 全球视图</button>
          <button class="btn-sm" @click="emit('close')">✕</button>
        </div>
      </div>

      <!-- Offline Dark-Mode Coordinate Footprint Canvas -->
      <div class="pm-svg-wrap">
        <svg viewBox="0 0 800 460" class="pm-svg" role="img" aria-label="照片地理足迹分布图">
          <defs>
            <radialGradient id="pmGlow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.95" />
              <stop offset="55%" stop-color="#2563eb" stop-opacity="0.45" />
              <stop offset="100%" stop-color="#2563eb" stop-opacity="0" />
            </radialGradient>
          </defs>
          <!-- Coordinate graticule -->
          <g stroke="rgba(148, 163, 184, 0.12)" stroke-width="1">
            <line v-for="gx in [120, 240, 360, 480, 600, 720]" :key="`x${gx}`" :x1="gx" y1="20" :x2="gx" y2="440" />
            <line v-for="gy in [80, 160, 240, 320, 400]" :key="`y${gy}`" x1="20" :y1="gy" x2="780" :y2="gy" />
          </g>
          <text x="26" y="38" fill="rgba(148,163,184,0.45)" font-size="11">
            {{ viewRegion === 'china' ? '北纬 55°N · 东经 72°E ~ 136°E' : '全球经纬度坐标投影（离线模式）' }}
          </text>

          <!-- Flight/travel connecting arcs between top cities -->
          <g v-if="plottedPins.length > 1" stroke="rgba(56, 189, 248, 0.2)" stroke-width="1.2" fill="none" stroke-dasharray="4 4">
            <line
              v-for="(pin, idx) in plottedPins.slice(1, 14)"
              :key="`arc-${pin.loc.city}-${idx}`"
              :x1="plottedPins[0].x"
              :y1="plottedPins[0].y"
              :x2="pin.x"
              :y2="pin.y"
            />
          </g>

          <!-- City glowing markers -->
          <g
            v-for="pin in plottedPins"
            :key="pin.loc.city"
            class="pm-pin"
            @click="emit('select-city', pin.loc.city)"
          >
            <circle :cx="pin.x" :cy="pin.y" :r="pin.r * 1.9" fill="url(#pmGlow)" />
            <circle
              :cx="pin.x"
              :cy="pin.y"
              :r="Math.max(4, pin.r * 0.55)"
              :fill="activeCity === pin.loc.city ? '#fbbf24' : '#38bdf8'"
              stroke="#fff"
              stroke-width="1.5"
            />
            <text
              :x="pin.x"
              :y="pin.y - Math.max(8, pin.r * 0.75)"
              text-anchor="middle"
              fill="#f8fafc"
              font-size="11.5"
              font-weight="600"
            >
              {{ pin.loc.city }} ({{ pin.loc.count }})
            </text>
          </g>
        </svg>
        <div v-if="!plottedPins.length" class="pm-overlay-empty">
          当前视图区域内暂无可定位坐标，请切换「全球视图」或点击下方城市列表筛选
        </div>
      </div>

      <!-- Clickable city pills list -->
      <div class="pm-city-chips">
        <button
          class="pm-city-chip"
          :class="{ active: activeCity === '' }"
          @click="emit('select-city', '')"
        >
          全部地点
        </button>
        <button
          v-for="loc in locations"
          :key="loc.city"
          class="pm-city-chip"
          :class="{ active: activeCity === loc.city }"
          @click="emit('select-city', loc.city)"
        >
          📍 {{ loc.city }} ({{ loc.count }})
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pm-box {
  max-width: 920px;
  width: 94vw;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pm-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.pm-sub {
  font-size: 12px;
  color: var(--muted);
}

.pm-head-right {
  display: flex;
  gap: 6px;
}

.pm-svg-wrap {
  position: relative;
  border-radius: 12px;
  overflow: hidden;
  background: radial-gradient(circle at 50% 45%, #111d36 0%, #070c18 100%);
  border: 1px solid rgba(56, 189, 248, 0.22);
}

.pm-svg {
  width: 100%;
  height: auto;
  display: block;
}

.pm-pin {
  cursor: pointer;
}

.pm-pin:hover circle:nth-child(2) {
  fill: #fbbf24;
}

.pm-overlay-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--muted);
  font-size: 13px;
  pointer-events: none;
}

.pm-city-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  max-height: 150px;
  overflow-y: auto;
}

.pm-city-chip {
  padding: 5px 10px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.22);
  background: rgba(15, 23, 42, 0.72);
  color: #e2e8f0;
  font-size: 12px;
}

.pm-city-chip.active {
  background: rgba(37, 99, 235, 0.85);
  border-color: rgba(96, 165, 250, 0.65);
  color: #fff;
}
</style>
