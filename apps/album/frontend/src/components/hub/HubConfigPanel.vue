<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  hideJav?: boolean;
}>();

const { showToast } = useToast();

const loading = ref(false);
const saving = ref(false);
const cfg = ref<any>(null);
const probeResults = ref<Record<string, { ok: boolean; latency: number; msg: string }>>({});
const probingKey = ref<string | null>(null);

const indexerEntries = computed(() => {
  const idxs = cfg.value?.indexers || {};
  return Object.entries(idxs).filter(([key]) => !props.hideJav || key !== 'sukebei') as [string, any][];
});

async function loadConfig() {
  loading.value = true;
  try {
    const res = await api.hubConfigGet();
    if (res.success && res.config) {
      cfg.value = res.config;
    }
  } catch (err: any) {
    showToast('加载中枢配置失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

async function testIndexer(key: string, item: any) {
  probingKey.value = key;
  try {
    const res = await api.hubConfigTest({
      indexer: key,
      url: item.url || '',
      proxy: cfg.value?.search?.proxy || '',
      api_key: item.api_key || '',
    });
    probeResults.value = {
      ...probeResults.value,
      [key]: { ok: Boolean(res.reachable), latency: res.latency || 0, msg: res.msg || '' },
    };
    showToast(`${key}: ${res.msg} (${res.latency || 0}ms)`, res.reachable ? 'ok' : 'warn');
  } catch (err: any) {
    showToast('连通测试失败: ' + err.message, 'error');
  } finally {
    probingKey.value = null;
  }
}

async function saveConfig() {
  if (!cfg.value) return;
  saving.value = true;
  try {
    const res = await api.hubConfigSave({ config: cfg.value });
    if (!res.success) throw new Error(res.error || '保存失败');
    cfg.value = res.config;
    showToast('8090 检索站点、代理及 qBittorrent 配置已保存生效', 'ok');
  } catch (err: any) {
    showToast('保存配置失败: ' + err.message, 'error');
  } finally {
    saving.value = false;
  }
}

onMounted(loadConfig);
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 8px;">
      <div>
        <strong style="color: var(--ui-text-bright);">⚙️ 磁力检索源 · 网络代理 · qBittorrent 配置</strong>
        <div class="meta">开关多源索引站点、修改镜像 URL、实时测试延迟、接入 Jackett / Prowlarr 或配置 qBittorrent 推送目标</div>
      </div>
      <div style="display: flex; gap: 8px;">
        <button class="btn-sm" :disabled="loading" @click="loadConfig">🔄 重新读取</button>
        <button class="primary btn-sm" :disabled="saving || !cfg" @click="saveConfig">
          {{ saving ? '保存中...' : '💾 保存中枢配置' }}
        </button>
      </div>
    </div>

    <div v-if="!cfg" class="sentinel" style="padding: 24px; text-align: center; color: var(--muted);">
      {{ loading ? '正在加载 8090 中枢配置...' : '未能连接 8090 Media Hub 配置接口' }}
    </div>

    <template v-else>
      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
        <strong style="font-size: 13px; color: var(--ui-text-strong);">📡 检索站点与聚合器 ({{ indexerEntries.length }})</strong>
        <div
          v-for="[key, item] in indexerEntries"
          :key="key"
          class="row-card"
          style="flex-direction: column; align-items: stretch; gap: 8px; background: var(--surface2);"
        >
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px;">
            <div>
              <strong style="color: var(--ui-text-bright); font-size: 13px;">{{ item.name || key }}</strong>
              <span
                v-if="probeResults[key]"
                class="tag"
                style="margin-left: 8px;"
                :style="probeResults[key].ok ? 'color: #34d399; border-color: #34d399;' : 'color: #f87171; border-color: #f87171;'"
              >
                {{ probeResults[key].ok ? `🟢 ${probeResults[key].latency}ms` : `🔴 ${probeResults[key].msg}` }}
              </span>
              <div class="meta">{{ item.description }}</div>
            </div>
            <label class="chk-lbl">
              <input v-model="item.enabled" type="checkbox" />
              <span>启用</span>
            </label>
          </div>
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <input v-model="item.url" type="text" placeholder="站点 API / RSS 地址" style="flex: 1; min-width: 220px;" />
            <input
              v-if="key === 'torznab'"
              v-model="item.api_key"
              type="text"
              placeholder="Torznab API Key"
              style="min-width: 180px;"
            />
            <button class="btn-sm" :disabled="probingKey === key" @click="testIndexer(key, item)">
              {{ probingKey === key ? '测试中...' : '⚡ 测试连通' }}
            </button>
          </div>
        </div>
      </div>

      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
        <strong style="font-size: 13px; color: var(--ui-text-strong);">🌐 全局检索参数</strong>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px;">
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>HTTP / SOCKS 代理 (可选)</span>
            <input v-model="cfg.search.proxy" type="text" placeholder="http://127.0.0.1:7897 (留空直连)" />
          </label>
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>请求超时 (秒)</span>
            <input v-model.number="cfg.search.timeout" type="number" min="3" max="60" />
          </label>
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>默认最低做种数</span>
            <input v-model.number="cfg.search.min_seeders" type="number" min="0" max="50" />
          </label>
        </div>
      </div>

      <div v-if="cfg.qbittorrent" class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
        <strong style="font-size: 13px; color: var(--ui-text-strong);">📤 qBittorrent WebUI 推送参数</strong>
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px;">
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>WebUI 地址</span>
            <input v-model="cfg.qbittorrent.host" type="text" placeholder="http://127.0.0.1:8080" />
          </label>
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>用户名</span>
            <input v-model="cfg.qbittorrent.username" type="text" />
          </label>
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>密码</span>
            <input v-model="cfg.qbittorrent.password" type="password" />
          </label>
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>默认分类标签</span>
            <input v-model="cfg.qbittorrent.category" type="text" placeholder="Movie" />
          </label>
        </div>
      </div>
    </template>
  </div>
</template>
