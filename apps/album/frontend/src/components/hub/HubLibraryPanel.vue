<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';
import HubLibraryHealthCard from './HubLibraryHealthCard.vue';
import HubLibrarySafetyCard from './HubLibrarySafetyCard.vue';

const props = defineProps<{ hideJav?: boolean }>();

const { showToast } = useToast();

const busy = ref('');
const taskNote = ref('');
const libraries = ref<any[]>([]);
const selected = ref('');
const audit = ref<any | null>(null);
const plan = ref<any | null>(null);
const applyReport = ref<any | null>(null);
const verifyReport = ref<any | null>(null);
const scrapeReport = ref<any | null>(null);
const healthReport = ref<any | null>(null);
const quarantineBytes = ref(0);
const backups = ref<any[]>([]);
const recentPlans = ref<any[]>([]);

const cfg = ref<any>({
  enabled: false,
  interval_seconds: 300,
  settle_seconds: 180,
  inboxes: [],
  default_jav_library_id: '',
  default_movie_library_id: '',
  default_series_library_id: '',
  default_anime_library_id: '',
});
const inboxText = ref('');

const visibleLibraries = computed(() =>
  libraries.value.filter((lib) => !props.hideJav || String(lib.category || '').toLowerCase() !== 'jav'),
);

const planCounts = computed(() => plan.value?.counts || {});
const visibleActions = computed(() => (plan.value?.actions || []).slice(0, 200));

const opLabel: Record<string, string> = {
  move: '➡️ 移动',
  rename: '✏️ 改名',
  adopt: '🖼️ 补齐',
  ingest: '✨ 识别入库',
  quarantine: '📦 隔离',
  hold: '⏸️ 待定',
  skip: '⏭️ 跳过',
};

function shortPath(p: string): string {
  const s = String(p || '');
  return s.length > 78 ? `…${s.slice(-77)}` : s;
}

async function loadStatus() {
  busy.value = 'status';
  try {
    const res = await api.libraryStatus();
    libraries.value = res.libraries || [];
    cfg.value = { ...cfg.value, ...(res.config || {}) };
    quarantineBytes.value = Number(res.quarantine_bytes || 0);
    backups.value = res.backups || [];
    recentPlans.value = res.recent_plans || [];
    inboxText.value = (cfg.value.inboxes || [])
      .map((i: any) => `${i.path}|${i.library_id || ''}|${i.rule || 'auto'}`)
      .join('\n');
    if (!selected.value && libraries.value.length) {
      const jav = libraries.value.find((l) => String(l.category || '').toLowerCase() === 'jav');
      selected.value = (jav || libraries.value[0]).library_id;
    }
  } catch (err: any) {
    showToast('读取整理配置失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function runAudit() {
  if (!selected.value) return;
  busy.value = 'audit';
  plan.value = null;
  applyReport.value = null;
  try {
    audit.value = await api.libraryAudit(selected.value);
    showToast(`审计完成：${audit.value.videos} 个视频 / ${audit.value.codes} 个番号`, 'ok');
  } catch (err: any) {
    showToast('审计失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function runPlan(mode: 'reconcile' | 'inbox') {
  if (!selected.value) return;
  busy.value = 'plan';
  applyReport.value = null;
  try {
    plan.value = await api.libraryPlan(mode, selected.value);
    const c = plan.value.counts || {};
    showToast(`计划 ${plan.value.plan_id}：移动 ${c.move || 0} · 隔离 ${c.quarantine || 0} · 待定 ${c.hold || 0}`, 'ok');
  } catch (err: any) {
    showToast('生成计划失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function pollTask(taskId: string): Promise<any> {
  for (let i = 0; i < 600; i += 1) {
    const { task } = await api.getTask(taskId);
    const stepText = task?.current_step || task?.step;
    if (stepText) {
      const prog = task.total > 0 ? ` (${task.processed || 0}/${task.total})` : '';
      taskNote.value = `${stepText}${prog}`;
    }
    if (task?.status === 'done' || task?.status === 'succeeded') return task.result || {};
    if (task?.status === 'error' || task?.status === 'failed' || task?.status === 'cancelled') {
      throw new Error(task.error_msg || `后台任务状态：${task.status}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 900));
  }
  throw new Error('后台任务轮询超时，请在系统任务中心查看进度');
}

async function runApply() {
  if (!plan.value?.plan_id) return;
  busy.value = 'apply';
  taskNote.value = '正在提交后台整理任务…';
  try {
    const res = await api.libraryApply(plan.value.plan_id, true);
    applyReport.value = res?.async && res.task?.task_id ? await pollTask(res.task.task_id) : res;
    const r = applyReport.value;
    showToast(`执行完成：移动 ${r.moved} · 改名 ${r.renamed} · 隔离 ${r.quarantined} · 失败 ${r.failed?.length || 0}`, 'ok');
    plan.value = null;
    audit.value = null;
    await loadStatus();
  } catch (err: any) {
    showToast('执行失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
    taskNote.value = '';
  }
}

async function runVerify() {
  if (!selected.value) return;
  busy.value = 'verify';
  try {
    verifyReport.value = await api.libraryVerify(selected.value);
    const r = verifyReport.value;
    showToast(`校验：库 ${r.db_rows} 行 / 盘 ${r.disk_codes} 番号 · 丢失 ${r.missing_primary?.length || 0}`, 'ok');
  } catch (err: any) {
    showToast('校验失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function runScrape() {
  if (!selected.value) return;
  busy.value = 'scrape';
  taskNote.value = '正在提交后台补刮削任务…';
  try {
    const res = await api.libraryScrape(selected.value, 40, true);
    scrapeReport.value = res?.async && res.task?.task_id ? await pollTask(res.task.task_id) : res;
    showToast(`补图完成：成功 ${scrapeReport.value.ok} · 失败 ${scrapeReport.value.failed?.length || 0}`, 'ok');
  } catch (err: any) {
    showToast('刮削失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
    taskNote.value = '';
  }
}

async function runHealth(allLibraries = false) {
  busy.value = 'health';
  try {
    healthReport.value = await api.libraryHealth(allLibraries ? '' : selected.value);
    const r = healthReport.value;
    showToast(
      `体检完成：错配 NFO ${r.mismatched_nfo?.length || 0} · 重复组 ${r.duplicate_groups?.length || 0} · 缺海报 ${r.missing_poster_count || 0}`,
      'ok',
    );
  } catch (err: any) {
    showToast('体检失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function saveConfig() {
  busy.value = 'save';
  try {
    const inboxes = inboxText.value
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        const [path, libraryId, rule] = line.split('|').map((x) => (x || '').trim());
        return { path, library_id: libraryId || '', rule: rule || 'auto' };
      });
    const res = await api.librarySaveConfig({
      ...cfg.value,
      inboxes,
      default_jav_library_id: cfg.value.default_jav_library_id || selected.value,
    });
    cfg.value = res.config;
    showToast('配置已保存', 'ok');
  } catch (err: any) {
    showToast('保存失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

onMounted(loadStatus);
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 10px;">
      <div>
        <strong style="color: var(--ui-text-bright); font-size: 14px;">📚 媒体库目录整理 · 分步执行</strong>
        <div class="meta">
          审计 → 计划 → 执行 → 校验 各自独立；存量修正永远手动，收件箱只追加新文件。
          半截文件（.aria2 / .part / 未静置）一律不移动。
        </div>
      </div>
      <button class="btn-sm" :disabled="!!busy" @click="loadStatus">🔄 刷新状态</button>
    </div>

    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center;">
        <select v-model="selected" style="min-width: 220px;">
          <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
            {{ lib.label }}（{{ lib.category }}）· {{ lib.root_path }}
          </option>
        </select>
        <button class="btn-sm" :disabled="!!busy" @click="runAudit">👁️ 审计</button>
        <button class="primary btn-sm" :disabled="!!busy" @click="runPlan('reconcile')">🗂️ 生成整理计划</button>
        <button class="btn-sm" :disabled="!!busy" @click="runPlan('inbox')">📥 生成收件箱计划</button>
        <button class="primary btn-sm" :disabled="!!busy || !plan" @click="runApply">🚀 执行计划</button>
        <button class="btn-sm" :disabled="!!busy" @click="runVerify">✅ 校验一致性</button>
        <button class="btn-sm" :disabled="!!busy" @click="runScrape">🎨 补海报/NFO</button>
        <button class="btn-sm" :disabled="!!busy" @click="runHealth(false)">🩺 本库体检</button>
        <button class="btn-sm" :disabled="!!busy" @click="runHealth(true)">🩺 全库体检</button>
      </div>
      <div v-if="busy" class="meta">⏳ 正在执行：{{ taskNote || busy }} …</div>
    </div>

    <div v-if="audit" class="row-card" style="flex-direction: column; align-items: stretch; gap: 6px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">👁️ 审计结果</strong>
      <div class="meta">
        视频 <b>{{ audit.videos }}</b> · 番号 <b>{{ audit.codes }}</b> · 图 <b>{{ audit.images }}</b> · nfo <b>{{ audit.nfos }}</b>
        · 不合规 <b>{{ audit.nonstandard?.length || 0 }}</b> · 广告 <b>{{ audit.ads?.length || 0 }}</b>
        · 孤儿附属 <b>{{ audit.orphan_assets?.length || 0 }}</b> · 无法识别 <b>{{ audit.unclassified?.length || 0 }}</b>
      </div>
      <details v-if="audit.nonstandard?.length">
        <summary class="meta">展开不合规清单（前 40 条）</summary>
        <pre style="margin: 6px 0 0; max-height: 200px; overflow: auto; font-size: 11px;">{{ audit.nonstandard.slice(0, 40).map((x: any) => `${x.path}\n  → ${x.expected}`).join('\n') }}</pre>
      </details>
    </div>

    <div v-if="plan" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <div style="display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <strong style="font-size: 13px; color: var(--ui-text-strong);">
          🗂️ 计划 {{ plan.plan_id }}（{{ plan.mode }}）
        </strong>
        <span class="tag art">
          移动 {{ planCounts.move || 0 }} · 改名 {{ planCounts.rename || 0 }} · 补齐 {{ planCounts.adopt || 0 }}
          · 隔离 {{ planCounts.quarantine || 0 }} · 待定 {{ planCounts.hold || 0 }} · {{ plan.payload_bytes ? (plan.payload_bytes / 1073741824).toFixed(1) + ' GB' : '0 GB' }}
        </span>
      </div>
      <div v-for="(note, i) in plan.notes || []" :key="i" class="meta">· {{ note }}</div>
      <div style="max-height: 320px; overflow: auto; border: 1px solid var(--border-subtle); border-radius: 8px;">
        <table style="width: 100%; border-collapse: collapse; font-size: 11px;">
          <tbody>
            <tr v-for="(a, i) in visibleActions" :key="i" style="border-bottom: 1px solid var(--border-subtle);">
              <td style="padding: 4px 6px; white-space: nowrap;">{{ opLabel[a.op] || a.op }}</td>
              <td style="padding: 4px 6px; color: var(--fg-default);">{{ shortPath(a.src) }}</td>
              <td style="padding: 4px 6px; color: var(--fg-muted);">{{ a.dst ? '→ ' + shortPath(a.dst) : a.reason }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="(plan.actions || []).length > visibleActions.length" class="meta">
        仅显示前 {{ visibleActions.length }} / 共 {{ plan.actions.length }} 条
      </div>
    </div>

    <div v-if="applyReport" class="row-card" style="flex-direction: column; align-items: stretch; gap: 6px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">🚀 执行结果 {{ applyReport.plan_id }}</strong>
      <div class="meta">
        移动 {{ applyReport.moved }} · 改名 {{ applyReport.renamed }} · 补齐 {{ applyReport.adopted }}
        · 隔离 {{ applyReport.quarantined }} · 跳过 {{ applyReport.skipped }} · 失败 {{ applyReport.failed?.length || 0 }}
        · DB 同步 {{ applyReport.db?.movies || 0 }} 行 / 进度 {{ applyReport.db?.watch || 0 }} 条
        · 清理空目录 {{ applyReport.pruned_dirs?.length || 0 }}
      </div>
      <pre v-if="applyReport.failed?.length" style="margin: 0; max-height: 160px; overflow: auto; font-size: 11px;">{{ applyReport.failed.map((f: any) => `${f.src}\n  ${f.reason}`).join('\n') }}</pre>
    </div>

    <div v-if="verifyReport" class="row-card" style="flex-direction: column; align-items: stretch; gap: 6px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">✅ 一致性校验</strong>
      <div class="meta">
        库内 {{ verifyReport.db_rows }} 行 / 盘上 {{ verifyReport.disk_codes }} 个番号
        · 主文件丢失 {{ verifyReport.missing_primary?.length || 0 }}
        · 目录丢失 {{ verifyReport.missing_folder?.length || 0 }}
        · 盘上有库无 {{ verifyReport.codes_missing_in_db?.length || 0 }}
        · 库有盘无 {{ verifyReport.codes_missing_on_disk?.length || 0 }}
      </div>
      <details v-if="verifyReport.codes_missing_in_db?.length">
        <summary class="meta">盘上有、库里没有的番号</summary>
        <pre style="margin: 6px 0 0; max-height: 160px; overflow: auto; font-size: 11px;">{{ verifyReport.codes_missing_in_db.join('\n') }}</pre>
      </details>
    </div>

    <div v-if="scrapeReport" class="row-card" style="flex-direction: column; align-items: stretch; gap: 6px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">🎨 补图结果</strong>
      <div class="meta">
        尝试 {{ scrapeReport.attempted }} · 成功 {{ scrapeReport.ok }} · 失败 {{ scrapeReport.failed?.length || 0 }}
      </div>
      <pre v-if="scrapeReport.failed?.length" style="margin: 0; max-height: 160px; overflow: auto; font-size: 11px;">{{ scrapeReport.failed.map((f: any) => `${f.query}: ${f.reason}`).join('\n') }}</pre>
    </div>

    <HubLibraryHealthCard
      :report="healthReport"
      :busy="busy"
      @refresh="runHealth(false)"
      @quarantined="loadStatus"
    />

    <HubLibrarySafetyCard
      :quarantine-bytes="quarantineBytes"
      :backups="backups"
      :recent-plans="recentPlans"
      @refresh="loadStatus"
    />

    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">📥 收件箱（自动整理）</strong>
      <div class="meta">
        每行一条：<code>目录|目标库ID|规则</code>，规则取 <code>auto</code>（番号/电影/剧集番剧）、<code>jav</code>、<code>movie</code>、<code>series</code> 或 <code>anime</code>。
        自动任务只移动"已静置"的文件，且只往库里追加，不改既有条目。
      </div>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 8px;">
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px;">
          默认电影库
          <select v-model="cfg.default_movie_library_id">
            <option value="">（自动按分类匹配）</option>
            <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
              {{ lib.label }}（{{ lib.category }}）
            </option>
          </select>
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px;">
          默认剧集库
          <select v-model="cfg.default_series_library_id">
            <option value="">（自动按分类匹配）</option>
            <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
              {{ lib.label }}（{{ lib.category }}）
            </option>
          </select>
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px;">
          默认番剧库
          <select v-model="cfg.default_anime_library_id">
            <option value="">（自动按分类匹配）</option>
            <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
              {{ lib.label }}（{{ lib.category }}）
            </option>
          </select>
        </label>
        <label v-if="!props.hideJav" style="display: flex; flex-direction: column; gap: 4px; font-size: 12px;">
          默认番号库
          <select v-model="cfg.default_jav_library_id">
            <option value="">（未指定）</option>
            <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
              {{ lib.label }}（{{ lib.category }}）
            </option>
          </select>
        </label>
      </div>
      <textarea
        v-model="inboxText"
        rows="4"
        placeholder="/vol1/1000/视频/待整理|mov_fbd0a32f|auto"
        style="width: 100%; font-family: ui-monospace, monospace; font-size: 12px;"
      ></textarea>
      <div style="display: flex; gap: 12px; flex-wrap: wrap; align-items: center;">
        <label style="display: flex; gap: 6px; align-items: center; font-size: 12px;">
          <input v-model="cfg.enabled" type="checkbox" /> 启用后台自动整理
        </label>
        <label style="display: flex; gap: 6px; align-items: center; font-size: 12px;">
          轮询间隔
          <input v-model.number="cfg.interval_seconds" type="number" min="30" style="width: 82px;" /> 秒
        </label>
        <label style="display: flex; gap: 6px; align-items: center; font-size: 12px;">
          静置闸门
          <input v-model.number="cfg.settle_seconds" type="number" min="0" style="width: 82px;" /> 秒
        </label>
        <button class="primary btn-sm" :disabled="!!busy" @click="saveConfig">💾 保存配置</button>
        <span class="meta">上次自动运行：{{ cfg.last_inbox_run_at || '—' }}</span>
      </div>
    </div>
  </div>
</template>
