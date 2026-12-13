import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router';

export const VALID_TABS = ['photos', 'videos', 'movies', 'wall', 'hub', 'studio3d', 'duplicates', 'trash', 'settings'] as const;
export type ValidTab = (typeof VALID_TABS)[number];

const ACTIVE_TAB_KEY = 'spatial_album_active_tab';

function readStoredTab(): ValidTab {
  try {
    const raw = localStorage.getItem(ACTIVE_TAB_KEY) || '';
    if ((VALID_TABS as readonly string[]).includes(raw)) {
      return raw as ValidTab;
    }
  } catch {}
  return 'photos';
}

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: () => `/${readStoredTab()}` },
  {
    path: '/photos',
    name: 'photos',
    component: () => import('../components/PhotoBrowser.vue'),
    props: { mediaTypePreset: 'all' },
  },
  {
    path: '/videos',
    name: 'videos',
    component: () => import('../components/PhotoBrowser.vue'),
    props: { mediaTypePreset: 'video' },
  },
  {
    path: '/movies',
    name: 'movies',
    component: () => import('../components/MoviesWallView.vue'),
  },
  {
    path: '/wall',
    name: 'wall',
    component: () => import('../components/movies/VideoWallView.vue'),
  },
  {
    path: '/hub',
    name: 'hub',
    component: () => import('../components/MediaHubView.vue'),
  },
  {
    path: '/studio3d',
    name: 'studio3d',
    component: () => import('../components/Compute3DView.vue'),
  },
  {
    path: '/duplicates',
    name: 'duplicates',
    component: () => import('../components/DuplicatesView.vue'),
  },
  {
    path: '/trash',
    name: 'trash',
    component: () => import('../components/TrashView.vue'),
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('../components/SettingsView.vue'),
  },
  { path: '/:pathMatch(.*)*', redirect: '/photos' },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

router.afterEach((to) => {
  const name = typeof to.name === 'string' ? to.name : '';
  if ((VALID_TABS as readonly string[]).includes(name)) {
    try {
      localStorage.setItem(ACTIVE_TAB_KEY, name);
    } catch {}
  }
});
