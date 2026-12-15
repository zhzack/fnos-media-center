import type { MovieItem } from '../types';

export interface QuickDestination {
  tab: string;
  label: string;
  hint: string;
  keys: string;
}

export const QUICK_DESTINATIONS: QuickDestination[] = [
  { tab: 'movies', label: '影视墙', hint: '电影 / 剧集 / 动漫 / 收藏', keys: '影视 电影 剧集 movie movies cinema' },
  { tab: 'hub', label: '搜片与追番', hint: '万能搜片 / AutoBangumi / 下载队列', keys: '搜片 下载 追番 hub bangumi' },
  { tab: 'photos', label: '空间相册', hint: '照片与时间轴浏览', keys: '相册 照片 photo photos' },
  { tab: 'videos', label: '自拍视频', hint: '视频剪辑与列表', keys: '自拍 视频 video videos' },
  { tab: 'studio3d', label: '3D 重建与算力', hint: '高斯重建 / 算力节点', keys: '3d 算力 重建 studio' },
  { tab: 'duplicates', label: '重复查重', hint: 'MD5 / 副本识别清理', keys: '查重 重复 dup duplicates' },
  { tab: 'trash', label: '回收站', hint: '已删除媒体恢复与清空', keys: '回收站 删除 trash' },
  { tab: 'settings', label: '系统设置', hint: '播放偏好 / 代理 / 存储挂载', keys: '设置 配置 settings' },
];

export function filterDestinations(query: string): QuickDestination[] {
  const q = query.trim().toLowerCase();
  if (!q) return QUICK_DESTINATIONS;
  return QUICK_DESTINATIONS.filter(
    (d) => d.label.toLowerCase().includes(q) || d.keys.includes(q) || d.hint.toLowerCase().includes(q),
  );
}

/** Extract unique actors/directors matching the search query from matched local movies. */
export function extractMatchingActors(
  movies: Pick<MovieItem, 'actors' | 'director'>[],
  query: string,
  limit = 4,
): string[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const hits: string[] = [];
  const seen = new Set<string>();
  for (const m of movies) {
    const names = [
      ...(m.actors || []),
      ...String(m.director || '').split(/[,/]/).map((s) => s.trim()),
    ];
    for (const raw of names) {
      const name = String(raw || '').trim();
      if (!name || seen.has(name.toLowerCase())) continue;
      if (name.toLowerCase().includes(q)) {
        seen.add(name.toLowerCase());
        hits.push(name);
        if (hits.length >= limit) return hits;
      }
    }
  }
  return hits;
}
