<script setup lang="ts">
import { ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const emit = defineEmits<{
  (e: 'search-codes', codesQuery: string): void;
}>();

const { showToast } = useToast();

const rawInput = ref('');
const parsing = ref(false);
const parsedCodes = ref<string[]>([]);
const blockedWarning = ref('');

const JABLE_CONSOLE_SNIPPET = `(() => {
  let found = [];
  document.querySelectorAll('a').forEach(a => {
    let url = a.getAttribute('href') || a.href || '';
    let m = url.match(/\\/videos?\\/([a-zA-Z0-9-_]+)/i);
    if (m && m[1] && m[1].length >= 4) found.push(m[1]);
  });
  if (found.length === 0) {
    let matches = document.documentElement.innerHTML.match(/[a-zA-Z]{2,6}[-_]\\d{3,5}/g) || [];
    found.push(...matches);
  }
  let list = [...new Set(found.map(x => {
    x = x.toUpperCase();
    let m = x.match(/^([A-Z]{2,6})(\\d{3,5})$/);
    return m ? \`\${m[1]}-\${m[2]}\` : x;
  }))];
  let ignore = new Set(['1080P', '720P', '4K', 'UTF-8', 'WIDTH', 'HEIGHT', 'MODELS', 'ACTORS']);
  list = list.filter(x => !ignore.has(x) && x.length >= 5);
  if (list.length > 0) copy(list.join('\\n'));
  return list;
})();`;

async function handleParse() {
  const txt = rawInput.value.trim();
  if (!txt) return showToast('请先输入网页 URL、HTML 源码或包含番号的文本', 'warn');
  parsing.value = true;
  blockedWarning.value = '';
  try {
    const isSingleUrl = /^https?:\/\/\S+$/i.test(txt);
    const res = await api.hubParseCodes(isSingleUrl ? { url: txt } : { text: txt });
    if (!res.success) {
      if (res.blocked) blockedWarning.value = res.error || '目标网页存在 Cloudflare 人机盾';
      throw new Error(res.error || '提取失败');
    }
    parsedCodes.value = res.codes || [];
    showToast(`成功提取并规整 ${parsedCodes.value.length} 个番号`, parsedCodes.value.length ? 'ok' : 'info');
  } catch (err: any) {
    showToast('提取失败: ' + err.message, 'error');
  } finally {
    parsing.value = false;
  }
}

async function pasteFromClipboard() {
  try {
    const clip = await navigator.clipboard.readText();
    if (!clip.trim()) return showToast('系统剪贴板为空', 'info');
    rawInput.value = clip;
    await handleParse();
  } catch {
    showToast('无法直接读取浏览器剪贴板，请按 Ctrl+V 手动粘贴到下方输入框', 'warn');
  }
}

async function copySnippet() {
  try {
    await navigator.clipboard.writeText(JABLE_CONSOLE_SNIPPET);
    showToast('已复制浏览器 Console 提取脚本（按 F12 -> Console 粘贴回车即可提取整页番号）', 'ok');
  } catch {
    showToast('复制失败', 'error');
  }
}
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <div>
          <strong style="color: var(--ui-text-bright); font-size: 14px;">✂️ 网页 / URL / 文本 / 剪贴板番号智能嗅探</strong>
          <div class="meta">支持直接粘贴网页链接 (如 x18r)、浏览器 Ctrl+A 复制文本、或 HTML 源码，自动规整为标准格式</div>
        </div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button class="btn-sm" @click="copySnippet">📋 复制 Jable Console 脚本</button>
          <button class="btn-sm" @click="pasteFromClipboard">📋 读取剪贴板并提取</button>
        </div>
      </div>

      <textarea
        v-model="rawInput"
        rows="5"
        placeholder="粘贴网页 URL（如 https://x18r.com/...）、网页源码或混合文本（如 cawd980, prwf_010, FC2-1234567）..."
        style="width: 100%; padding: 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface2); color: var(--ui-text-bright); font-family: monospace; font-size: 12px;"
      ></textarea>

      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <span v-if="blockedWarning" style="font-size: 12px; color: #fde68a;">
          ⚠️ {{ blockedWarning }}
        </span>
        <span v-else class="meta">自动识别标准番号、FC2-PPV 与一本道/加勒比数字番号</span>
        <button class="primary btn-sm" :disabled="parsing" @click="handleParse">
          {{ parsing ? '⏳ 嗅探中...' : '🔍 提取规整番号' }}
        </button>
      </div>
    </div>

    <div v-if="parsedCodes.length" class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <strong style="color: var(--ui-text-strong);">🎯 已提取 {{ parsedCodes.length }} 个番号（点击单个即可检索）：</strong>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button class="btn-sm" @click="emit('search-codes', parsedCodes.slice(0, 15).join(' '))">
            🚀 批量检索前 {{ Math.min(parsedCodes.length, 15) }} 个
          </button>
          <button class="btn-sm" @click="rawInput = parsedCodes.join('\n')">转为纯列表</button>
        </div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button
          v-for="c in parsedCodes"
          :key="c"
          class="btn-sm"
          style="background: var(--surface2);"
          @click="emit('search-codes', c)"
        >
          {{ c }} 🔍
        </button>
      </div>
    </div>
  </div>
</template>
