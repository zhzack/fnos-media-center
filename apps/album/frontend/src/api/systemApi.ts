import type { DiskItem, FolderItem, LibraryItem, MountItem } from '../types';
import { apiRequest, postJson } from './http';

/** System settings, disks/mounts, background task center, and 3D compute nodes. */
export const systemApi = {
  getSystemDisks: () => apiRequest<{ disks: DiskItem[] }>('/api/v1/storage/disks'),

  browseDirectory: (path: string = '') =>
    apiRequest<{
      current_path: string;
      parent_path: string;
      folders: FolderItem[];
      writable?: boolean;
    }>(`/api/v1/storage/browse?path=${encodeURIComponent(path)}`),

  getMounts: () => apiRequest<{ mounts: MountItem[] }>('/api/v1/mounts'),

  createMount: (data: {
    label: string;
    mount_type: string;
    remote_target: string;
    username?: string;
    password?: string;
    options?: string;
    auto_mount?: boolean;
    perform_mount_now?: boolean;
  }) => postJson<{ mount: MountItem }>('/api/v1/mounts', data),

  mountTarget: (mountId: string) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/mount`, { method: 'POST' }),

  updateMount: (
    mountId: string,
    payload: {
      label?: string;
      mount_type?: string;
      remote_target?: string;
      username?: string;
      password?: string;
      options?: string;
      auto_mount?: boolean;
      remount?: boolean;
    }
  ) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  unmountTarget: (mountId: string) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/unmount`, { method: 'POST' }),

  deleteMount: (mountId: string) =>
    apiRequest<{ deleted: boolean; mount_id: string }>(`/api/v1/mounts/${encodeURIComponent(mountId)}`, {
      method: 'DELETE',
    }),

  addMountAsLibrary: (mountId: string, label?: string) =>
    postJson<{ library: LibraryItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/add-library`, { label }),

  getSettings: () => apiRequest<{ settings: any }>('/api/v1/settings'),

  updateSettings: (patch: Record<string, any>) =>
    apiRequest<{ settings: any }>('/api/v1/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),

  getTasks: () => apiRequest<{ running_count: number; items: any[] }>('/api/v1/tasks'),

  getTask: (taskId: string) => apiRequest<{ task: any }>(`/api/v1/tasks/${encodeURIComponent(taskId)}`),

  cancelTask: (taskId: string) =>
    apiRequest(`/api/v1/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),

  clearFinishedTasks: () => apiRequest('/api/v1/tasks', { method: 'DELETE' }),

  getComputeNodes: () => apiRequest<{ nodes: any[]; jobs: any[] }>('/api/v1/nodes'),

  createBootstrapToken: (payload: { node_name: string; platform: string; work_dir: string }) =>
    postJson<{ token: string; bash_cmd: string; ps1_cmd: string }>('/api/v1/nodes/bootstrap-token', payload),

  provisionNodeSsh: (payload: {
    name: string;
    host: string;
    ssh_port: number;
    username: string;
    password: string;
    platform: string;
    work_dir: string;
    auto_install_deps: boolean;
  }) => postJson<{ node: any; logs: string }>('/api/v1/nodes/provision', payload),

  probeComputeNode: (nodeId: string) =>
    apiRequest<{ node: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/probe`, { method: 'POST' }),

  deleteComputeNode: (nodeId: string) =>
    apiRequest(`/api/v1/nodes/${encodeURIComponent(nodeId)}`, { method: 'DELETE' }),

  run3dFromPhoto: (nodeId: string, photo_id: number, title: string = '') =>
    postJson<{ job: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/run-3d-photo`, { photo_id, title }),

  run3dFromUpload: (nodeId: string, file: File, title: string = '') => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', title);
    return apiRequest<{ job: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/run-3d-upload`, {
      method: 'POST',
      body: fd,
    });
  },
};
