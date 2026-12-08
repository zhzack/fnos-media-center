<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { bangumiApi } from '../../api/bangumiApi';
import { useToast } from '../../composables/useToast';
import BangumiAllEraSearchModal from './BangumiAllEraSearchModal.vue';
import BangumiDetailModal, { type BangumiPreviewShow } from './BangumiDetailModal.vue';
import OnlineWatchModal from './OnlineWatchModal.vue';
import TorrentStreamModal from './TorrentStreamModal.vue';
import type {
  BangumiCalendarDay,
  BangumiCalendarShow,
  BangumiConfig,
  BangumiFeed,
  BangumiItem,
  BangumiOverview,
  BangumiRule,
} from '../../types';

const emit = defineEmits<{
  (e: 'refresh-movies'): void;
  (e: 'refresh-tasks'): void;
}>();

const router = useRouter();
const { showToast } = useToast();

const streamTarget = ref<{ magnet: string; torrentUrl: string; title: string; poster: string; saveDir: string } | null>(null);
const showOnlineModal = ref(false);
const onlineQuery = ref('');
const onlineOrigTitle = ref('');
const onlinePoster = ref('');
const detailShow = ref<BangumiPreviewShow | null>(null);
function openOnlineWatch(q = '', orig = '', poster = '') {
  onlineQuery.value = q;
  onlineOrigTitle.value = orig;
  onlinePoster.value = poster;
  showOnlineModal.value = true;
}
function openBangumiDetail(show: BangumiPreviewShow) { detailShow.value = show; }
function openWatchMovie(movieId?: number | null, playNow = true) {
  if (!movieId) return;
  void router.push({ name: 'movies', query: playNow ? { movieId: String(movieId), play: '1' } : { movieId: String(movieId) } });
}
function openStreamItem(it: BangumiItem) {
  if (!it.magnet && !it.torrent_url) return;
  streamTarget.value = { magnet: it.magnet || '', torrentUrl: it.torrent_url || '', title: it.raw_title, poster: '', saveDir: '' };
}

type BgTab = 'rules' | 'calendar' | 'feeds' | 'logs';
const activeTab = ref<BgTab>('rules');

const loading = ref(false);
const polling = ref(false);
const syncing = ref(false);
const backfilling = ref(false);
const applyDlToAllRules = ref(false);
const overview = ref<BangumiOverview | null>(null);
const feeds = ref<BangumiFeed[]>([]);
const rules = ref<BangumiRule[]>([]);
const items = ref<BangumiItem[]>([]);
const calendarDays = ref<BangumiCalendarDay[]>([]);
const calendarLoading = ref(false);
const selectedWeekday = ref<number>((() => {
  const d = new Date().getDay();
  return d === 0 ? 7 : d;
})());
const itemStatusFilter = ref('');
const itemRuleFilter = ref('');

// 添加 RSS 订阅弹窗
const showAddFeedModal = ref(false);
const newFeedName = ref('');
const newFeedUrl = ref('');
const newFeedType = ref('auto');
const newFeedAggregate = ref(true);
const newFeedPollNow = ref(true);
const previewLoading = ref(false);
const previewData = ref<any | null>(null);
const savingFeed = ref(false);

// 手动添加 / 编辑追番规则弹窗
const showRuleModal = ref(false);
const editingRuleId = ref('');
const ruleForm = ref({
  feed_id: '',
  official_title: '',
  raw_title: '',
  season: 1,
  group_name: '',
  subtitle_lang: '',
  resolution: '1080p',
  include_regex: '',
  exclude_regex: '',
  ep_offset: 0,
  downloader: 'aria2',
  save_root: '',
  rename_mode: 'move',
  air_weekday: 0,
  total_episodes: 0,
  enabled: true,
  auto_scrape: true,
});
const savingRule = ref(false);

// 全局追番设置弹窗
const showConfigModal = ref(false);
const configForm = ref<BangumiConfig>({
  enabled: true,
  poll_interval_min: 30,
  default_downloader: 'aria2',
  default_save_root: '',
  default_rename_mode: 'move',
  default_exclude: '720p|合集|BIG5',
  auto_scrape: true,
});
const savingConfig = ref(false);

// 快速订阅与全年代搜番
const showAllEraModal = ref(false);
const quickSubBusy = ref('');
const quickSubSource = ref<'mikan' | 'acgnx' | 'nyaa' | 'dmhy'>('acgnx');

const WEEKDAY_LABELS: Record<number, string> = {
  0: '未定',
  1: '周一',
  2: '周二',
  3: '周三',
  4: '周四',
  5: '周五',
  6: '周六',
  7: '周日',
};

const currentDayShows = computed(() => {
  const found = calendarDays.value.find((d) => d.weekday === selectedWeekday.value);
  return found?.items || [];
});

async function loadAll() {
  loading.value = true;
  try {
    const [ov, fRes, rRes, iRes] = await Promise.all([
      bangumiApi.getOverview(),
      bangumiApi.getFeeds(),
      bangumiApi.getRules(false),
      bangumiApi.getItems({
        rule_id: itemRuleFilter.value || undefined,
        status: itemStatusFilter.value || undefined,
        limit: 120,
      }),
    ]);
    overview.value = ov;
    if (ov.config) configForm.value = { ...ov.config };
    feeds.value = fRes.items || [];
    rules.value = rRes.items || [];
    items.value = iRes.items || [];
  } catch (err: any) {
    showToast('加载 AutoBangumi 数据失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

async function loadItemsOnly() {
  try {
    const res = await bangumiApi.getItems({
      rule_id: itemRuleFilter.value || undefined,
      status: itemStatusFilter.value || undefined,
      limit: 120,
    });
    items.value = res.items || [];
  } catch {}
}

async function loadCalendar(refresh = false) {
  calendarLoading.value = true;
  try {
    const res = await bangumiApi.getCalendar(refresh);
    calendarDays.value = res.days || [];
  } catch (err: any) {
    showToast('获取 Bangumi 每日放送表失败: ' + err.message, 'error');
  } finally {
    calendarLoading.value = false;
  }
}

function switchTab(t: BgTab) {
  activeTab.value = t;
  if (t === 'calendar' && !calendarDays.value.length) {
    void loadCalendar(false);
  }
}

async function handlePollAll(feedId = '', ruleId = '') {
  polling.value = true;
  try {
    const res = await bangumiApi.pollFeeds({ feed_id: feedId, rule_id: ruleId, dry_run: false });
    const r = res.result || {};
    showToast(
      `📡 RSS 巡检完成：扫描 ${r.items_scanned || 0} 条，新建规则 ${r.rules_created || 0} 部，推送下载 ${r.pushed_count || 0} 集`,
      r.pushed_count > 0 || r.rules_created > 0 ? 'ok' : 'info',
      4200
    );
    if (r.errors?.length) {
      showToast(`部分订阅源异常: ${r.errors[0]}`, 'warn', 4500);
    }
    await loadAll();
    if (r.pushed_count > 0) emit('refresh-tasks');
  } catch (err: any) {
    showToast('RSS 巡检失败: ' + err.message, 'error');
  } finally {
    polling.value = false;
  }
}

async function handleSyncArchive() {
  syncing.value = true;
  try {
    const res = await bangumiApi.syncDownloads();
    const r = res.result || { checked: 0, archived: 0, errors: [] };
    showToast(
      r.archived > 0
        ? `📦 已自动重命名归档 ${r.archived} 集到动漫库并同步影视墙！`
        : `已核对 ${r.checked} 条下载任务，暂无新完成待归档剧集`,
      r.archived > 0 ? 'ok' : 'info',
      3800
    );
    await loadAll();
    if (r.archived > 0) emit('refresh-movies');
  } catch (err: any) {
    showToast('整理归档失败: ' + err.message, 'error');
  } finally {
    syncing.value = false;
  }
}

function openAddFeed() {
  newFeedName.value = '';
  newFeedUrl.value = '';
  newFeedType.value = 'auto';
  newFeedAggregate.value = true;
  newFeedPollNow.value = true;
  previewData.value = null;
  showAddFeedModal.value = true;
}

async function handlePreviewFeed() {
  const u = newFeedUrl.value.trim();
  if (!u) return showToast('请先输入 RSS 订阅链接', 'warn');
  previewLoading.value = true;
  previewData.value = null;
  try {
    previewData.value = await bangumiApi.previewRss(u);
    if (!newFeedName.value.trim() && previewData.value?.feed_type) {
      newFeedName.value = `${String(previewData.value.feed_type).toUpperCase()} 追番订阅`;
    }
  } catch (err: any) {
    showToast('RSS 预览解析失败: ' + err.message, 'error');
  } finally {
    previewLoading.value = false;
  }
}

async function handleSaveFeed() {
  const u = newFeedUrl.value.trim();
  if (!u) return showToast('请输入有效的 RSS 链接', 'warn');
  savingFeed.value = true;
  try {
    const res = await bangumiApi.addFeed({
      name: newFeedName.value.trim() || undefined,
      url: u,
      feed_type: newFeedType.value,
      aggregate: newFeedAggregate.value,
      enabled: true,
      poll_now: newFeedPollNow.value,
    });
    const p = res.poll;
    showToast(
      p
        ? `✅ 已添加订阅源并首轮巡检：发现 ${p.rules_created || 0} 部新番，推送 ${p.pushed_count || 0} 集`
        : '✅ 已添加 RSS 订阅源',
      'ok',
      4000
    );
    showAddFeedModal.value = false;
    await loadAll();
    if (p?.pushed_count > 0) emit('refresh-tasks');
  } catch (err: any) {
    showToast('保存订阅源失败: ' + err.message, 'error');
  } finally {
    savingFeed.value = false;
  }
}

async function toggleFeed(feed: BangumiFeed) {
  try {
    await bangumiApi.updateFeed(feed.feed_id, { enabled: !feed.enabled });
    await loadAll();
  } catch (err: any) {
    showToast('更新订阅源失败: ' + err.message, 'error');
  }
}

async function removeFeed(feed: BangumiFeed) {
  if (!confirm(`确认删除 RSS 订阅源「${feed.name}」？`)) return;
  try {
    await bangumiApi.deleteFeed(feed.feed_id);
    showToast('已删除订阅源', 'ok');
    await loadAll();
  } catch (err: any) {
    showToast('删除失败: ' + err.message, 'error');
  }
}

function openCreateRule() {
  const cfg = overview.value?.config || configForm.value;
  editingRuleId.value = '';
  ruleForm.value = {
    feed_id: feeds.value[0]?.feed_id || '',
    official_title: '',
    raw_title: '',
    season: 1,
    group_name: '',
    subtitle_lang: '',
    resolution: '1080p',
    include_regex: '',
    exclude_regex: cfg.default_exclude || '',
    ep_offset: 0,
    downloader: cfg.default_downloader || 'aria2',
    save_root: cfg.default_save_root || '',
    rename_mode: cfg.default_rename_mode || 'move',
    air_weekday: 0,
    total_episodes: 0,
    enabled: true,
    auto_scrape: cfg.auto_scrape ?? true,
  };
  showRuleModal.value = true;
}

function openEditRule(rule: BangumiRule) {
  editingRuleId.value = rule.rule_id;
  ruleForm.value = {
    feed_id: rule.feed_id || '',
    official_title: rule.official_title || '',
    raw_title: rule.raw_title || '',
    season: rule.season ?? 1,
    group_name: rule.group_name || '',
    subtitle_lang: rule.subtitle_lang || '',
    resolution: rule.resolution || '1080p',
    include_regex: rule.include_regex || '',
    exclude_regex: rule.exclude_regex || '',
    ep_offset: rule.ep_offset || 0,
    downloader: rule.downloader || 'aria2',
    save_root: rule.save_root || '',
    rename_mode: rule.rename_mode || 'move',
    air_weekday: rule.air_weekday || 0,
    total_episodes: rule.total_episodes || 0,
    enabled: Boolean(rule.enabled),
    auto_scrape: Boolean(rule.auto_scrape),
  };
  showRuleModal.value = true;
}

async function handleSaveRule() {
  if (!ruleForm.value.raw_title.trim() && !ruleForm.value.official_title.trim()) {
    return showToast('请输入番剧名称', 'warn');
  }
  savingRule.value = true;
  try {
    const payload = {
      ...ruleForm.value,
      raw_title: ruleForm.value.raw_title.trim() || ruleForm.value.official_title.trim(),
      official_title: ruleForm.value.official_title.trim() || ruleForm.value.raw_title.trim(),
    };
    if (editingRuleId.value) {
      await bangumiApi.updateRule(editingRuleId.value, payload);
      showToast('已保存追番规则', 'ok');
    } else {
      await bangumiApi.createRule(payload);
      showToast('已新增追番规则', 'ok');
    }
    showRuleModal.value = false;
    await loadAll();
  } catch (err: any) {
    showToast('保存追番规则失败: ' + err.message, 'error');
  } finally {
    savingRule.value = false;
  }
}

async function toggleRuleEnabled(rule: BangumiRule) {
  try {
    await bangumiApi.updateRule(rule.rule_id, { enabled: !rule.enabled });
    await loadAll();
  } catch (err: any) {
    showToast('更新状态失败: ' + err.message, 'error');
  }
}

async function removeRule(rule: BangumiRule) {
  if (!confirm(`确认移除追番规则「${rule.official_title}」？（不会删除已入库动漫文件）`)) return;
  try {
    await bangumiApi.deleteRule(rule.rule_id, false);
    showToast(`已移除追番「${rule.official_title}」`, 'ok');
    await loadAll();
  } catch (err: any) {
    showToast('删除失败: ' + err.message, 'error');
  }
}

async function handleQuickSubscribe(show: BangumiCalendarShow | BangumiPreviewShow, sourceOverride?: 'mikan' | 'acgnx' | 'nyaa' | 'dmhy') {
  const src = sourceOverride || quickSubSource.value;
  quickSubBusy.value = show.bangumi_id || show.title;
  try {
    const res = await bangumiApi.quickSubscribe({
      title: show.title,
      official_title: show.title,
      source: src,
      bangumi_id: show.bangumi_id,
      poster_url: show.poster_url,
      air_weekday: show.air_weekday,
      poll_now: true,
    });
    show.subscribed = true;
    show.rule_id = res.rule?.rule_id || '';
    if (detailShow.value && (detailShow.value.bangumi_id === show.bangumi_id || detailShow.value.title === show.title)) {
      detailShow.value = { ...detailShow.value, subscribed: true, rule_id: show.rule_id };
    }
    const pushed = res.poll?.pushed_count || 0;
    showToast(
      `🌸 已一键订阅「${show.title}」（${src.toUpperCase()}）${pushed > 0 ? `并推送 ${pushed} 集下载` : ''}`,
      'ok',
      4000
    );
    await loadAll();
    if (pushed > 0) emit('refresh-tasks');
  } catch (err: any) {
    showToast('一键追番失败: ' + err.message, 'error');
  } finally {
    quickSubBusy.value = '';
  }
}

async function handleBackfill(ruleId = '') {
  backfilling.value = true;
  try {
    const r = await bangumiApi.backfillMissing({ rule_id: ruleId, dry_run: false });
    const unresNote = r.unresolved?.length ? `（${r.unresolved.length} 集暂未匹配到源）` : '';
    showToast(
      `🩹 补缺完成：检出缺失 ${r.missing_found} 集、清理孤儿 ${r.orphans_cleaned} 条、已推下载 ${r.pushed_count} 集${unresNote}`,
      r.pushed_count > 0 ? 'ok' : 'info',
      4800
    );
    await loadAll();
    if (r.pushed_count > 0) emit('refresh-tasks');
  } catch (err: any) {
    showToast('补齐缺失集失败: ' + err.message, 'error');
  } finally {
    backfilling.value = false;
  }
}

async function handleSaveConfig() {
  savingConfig.value = true;
  try {
    const applyAll = applyDlToAllRules.value;
    const res = await bangumiApi.updateConfig({ ...configForm.value, apply_downloader_to_rules: applyAll });
    if (overview.value) overview.value.config = res.config;
    showConfigModal.value = false;
    applyDlToAllRules.value = false;
    showToast('✅ 已保存 AutoBangumi 全局追番配置', 'ok');
    if (applyAll) await loadAll();
  } catch (err: any) {
    showToast('保存配置失败: ' + err.message, 'error');
  } finally {
    savingConfig.value = false;
  }
}

async function handleRetryItem(it: BangumiItem, switchSource = false) {
  try {
    const res = await bangumiApi.retryItem(it.item_id, switchSource);
    showToast(
      switchSource
        ? `🔀 已切换备选源 (${(res.source || '').toUpperCase()}) 推送：${res.raw_title || it.raw_title}`
        : `已重新推送下载：${it.raw_title}`,
      'ok'
    );
    await loadAll();
    emit('refresh-tasks');
  } catch (err: any) {
    showToast((switchSource ? '换源重试失败: ' : '重试失败: ') + err.message, 'error');
  }
}

async function handleArchiveItem(it: BangumiItem) {
  try {
    const res = await bangumiApi.archiveItem(it.item_id);
    showToast(`📦 已重命名归档 → ${res.target_path}`, 'ok', 4200);
    await loadAll();
    emit('refresh-movies');
  } catch (err: any) {
    showToast('手动归档失败: ' + err.message, 'error');
  }
}

async function handleDeleteItem(it: BangumiItem) {
  try {
    await bangumiApi.deleteItem(it.item_id);
    await loadItemsOnly();
  } catch {}
}

function statusBadge(st: string) {
  if (st === 'archived') return { text: '✅ 已重命名入库', color: 'var(--success)' };
  if (st === 'downloading' || st === 'queued') return { text: '⬇️ 下载中', color: 'var(--brand)' };
  if (st === 'completed') return { text: '📦 待归档', color: 'var(--warning)' };
  if (st === 'replaced') return { text: '🔄 已被 v2 替换', color: 'var(--fg-muted)' };
  if (st === 'error') return { text: '❌ 异常', color: 'var(--danger)' };
  return { text: st, color: 'var(--fg-default)' };
}

onMounted(() => {
  void loadAll();
});
</script>

<template>
  <div class="ab-wrap">
    <!-- 顶部状态仪表盘与操作条 -->
    <div class="ab-banner">
      <div class="ab-banner-left">
        <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
          <h2 style="margin: 0; font-size: 18px; color: var(--ui-text-bright);">🌸 AutoBangumi 自动追番中心</h2>
          <span
            class="tag"
            :style="overview?.config?.enabled ? 'color: var(--success); border-color: var(--success);' : 'color: var(--warning);'"
          >
            {{ overview?.config?.enabled ? `● 自动巡检中 (每 ${overview.config.poll_interval_min} 分钟)` : '⏸ 自动巡检已暂停' }}
          </span>
          <span class="tag art">
            默认下载器: {{ (overview?.config?.default_downloader || 'aria2').toUpperCase() }}
          </span>
          <span v-if="overview?.config?.default_save_root" class="tag" style="max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            📁 动漫库: {{ overview.config.default_save_root }}
          </span>
        </div>
        <div class="ab-stats-row">
          <span>🎬 追番规则 <strong>{{ overview?.active_rule_count ?? 0 }}</strong> / {{ overview?.rule_count ?? 0 }}</span>
          <span>📡 RSS 订阅源 <strong>{{ overview?.enabled_feed_count ?? 0 }}</strong></span>
          <span>⬇️ 下载中 <strong style="color: var(--brand);">{{ overview?.downloading_count ?? 0 }}</strong></span>
          <span>📦 已重命名入库 <strong style="color: var(--success);">{{ overview?.archived_count ?? 0 }}</strong></span>
          <span v-if="(overview?.error_count || 0) > 0" style="color: var(--danger);">⚠️ 异常 <strong>{{ overview?.error_count }}</strong></span>
        </div>
      </div>

      <div class="ab-banner-actions">
        <button class="primary btn-sm" :disabled="polling" @click="handlePollAll()">
          {{ polling ? '⏳ 巡检中...' : '⚡ 立即巡检 RSS' }}
        </button>
        <button class="btn-sm" :disabled="syncing" @click="handleSyncArchive">
          {{ syncing ? '⏳ 归档中...' : '📦 整理已完成入库' }}
        </button>
        <button class="btn-sm" :disabled="backfilling" @click="handleBackfill()">
          {{ backfilling ? '⏳ 补缺中...' : '🩹 一键补缺' }}
        </button>
        <button class="btn-sm" @click="showAllEraModal = true">🔎 搜全年代番剧</button>
        <button class="btn-sm" @click="openOnlineWatch('')">📺 在线直看</button>
        <button class="btn-sm" @click="openAddFeed">+ 添加 RSS 订阅</button>
        <button class="btn-sm" @click="openCreateRule">+ 手动建规则</button>
        <button class="btn-sm" @click="showConfigModal = true">⚙️ 追番设置</button>
      </div>
    </div>

    <!-- 四大子标签导航 -->
    <div class="ab-subtabs">
      <button class="btn-sm" :class="{ active: activeTab === 'rules' }" @click="switchTab('rules')">
        🎬 我的追番墙 ({{ rules.length }})
      </button>
      <button class="btn-sm" :class="{ active: activeTab === 'calendar' }" @click="switchTab('calendar')">
        📅 每日新番日历 (Bangumi.tv)
      </button>
      <button class="btn-sm" :class="{ active: activeTab === 'feeds' }" @click="switchTab('feeds')">
        📡 RSS 订阅源 ({{ feeds.length }})
      </button>
      <button class="btn-sm" :class="{ active: activeTab === 'logs' }" @click="switchTab('logs')">
        📋 追更下载与归档日志 ({{ items.length }})
      </button>
    </div>

    <!-- Tab 1: 我的追番墙 -->
    <div v-if="activeTab === 'rules'">
      <div v-if="loading && !rules.length" class="sentinel">⏳ 正在加载追番规则...</div>
      <div v-else-if="!rules.length" class="ab-empty-box">
        <div style="font-size: 32px; margin-bottom: 8px;">🌸</div>
        <strong style="font-size: 15px; color: var(--ui-text-bright);">还没有正在追的番剧</strong>
        <p style="margin: 6px 0 14px; font-size: 13px; color: var(--muted); max-width: 560px;">
          点击上方 <strong>「+ 添加 RSS 订阅」</strong> 贴入 Mikan（蜜柑计划）个人总订阅链接即可自动拆番建规则，或切换到 <strong>「📅 每日新番日历」</strong> 挑选当季新番一键追番！
        </p>
        <div style="display: flex; gap: 10px; justify-content: center; flex-wrap: wrap;">
          <button class="primary" @click="openAddFeed">📡 贴入 Mikan / Nyaa RSS 链接</button>
          <button @click="switchTab('calendar')">📅 浏览本季每日放送表</button>
        </div>
      </div>

      <div v-else class="ab-rule-grid">
        <div v-for="rule in rules" :key="rule.rule_id" class="ab-rule-card" :class="{ paused: !rule.enabled }">
          <div class="ab-rule-poster" :class="{ playable: !!rule.local_movie_id }" :title="rule.local_movie_id ? '点击直接续播' : ''" @click="rule.local_movie_id && openWatchMovie(rule.local_movie_id, true)">
            <img v-if="rule.poster_url" :src="rule.poster_url" loading="lazy" :alt="rule.official_title" />
            <div v-else class="ab-rule-poster-ph">🌸</div>
            <span class="ab-season-badge">S{{ String(rule.season).padStart(2, '0') }}</span>
            <span v-if="rule.air_weekday > 0" class="ab-day-badge">{{ WEEKDAY_LABELS[rule.air_weekday] }}</span>
            <span v-if="rule.local_movie_id" class="ab-play-overlay">▶ 观看</span>
            <span v-if="!rule.enabled" class="ab-paused-mask">已暂停</span>
          </div>
          <div class="ab-rule-body">
            <div class="ab-rule-title" :class="{ clickable: !!rule.local_movie_id }" :title="rule.local_movie_id ? '点击进详情选集' : rule.official_title" @click="rule.local_movie_id && openWatchMovie(rule.local_movie_id, false)">
              {{ rule.official_title }}
            </div>
            <div class="ab-rule-meta">
              <span v-if="rule.group_name" class="tag">{{ rule.group_name }}</span>
              <span class="tag art">{{ rule.resolution || '1080p' }}</span>
              <span class="tag">{{ (rule.downloader || 'aria2').toUpperCase() }}</span>
              <span v-if="rule.ep_offset !== 0" class="tag" style="color: #fbbf24;">偏移 {{ rule.ep_offset > 0 ? `+${rule.ep_offset}` : rule.ep_offset }}</span>
            </div>
            <div class="ab-rule-progress">
              已入库 <strong>{{ rule.downloaded_episodes }}</strong>
              <template v-if="rule.total_episodes > 0"> / {{ rule.total_episodes }}</template> 集
              <template v-if="rule.latest_episode > 0"> · 最新 E{{ String(rule.latest_episode).padStart(2, '0') }}</template>
            </div>
            <div class="ab-rule-actions">
              <div class="ab-rule-actions-main">
                <button v-if="rule.local_movie_id" class="btn-sm primary" title="直接播放本地已入库剧集" @click="openWatchMovie(rule.local_movie_id, true)">▶ 观看</button>
                <button class="btn-sm" :class="{ primary: !rule.local_movie_id }" title="免下载在线观看（直链 + 磁力秒播）" @click="openOnlineWatch(rule.official_title, rule.raw_title, rule.poster_url)">📺 在线</button>
                <button class="btn-sm" :disabled="backfilling || polling" title="扫描并多源补齐本番缺失/孤儿集数" @click="handleBackfill(rule.rule_id)">🩹 补缺</button>
              </div>
              <div class="ab-rule-actions-sub">
                <button class="btn-sm" title="编辑过滤/重命名规则" @click="openEditRule(rule)">✏️</button>
                <button class="btn-sm" :title="rule.enabled ? '暂停自动追番' : '恢复自动追番'" @click="toggleRuleEnabled(rule)">{{ rule.enabled ? '⏸' : '▶️' }}</button>
                <button class="btn-sm" title="查看该番下载归档记录" @click="itemRuleFilter = rule.rule_id; activeTab = 'logs'; loadItemsOnly()">📋</button>
                <button v-if="rule.bangumi_id" class="btn-sm" title="查看 Bangumi 番剧详情" @click="openBangumiDetail({ bangumi_id: rule.bangumi_id, title: rule.official_title, original_title: rule.raw_title, poster_url: rule.poster_url, air_weekday: rule.air_weekday, subscribed: true, rule_id: rule.rule_id, in_library: rule.in_library, local_movie_id: rule.local_movie_id })">ℹ️</button>
                <button v-else class="btn-sm" title="在影视墙查看" :disabled="!rule.local_movie_id" @click="openWatchMovie(rule.local_movie_id, false)">ℹ️</button>
                <button class="btn-sm danger" title="移除追番规则" @click="removeRule(rule)">🗑</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Tab 2: 每日新番日历 (Bangumi.tv) -->
    <div v-else-if="activeTab === 'calendar'" style="display: flex; flex-direction: column; gap: 12px;">
      <div class="toolbar" style="margin: 0; justify-content: space-between;">
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button
            v-for="wd in [1, 2, 3, 4, 5, 6, 7]"
            :key="wd"
            class="btn-sm"
            :class="{ primary: selectedWeekday === wd }"
            @click="selectedWeekday = wd"
          >
            {{ WEEKDAY_LABELS[wd] }}
          </button>
        </div>
        <div style="display: flex; gap: 8px; align-items: center;">
          <label style="font-size: 12px; color: var(--muted); display: inline-flex; align-items: center; gap: 4px;">
            一键追番源:
            <select v-model="quickSubSource" style="padding: 3px 6px;">
              <option value="acgnx">🐉 末日动漫 ACGNX (全年代优选)</option>
              <option value="mikan">🍊 Mikan 蜜柑计划</option>
              <option value="nyaa">🐱 Nyaa Anime</option>
              <option value="dmhy">🍥 动漫花园 DMHY</option>
            </select>
          </label>
          <button class="btn-sm" :disabled="calendarLoading" @click="loadCalendar(true)">
            {{ calendarLoading ? '⏳ 刷新中...' : '🔄 强制刷新日历' }}
          </button>
        </div>
      </div>

      <div v-if="calendarLoading && !calendarDays.length" class="sentinel">⏳ 正在从 Bangumi.tv 拉取本季新番放送日历...</div>
      <div v-else-if="!currentDayShows.length" class="sentinel">当日暂无新番放送数据，可点击「刷新日历」重试。</div>
      <div v-else class="ab-cal-grid">
        <div v-for="show in currentDayShows" :key="show.bangumi_id || show.title" class="ab-cal-card">
          <div class="ab-cal-poster playable" title="点击查看番剧详情" @click="openBangumiDetail(show)">
            <img v-if="show.poster_url" :src="show.poster_url" loading="lazy" :alt="show.title" />
            <div v-else class="ab-rule-poster-ph">🌸</div>
            <span v-if="show.rating > 0" class="ab-cal-rating">★ {{ show.rating }}</span>
            <span v-if="show.in_library" class="ab-cal-lib">{{ show.local_movie_id ? '✓ 已入库' : '已在库' }}</span>
          </div>
          <div class="ab-cal-info">
            <div class="ab-rule-title clickable" :title="`点击查看详情：${show.title}`" @click="openBangumiDetail(show)">{{ show.title }}</div>
            <div style="font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
              {{ show.original_title || show.air_date }}
            </div>
            <div class="ab-cal-btns">
              <button
                v-if="show.in_library && show.local_movie_id"
                class="btn-sm primary"
                title="播放本地已入库剧集"
                @click="openWatchMovie(show.local_movie_id, true)"
              >▶ 本地</button>
              <button
                v-else
                class="btn-sm"
                title="在线直链或磁力秒播观看"
                @click="openOnlineWatch(show.title, show.original_title, show.poster_url)"
              >📺 在线</button>
              <button
                class="btn-sm"
                :class="show.subscribed ? '' : 'primary'"
                :disabled="show.subscribed || quickSubBusy === (show.bangumi_id || show.title)"
                @click="handleQuickSubscribe(show)"
              >{{ show.subscribed ? '✅ 已追' : quickSubBusy === (show.bangumi_id || show.title) ? '...' : '+ 订阅' }}</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Tab 3: RSS 订阅源管理 -->
    <div v-else-if="activeTab === 'feeds'" style="display: flex; flex-direction: column; gap: 10px;">
      <div v-if="!feeds.length" class="ab-empty-box">
        暂无 RSS 订阅源。支持 <strong>Mikan 蜜柑计划总订阅</strong>（如 <code>https://mikanani.me/RSS/MyBangumi?token=...</code>）、单番订阅、<strong>Nyaa</strong> 与 <strong>DMHY</strong>。
        <div style="margin-top: 12px;">
          <button class="primary" @click="openAddFeed">+ 添加第一个 RSS 订阅源</button>
        </div>
      </div>
      <div v-for="f in feeds" :key="f.feed_id" class="row-card" style="justify-content: space-between; gap: 12px; flex-wrap: wrap;">
        <div style="flex: 1; min-width: 240px; display: flex; flex-direction: column; gap: 4px;">
          <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
            <strong style="color: var(--ui-text-bright);">{{ f.name }}</strong>
            <span class="tag art">{{ f.feed_type.toUpperCase() }}</span>
            <span class="tag">{{ f.aggregate ? '总订阅 · 自动拆番建规则' : '单番订阅' }}</span>
            <span class="tag" :style="f.enabled ? 'color: var(--success);' : 'color: var(--fg-muted);'">
              {{ f.enabled ? '已启用' : '已暂停' }}
            </span>
            <span v-if="f.last_status === 'ok'" class="tag" style="color: var(--brand);">上次命中 {{ f.item_count }} 条</span>
            <span v-else-if="f.last_status === 'error'" class="tag" style="color: var(--danger);">❌ {{ f.last_error }}</span>
          </div>
          <div style="font-size: 12px; color: var(--muted); word-break: break-all;">{{ f.url }}</div>
          <div v-if="f.last_checked_at" style="font-size: 11px; color: var(--muted);">最近巡检：{{ f.last_checked_at }}</div>
        </div>
        <div style="display: flex; gap: 6px; align-items: center;">
          <button class="btn-sm primary" :disabled="polling" @click="handlePollAll(f.feed_id)">⚡ 立即巡检</button>
          <button class="btn-sm" @click="toggleFeed(f)">{{ f.enabled ? '⏸ 暂停' : '▶️ 启用' }}</button>
          <button class="btn-sm danger" @click="removeFeed(f)">🗑 删除</button>
        </div>
      </div>
    </div>

    <!-- Tab 4: 追更下载与重命名归档日志 -->
    <div v-else style="display: flex; flex-direction: column; gap: 10px;">
      <div class="toolbar" style="margin: 0;">
        <select v-model="itemRuleFilter" @change="loadItemsOnly">
          <option value="">全部追番</option>
          <option v-for="r in rules" :key="r.rule_id" :value="r.rule_id">{{ r.official_title }} (S{{ String(r.season).padStart(2, '0') }})</option>
        </select>
        <select v-model="itemStatusFilter" @change="loadItemsOnly">
          <option value="">全部状态</option>
          <option value="downloading">⬇️ 下载中</option>
          <option value="archived">✅ 已重命名入库</option>
          <option value="completed">📦 待归档</option>
          <option value="replaced">🔄 已被 v2 替换</option>
          <option value="error">❌ 异常</option>
        </select>
        <button class="btn-sm" @click="loadItemsOnly">🔄 刷新日志</button>
      </div>

      <div v-if="!items.length" class="sentinel">暂无追更下载记录。</div>
      <div v-for="it in items" :key="it.item_id" class="row-card" style="justify-content: space-between; gap: 10px; flex-wrap: wrap;">
        <div style="flex: 1; min-width: 260px; display: flex; flex-direction: column; gap: 4px;">
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
            <span class="tag" :style="{ color: statusBadge(it.status).color }">{{ statusBadge(it.status).text }}</span>
            <strong style="color: var(--ui-text-bright); font-size: 13px;">{{ it.official_title || '未绑定规则' }}</strong>
            <span class="tag art">
              S{{ String(it.season || 1).padStart(2, '0') }}{{ it.episode !== null ? `E${String(it.episode).padStart(2, '0')}` : '' }}{{ it.version > 1 ? ` v${it.version}` : '' }}
            </span>
            <span v-if="it.group_name" class="tag">{{ it.group_name }}</span>
            <span v-if="it.resolution" class="tag">{{ it.resolution }}</span>
            <span v-if="it.file_size" class="tag">{{ it.file_size }}</span>
            <span class="tag">{{ (it.downloader || 'aria2').toUpperCase() }}</span>
          </div>
          <div style="font-size: 12px; color: var(--ui-text-soft); word-break: break-all;">原始标题：{{ it.raw_title }}</div>
          <div v-if="it.target_path" style="font-size: 11.5px; color: var(--success); word-break: break-all;">
            📁 归档路径：{{ it.target_path }}
          </div>
          <div v-if="it.error_msg" style="font-size: 11.5px; color: var(--danger);">⚠️ {{ it.error_msg }}</div>
        </div>
        <div style="display: flex; gap: 6px; align-items: center;">
          <button v-if="it.magnet || it.torrent_url" class="btn-sm" title="通过 TorrServer 秒开边下边播" @click="openStreamItem(it)">⚡ 边下边播</button>
          <button v-if="it.status === 'error'" class="btn-sm primary" @click="handleRetryItem(it, false)">🔄 重试推送</button>
          <button
            v-if="(it.status === 'error' || it.status === 'downloading') && it.episode !== null"
            class="btn-sm"
            title="从 ACGNX / Nyaa / Mikan / DMHY 自动切换其他字幕组重下本集"
            @click="handleRetryItem(it, true)"
          >
            🔀 换源重试
          </button>
          <button v-if="it.status === 'downloading' || it.status === 'completed' || it.status === 'error'" class="btn-sm" @click="handleArchiveItem(it)">
            📦 手动归档
          </button>
          <button class="btn-sm danger" @click="handleDeleteItem(it)">✕</button>
        </div>
      </div>
    </div>

    <!-- 弹窗 1：添加 RSS 订阅源（带实时解析预览） -->
    <div v-if="showAddFeedModal" class="modal-backdrop" @click.self="showAddFeedModal = false">
      <div class="modal-box" style="max-width: 780px; width: 94vw; max-height: 88vh; display: flex; flex-direction: column; gap: 12px;">
        <div class="modal-header">
          <span>📡 添加 AutoBangumi RSS 订阅源</span>
          <button class="modal-close" @click="showAddFeedModal = false">✕</button>
        </div>
        <div style="display: flex; flex-direction: column; gap: 10px;">
          <div style="display: flex; gap: 8px; flex-wrap: wrap;">
            <input v-model="newFeedUrl" type="text" placeholder="粘贴 Mikan 蜜柑计划 / Nyaa / DMHY RSS 链接..." style="flex: 1; min-width: 260px;" />
            <button class="btn-sm" :disabled="previewLoading" @click="handlePreviewFeed">
              {{ previewLoading ? '⏳ 解析中...' : '🔍 实时解析预览' }}
            </button>
          </div>
          <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
            <input v-model="newFeedName" type="text" placeholder="订阅源名称（如 Mikan 我的追番）" style="flex: 1; min-width: 180px;" />
            <select v-model="newFeedType">
              <option value="auto">自动识别站点</option>
              <option value="mikan">🍊 Mikan 蜜柑计划</option>
              <option value="nyaa">🐱 Nyaa</option>
              <option value="dmhy">🍥 DMHY 动漫花园</option>
              <option value="custom">自定义 RSS</option>
            </select>
            <label class="chk-lbl"><input v-model="newFeedAggregate" type="checkbox" /> 聚合总订阅（自动拆番建规则）</label>
            <label class="chk-lbl"><input v-model="newFeedPollNow" type="checkbox" /> 添加后立即首轮巡检</label>
          </div>
        </div>

        <!-- 解析预览结果 -->
        <div v-if="previewData" style="overflow-y: auto; max-height: 44vh; border: 1px solid var(--border); border-radius: 10px; padding: 10px; display: flex; flex-direction: column; gap: 8px;">
          <div style="font-size: 12.5px; color: var(--ui-text-bright);">
            ✅ 解析成功：共读取 <strong>{{ previewData.item_count }}</strong> 条种子，识别出 <strong>{{ previewData.detected_shows?.length || 0 }}</strong> 部独立番剧：
          </div>
          <div v-for="(sh, i) in (previewData.detected_shows || [])" :key="i" class="row-card" style="padding: 6px 10px; justify-content: space-between; font-size: 12px;">
            <div>
              <strong>{{ sh.title }}</strong>
              <span class="tag art" style="margin-left: 6px;">S{{ String(sh.season).padStart(2, '0') }}</span>
              <span v-for="g in sh.groups" :key="g" class="tag" style="margin-left: 4px;">{{ g }}</span>
            </div>
            <span style="color: var(--muted);">{{ sh.sample_count }} 条 · 集数 {{ (sh.episodes || []).slice(-5).join(', ') }}</span>
          </div>
        </div>

        <div style="display: flex; justify-content: flex-end; gap: 8px; border-top: 1px solid var(--border); padding-top: 10px;">
          <button class="btn-sm" @click="showAddFeedModal = false">取消</button>
          <button class="primary btn-sm" :disabled="savingFeed || !newFeedUrl.trim()" @click="handleSaveFeed">
            {{ savingFeed ? '⏳ 保存中...' : '✅ 保存订阅源' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 弹窗 2：新建 / 编辑追番规则 -->
    <div v-if="showRuleModal" class="modal-backdrop" @click.self="showRuleModal = false">
      <div class="modal-box" style="max-width: 700px; width: 94vw; max-height: 90vh; overflow-y: auto; display: flex; flex-direction: column; gap: 12px;">
        <div class="modal-header">
          <span>{{ editingRuleId ? '✏️ 编辑追番规则' : '➕ 新建追番规则' }}</span>
          <button class="modal-close" @click="showRuleModal = false">✕</button>
        </div>
        <div class="ab-form-grid">
          <label>
            <span>官方番名（用于目录与重命名）</span>
            <input v-model="ruleForm.official_title" type="text" placeholder="如：葬送的芙莉莲" />
          </label>
          <label>
            <span>RSS 匹配原始番名 / 关键词</span>
            <input v-model="ruleForm.raw_title" type="text" placeholder="如：葬送的芙莉莲 / Frieren" />
          </label>
          <label>
            <span>所属 RSS 源（留空则匹配全部源）</span>
            <select v-model="ruleForm.feed_id">
              <option value="">全部已启用订阅源</option>
              <option v-for="f in feeds" :key="f.feed_id" :value="f.feed_id">{{ f.name }}</option>
            </select>
          </label>
          <label>
            <span>字幕组过滤（留空不限）</span>
            <input v-model="ruleForm.group_name" type="text" placeholder="如：LoliHouse / ANi / 喵萌奶茶屋" />
          </label>
          <label>
            <span>季度 (Season)</span>
            <input v-model.number="ruleForm.season" type="number" min="0" max="20" />
          </label>
          <label>
            <span>集数偏移 (Offset，如第2季从13集起填 -12)</span>
            <input v-model.number="ruleForm.ep_offset" type="number" min="-500" max="500" />
          </label>
          <label>
            <span>清晰度要求</span>
            <select v-model="ruleForm.resolution">
              <option value="1080p">1080p (推荐)</option>
              <option value="2160p">4K / 2160p</option>
              <option value="720p">720p</option>
              <option value="all">不限分辨率</option>
            </select>
          </label>
          <label>
            <span>字幕语言过滤（可选）</span>
            <input v-model="ruleForm.subtitle_lang" type="text" placeholder="如：简中 / 简繁 / CHS" />
          </label>
          <label>
            <span>包含正则 / 关键词（可选）</span>
            <input v-model="ruleForm.include_regex" type="text" placeholder="必须命中才下载" />
          </label>
          <label>
            <span>排除正则 / 关键词</span>
            <input v-model="ruleForm.exclude_regex" type="text" placeholder="如：720p|合集|BIG5" />
          </label>
          <label>
            <span>下载引擎</span>
            <select v-model="ruleForm.downloader">
              <option value="aria2">⚡ 内置 Aria2（推荐）</option>
              <option value="qb">🌀 qBittorrent</option>
            </select>
          </label>
          <label>
            <span>归档整理方式</span>
            <select v-model="ruleForm.rename_mode">
              <option value="move">移动至动漫库（省空间）</option>
              <option value="hardlink">硬链接（保留做种）</option>
              <option value="copy">复制归档</option>
            </select>
          </label>
          <label style="grid-column: 1 / -1;">
            <span>动漫库保存根目录</span>
            <input v-model="ruleForm.save_root" type="text" placeholder="/vol00/WDC WD5000AAKX-603CA0" />
          </label>
        </div>
        <div style="display: flex; gap: 16px; flex-wrap: wrap;">
          <label class="chk-lbl"><input v-model="ruleForm.enabled" type="checkbox" /> 启用此追番规则</label>
          <label class="chk-lbl"><input v-model="ruleForm.auto_scrape" type="checkbox" /> 归档后自动刮削海报与分集 NFO</label>
        </div>
        <div style="display: flex; justify-content: flex-end; gap: 8px; border-top: 1px solid var(--border); padding-top: 10px;">
          <button class="btn-sm" @click="showRuleModal = false">取消</button>
          <button class="primary btn-sm" :disabled="savingRule" @click="handleSaveRule">
            {{ savingRule ? '⏳ 保存中...' : '✅ 保存规则' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 弹窗 3：AutoBangumi 全局设置 -->
    <div v-if="showConfigModal" class="modal-backdrop" @click.self="showConfigModal = false">
      <div class="modal-box" style="max-width: 600px; width: 94vw; display: flex; flex-direction: column; gap: 12px;">
        <div class="modal-header">
          <span>⚙️ AutoBangumi 全局追番设置</span>
          <button class="modal-close" @click="showConfigModal = false">✕</button>
        </div>
        <div class="ab-form-grid">
          <label>
            <span>自动巡检间隔（分钟）</span>
            <select v-model.number="configForm.poll_interval_min">
              <option :value="15">每 15 分钟</option>
              <option :value="30">每 30 分钟（推荐）</option>
              <option :value="60">每 60 分钟</option>
              <option :value="120">每 2 小时</option>
            </select>
          </label>
          <label>
            <span>默认推送下载器</span>
            <select v-model="configForm.default_downloader">
              <option value="aria2">⚡ 内置 Aria2（免配置直通）</option>
              <option value="qb">🌀 qBittorrent</option>
            </select>
          </label>
          <label>
            <span>默认整理归档方式</span>
            <select v-model="configForm.default_rename_mode">
              <option value="move">直接移动重命名入库（推荐）</option>
              <option value="hardlink">硬链接入库（保留原种做种）</option>
              <option value="copy">复制入库</option>
            </select>
          </label>
          <label>
            <span>全局默认排除关键词</span>
            <input v-model="configForm.default_exclude" type="text" placeholder="720p|合集|BIG5" />
          </label>
          <label style="grid-column: 1 / -1;">
            <span>默认动漫库保存路径</span>
            <input v-model="configForm.default_save_root" type="text" placeholder="/vol00/WDC WD5000AAKX-603CA0" />
            <div v-if="overview?.libraries?.length" style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px;">
              <button
                v-for="lib in overview.libraries"
                :key="lib.library_id"
                type="button"
                class="btn-sm"
                style="font-size: 11px; padding: 2px 7px;"
                @click="configForm.default_save_root = lib.root_path"
              >
                📁 {{ lib.label }} ({{ lib.root_path }})
              </button>
            </div>
          </label>
        </div>
        <div style="display: flex; gap: 16px; flex-wrap: wrap;">
          <label class="chk-lbl"><input v-model="configForm.enabled" type="checkbox" /> 开启后台定时自动巡检</label>
          <label class="chk-lbl"><input v-model="configForm.auto_scrape" type="checkbox" /> 归档后自动刮削 Bangumi / TMDB</label>
          <label class="chk-lbl"><input v-model="applyDlToAllRules" type="checkbox" /> 同步切换全部已有规则的下载器</label>
        </div>
        <div style="display: flex; justify-content: flex-end; gap: 8px; border-top: 1px solid var(--border); padding-top: 10px;">
          <button class="btn-sm" @click="showConfigModal = false">取消</button>
          <button class="primary btn-sm" :disabled="savingConfig" @click="handleSaveConfig">
            {{ savingConfig ? '⏳ 保存中...' : '✅ 保存配置' }}
          </button>
        </div>
      </div>
    </div>
    <BangumiAllEraSearchModal
      :visible="showAllEraModal"
      @close="showAllEraModal = false"
      @subscribed="loadAll(); emit('refresh-tasks')"
      @watch-online="(p) => openOnlineWatch(p.title, p.originalTitle, p.poster)"
      @watch-local="(mid) => openWatchMovie(mid, true)"
      @open-detail="(sh) => openBangumiDetail(sh)"
    />
    <BangumiDetailModal
      :visible="!!detailShow"
      :show="detailShow"
      :default-source="quickSubSource"
      :sub-busy="!!(detailShow && quickSubBusy === (detailShow.bangumi_id || detailShow.title))"
      @close="detailShow = null"
      @watch-local="(mid) => openWatchMovie(mid, true)"
      @watch-online="(p) => openOnlineWatch(p.title, p.originalTitle, p.poster)"
      @subscribe="(p) => handleQuickSubscribe(p.show, p.source)"
    />
    <TorrentStreamModal
      :visible="!!streamTarget"
      :magnet="streamTarget?.magnet || ''"
      :torrent-url="streamTarget?.torrentUrl || ''"
      :title="streamTarget?.title || ''"
      :save-dir="overview?.config?.default_save_root || ''"
      qb-category="Bangumi"
      @close="streamTarget = null"
      @saved-to-qb="emit('refresh-tasks')"
    />
    <OnlineWatchModal
      :visible="showOnlineModal"
      :initial-query="onlineQuery"
      :original-title="onlineOrigTitle"
      :poster="onlinePoster"
      :save-dir="overview?.config?.default_save_root || ''"
      media-type="anime"
      @close="showOnlineModal = false"
      @saved-to-qb="emit('refresh-tasks')"
    />
  </div>
</template>

<style scoped>
.ab-wrap { display: flex; flex-direction: column; gap: 14px; }
.ab-banner {
  background: var(--bg-surface); border: 1px solid var(--border-default); border-radius: var(--radius-lg);
  padding: 14px 16px; display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
}
.ab-banner-left { display: flex; flex-direction: column; gap: 8px; }
.ab-stats-row { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12.5px; color: var(--ui-text-soft); }
.ab-banner-actions, .ab-subtabs { display: flex; gap: 8px; flex-wrap: wrap; }

.ab-empty-box {
  text-align: center;
  padding: 40px 20px;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  align-items: center;
}

.ab-rule-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 14px;
}

.ab-rule-card { background: var(--surface2); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; transition: transform 0.16s ease, border-color 0.16s ease; }
.ab-rule-card:hover { border-color: var(--brand); transform: translateY(-2px); }
.ab-rule-card.paused { opacity: 0.72; }
.ab-rule-poster { position: relative; aspect-ratio: 2 / 3; background: var(--bg-sunken); overflow: hidden; }
.ab-rule-poster img, .ab-cal-poster img { width: 100%; height: 100%; object-fit: cover; }
.ab-rule-poster-ph { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; font-size: 38px; }
.ab-season-badge { position: absolute; top: 8px; left: 8px; padding: 2px 7px; border-radius: 6px; background: rgba(14, 165, 233, 0.9); color: #fff; font-size: 11px; font-weight: 700; }
.ab-day-badge { position: absolute; top: 8px; right: 8px; padding: 2px 7px; border-radius: 6px; background: rgba(15, 23, 42, 0.84); color: #e2e8f0; font-size: 11px; }
.ab-paused-mask { position: absolute; inset: 0; background: rgba(0, 0, 0, 0.55); display: flex; align-items: center; justify-content: center; font-size: 14px; font-weight: 700; color: #fbbf24; }

.ab-rule-poster.playable, .ab-cal-poster.playable, .ab-rule-title.clickable { cursor: pointer; }
.ab-play-overlay {
  position: absolute; inset: auto 8px 8px auto; padding: 3px 9px; border-radius: 999px;
  background: rgba(14, 165, 233, 0.92); color: #fff; font-size: 11px; font-weight: 700;
  opacity: 0.92; transition: transform 0.15s ease;
}
.ab-rule-poster.playable:hover .ab-play-overlay { transform: scale(1.06); }
.ab-rule-body { padding: 10px; display: flex; flex-direction: column; gap: 6px; flex: 1; }
.ab-rule-title { font-size: 13.5px; font-weight: 700; color: var(--ui-text-bright); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ab-rule-meta { display: flex; gap: 4px; flex-wrap: wrap; }
.ab-rule-progress { font-size: 12px; color: var(--muted); }
.ab-rule-actions { display: flex; flex-direction: column; gap: 6px; margin-top: auto; padding-top: 6px; }
.ab-rule-actions-main { display: flex; gap: 6px; }
.ab-rule-actions-main > button { flex: 1; white-space: nowrap; justify-content: center; }
.ab-rule-actions-sub { display: grid; grid-template-columns: repeat(5, 1fr); gap: 5px; }
.ab-rule-actions-sub > button { justify-content: center; }
.ab-cal-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(165px, 1fr)); gap: 12px; }
.ab-cal-card { background: var(--surface2); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }
.ab-cal-poster { position: relative; aspect-ratio: 2 / 3; background: var(--bg-sunken); overflow: hidden; }
.ab-cal-rating { position: absolute; bottom: 6px; right: 6px; padding: 1px 6px; border-radius: 5px; background: rgba(15, 23, 42, 0.85); color: #fbbf24; font-size: 11px; font-weight: 700; }
.ab-cal-lib { position: absolute; top: 6px; left: 6px; padding: 1px 6px; border-radius: 5px; background: rgba(34, 197, 94, 0.88); color: #052e16; font-size: 10.5px; font-weight: 700; }
.ab-cal-info { padding: 8px; display: flex; flex-direction: column; gap: 4px; flex: 1; }
.ab-cal-btns { display: flex; gap: 5px; margin-top: auto; padding-top: 4px; }
.ab-cal-btns > button { flex: 1; justify-content: center; padding: 4px 6px; font-size: 11.5px; white-space: nowrap; }
.ab-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.ab-form-grid > label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--ui-text-soft); }
@media (max-width: 640px) { .ab-form-grid { grid-template-columns: 1fr; } }
</style>
