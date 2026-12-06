<script setup lang="ts">
defineProps<{
  visible: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
}>();
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box">
      <div class="modal-header">
        <span>⌨️ 空间相册键盘快捷键与操作指南</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="help-grid">
        <div><span class="kbd">←</span> / <span class="kbd">→</span> 上/下一张照片</div>
        <div><span class="kbd">Space</span> / 单击查看大图预览</div>
        <div><span class="kbd">双击大图</span> 1:1 像素与自适应切换</div>
        <div><span class="kbd">滚轮</span> 切换图片 / 连续平滑缩放</div>
        <div><span class="kbd">Q</span> / <span class="kbd">E</span> 逆时针 / 顺时针旋转 90°</div>
        <div><span class="kbd">I</span> 开启 / 关闭 EXIF 信息面板</div>
        <div><span class="kbd">S</span> 收藏 / 取消收藏当前照片</div>
        <div><span class="kbd">Del</span> 移入回收站 / 彻底删除</div>
        <div><span class="kbd">Shift+Del</span> 跳过回收站彻底物理销毁</div>
        <div><span class="kbd">Ctrl+Z</span> 撤销刚执行的删除操作</div>
        <div><span class="kbd">Ctrl+A</span> 全选当前页面已加载照片</div>
        <div><span class="kbd">Esc</span> 关闭大图 / 清空勾选</div>
      </div>

      <div style="font-size: 12px; color: var(--muted); border-top: 1px solid var(--border); padding-top: 10px;">
        💡 <strong>技巧提示：</strong>开启右上角「鼠标框选」后，可在相册网格中任意按住左键拖拽大范围矩形框选；鼠标拖拽选中照片至屏幕底部还可直接移入回收站。
      </div>
    </div>
  </div>
</template>
