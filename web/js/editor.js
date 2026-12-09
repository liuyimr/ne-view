/* 大屏可视化编辑器：组件库拖拽 → 画布绝对定位 → 属性面板 → 保存到后端 */
(function () {
  const { createApp } = Vue;

  const DESIGN_W = 1920, DESIGN_H = 1080;
  const MIN_W = 80, MIN_H = 48;
  const SNAP = 6;

  const LIB = [
    { type: 'kpi', name: '数字卡片', icon: '▣', w: 380, h: 150, options: { unit: '', color: '#22d3ee', decimals: 0 } },
    { type: 'line', name: '趋势曲线', icon: '↗', w: 560, h: 300, options: {} },
    { type: 'bar', name: '柱状对比', icon: '▮', w: 500, h: 300, options: {} },
    { type: 'pie', name: '环形占比', icon: '◕', w: 380, h: 300, options: {} },
    { type: 'gauge', name: '仪表盘', icon: '◎', w: 340, h: 300, options: { min: 0, max: 100 } },
    { type: 'table', name: '数据表格', icon: '▤', w: 560, h: 330, options: {} },
    { type: 'control', name: '点位控制', icon: '⏻', w: 460, h: 260, options: {} },
    { type: 'alarms', name: '实时报警', icon: '⚠', w: 460, h: 260, options: {} },
    { type: 'status', name: '设备状态', icon: '⬡', w: 460, h: 170, options: {} },
    { type: 'text', name: '文字标题', icon: 'T', w: 520, h: 100, options: { font: 34, color: '#eafcff' } }
  ];

  const TYPES = {
    kpi: '数字卡片', line: '趋势曲线', bar: '柱状对比', pie: '环形占比', gauge: '仪表盘',
    table: '数据表格', control: '点位控制', alarms: '实时报警', status: '设备状态', text: '文字标题'
  };

  createApp({
    data() {
      return {
        LIB, HANDLES: ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'],
        logoOk: true,
        token: localStorage.getItem('ned_token') || '',
        needLogin: false,
        login: { username: 'admin', password: '', err: '' },
        screens: [], screenId: 1,
        screen: { name: '主屏', title: '', subtitle: '', options: { rotate: 0 } },
        widgets: [], selId: null, origIds: new Set(),
        tags: [], devices: [], tagSearch: '', settings: {},
        dirty: false, saving: false,
        zoom: 1, dpr: 1,
        past: [], future: [],
        drag: null, dragType: '', guides: { v: null, h: null },
        tmpId: -1,
        toast: { msg: '', type: '' }
      };
    },
    computed: {
      sel() { return this.widgets.find((w) => w.id === this.selId) || null; },
      canUndo() { return this.past.length > 0; },
      canRedo() { return this.future.length > 0; },
      boxStyle() {
        return { width: DESIGN_W * this.zoom + 'px', height: DESIGN_H * this.zoom + 'px' };
      },
      canvasStyle() {
        return { transform: `scale(${this.zoom})` };
      },
      tagGroups() {
        const q = this.tagSearch.trim().toLowerCase();
        const writableOnly = this.sel && this.sel.type === 'control';
        const groups = {};
        this.tags.forEach((t) => {
          if (writableOnly && !t.writable) return;
          if (q) {
            const hay = `${t.name} ${t.address} ${t.unit || ''}`.toLowerCase();
            if (!hay.includes(q) && !this.deviceName(t.device_id).toLowerCase().includes(q)) return;
          }
          const dev = this.deviceName(t.device_id) || '未分组';
          (groups[dev] = groups[dev] || []).push(t);
        });
        return Object.entries(groups).map(([device, tags]) => ({ device, tags }));
      },
      pickedTags() {
        const ids = (this.sel && this.sel.tags) || [];
        return ids.map((id) => this.tags.find((t) => t.id === id)).filter(Boolean);
      }
    },
    methods: {
      typeName(t) { return TYPES[t] || t || '组件'; },
      deviceName(id) {
        const d = this.devices.find((x) => x.id === id);
        return d ? d.name : '';
      },
      byId(id) { return this.widgets.find((w) => w.id === id); },
      needsTags(type) { return ['kpi', 'line', 'bar', 'pie', 'gauge', 'table', 'control'].includes(type); },
      wStyle(w) {
        return {
          left: (w.px_x || 0) + 'px', top: (w.px_y || 0) + 'px',
          width: (w.px_w || 240) + 'px', height: (w.px_h || 130) + 'px',
          zIndex: 2 + (w.z || 0)
        };
      },

      /* ---------------- 与后端交互 ---------------- */
      async api(path, opts) {
        const o = Object.assign({ headers: {} }, opts || {});
        o.headers = Object.assign({}, o.headers);
        if (this.token) o.headers.Authorization = 'Bearer ' + this.token;
        if (o.body && typeof o.body !== 'string') {
          o.headers['Content-Type'] = 'application/json';
          o.body = JSON.stringify(o.body);
        }
        const res = await fetch(path, o);
        if (res.status === 401) {
          this.token = '';
          localStorage.removeItem('ned_token');
          this.needLogin = true;
          throw new Error('登录已过期，请重新登录');
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || ('请求失败 ' + res.status));
        return data;
      },
      async doLogin() {
        this.login.err = '';
        try {
          const res = await fetch('/api/login', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: this.login.username.trim(), password: this.login.password, days: 30 })
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '登录失败');
          this.token = data.token;
          localStorage.setItem('ned_token', data.token);
          localStorage.setItem('ned_user', data.username);
          this.needLogin = false;
          this.login.password = '';
          this.toastMsg('登录成功，可以保存了', 'ok');
        } catch (e) {
          this.login.err = e.message || '登录失败';
        }
      },
      async checkToken() {
        if (!this.token) { this.needLogin = true; return; }
        try {
          const r = await fetch('/api/me', { headers: { Authorization: 'Bearer ' + this.token } });
          if (!r.ok) throw new Error('expired');
        } catch (e) {
          this.token = '';
          localStorage.removeItem('ned_token');
          this.needLogin = true;
        }
      },
      async loadMeta() {
        const [scr, tags, devs, st] = await Promise.all([
          this.api('/api/screens'), this.api('/api/tags'),
          this.api('/api/devices'), this.api('/api/settings')
        ]);
        this.screens = scr.screens || [];
        this.tags = tags.tags || tags || [];
        this.devices = devs.devices || devs || [];
        this.settings = (st && st.settings) || st || {};
        if (!this.screens.length) {
          this.screens = [{ id: 1, name: '主屏' }];
        }
      },
      async loadScreen(id) {
        const s = await this.api('/api/screen?screen_id=' + id);
        this.screenId = id;
        const opt = Object.assign({ rotate: 0, cols: 12, rows: 8 }, s.options || {});
        this.screen = {
          id: s.id || id, name: s.name || '主屏', title: s.title || '',
          subtitle: s.subtitle || '', options: opt
        };
        this.widgets = (s.widgets || []).map((w) => ({
          id: w.id, type: w.type, title: w.title || '', subtitle: w.subtitle || '',
          tags: Array.isArray(w.tags) ? w.tags.slice() : [],
          options: Object.assign({}, w.options || {}),
          px_x: Number(w.px_x) || 0, px_y: Number(w.px_y) || 0,
          px_w: Number(w.px_w) || 240, px_h: Number(w.px_h) || 130,
          z: Number(w.z) || 0
        }));
        this.origIds = new Set(this.widgets.map((w) => w.id));
        this.selId = null;
        this.past = []; this.future = [];
        this.dirty = false;
        const u = new URL(location.href);
        u.searchParams.set('screen', String(id));
        history.replaceState(null, '', u.toString());
      },
      async switchScreen(id) {
        if (id === this.screenId) return;
        if (this.dirty && !confirm('当前屏幕有未保存的修改，确定切换？')) return;
        try { await this.loadScreen(id); } catch (e) { this.toastMsg(e.message, 'err'); }
      },
      async newScreen() {
        if (this.dirty && !confirm('当前屏幕有未保存的修改，确定新建？')) return;
        try {
          const r = await this.api('/api/screens', { method: 'POST', body: { name: '第 ' + (this.screens.length + 1) + ' 屏', title: this.screen.title, options: { rotate: 0, cols: 12, rows: 8 } } });
          await this.loadMeta();
          await this.loadScreen(r.id);
          this.toastMsg('已新建屏幕，记得保存', 'ok');
        } catch (e) { this.toastMsg(e.message, 'err'); }
      },
      async duplicateScreen() {
        try {
          const r = await this.api(`/api/screens/${this.screenId}/duplicate`, { method: 'POST' });
          await this.loadMeta();
          await this.loadScreen(r.id);
          this.toastMsg('已复制当前屏幕', 'ok');
        } catch (e) { this.toastMsg(e.message, 'err'); }
      },
      async removeScreen() {
        if (this.screens.length <= 1) { this.toastMsg('至少要保留一个屏幕', 'err'); return; }
        if (!confirm(`删除屏幕「${this.screen.name}」及其全部组件？`)) return;
        try {
          await this.api('/api/screens/' + this.screenId, { method: 'DELETE' });
          await this.loadMeta();
          await this.loadScreen(this.screens[0].id);
          this.toastMsg('已删除', 'ok');
        } catch (e) { this.toastMsg(e.message, 'err'); }
      },
      async save() {
        if (this.saving) return;
        this.saving = true;
        try {
          await this.api('/api/screen/' + this.screenId, {
            method: 'PUT',
            body: {
              name: this.screen.name || '主屏', title: this.screen.title || '',
              subtitle: this.screen.subtitle || '',
              options: this.screen.options || {}, sort: this.screens.find((s) => s.id === this.screenId)?.sort || 0
            }
          });
          const alive = new Set(this.widgets.filter((w) => w.id > 0).map((w) => w.id));
          for (const id of this.origIds) {
            if (!alive.has(id)) await this.api('/api/widgets/' + id, { method: 'DELETE' });
          }
          for (const w of this.widgets) {
            const body = {
              screen_id: this.screenId, type: w.type, title: w.title || '', subtitle: w.subtitle || '',
              tags: w.tags || [], options: w.options || {}, x: 0, y: 0, w: 1, h: 1,
              px_x: Math.round(w.px_x), px_y: Math.round(w.px_y),
              px_w: Math.round(w.px_w), px_h: Math.round(w.px_h), z: w.z || 0, sort: 0
            };
            if (w.id > 0) {
              await this.api('/api/widgets/' + w.id, { method: 'PUT', body });
            } else {
              const r = await this.api('/api/widgets', { method: 'POST', body });
              w.id = r.id;
            }
          }
          this.origIds = new Set(this.widgets.map((w) => w.id));
          this.dirty = false;
          this.past = []; this.future = [];
          this.toastMsg('已保存，大屏端会自动刷新', 'ok');
        } catch (e) {
          this.toastMsg(e.message || '保存失败', 'err');
        } finally {
          this.saving = false;
        }
      },
      preview() {
        window.open('/?screen=' + this.screenId, 'ne-preview');
      },

      /* ---------------- 撤销 / 重做 ---------------- */
      state() {
        return JSON.stringify({ widgets: this.widgets, screen: this.screen });
      },
      snap() {
        this.past.push(this.state());
        if (this.past.length > 80) this.past.shift();
        this.future = [];
        this.dirty = true;
      },
      applyState(json) {
        const s = JSON.parse(json);
        this.widgets = s.widgets;
        this.screen = s.screen;
        this.dirty = true;
        if (!this.byId(this.selId)) this.selId = null;
      },
      undo() {
        if (!this.past.length) return;
        this.future.push(this.state());
        this.applyState(this.past.pop());
      },
      redo() {
        if (!this.future.length) return;
        this.past.push(this.state());
        this.applyState(this.future.pop());
      },

      /* ---------------- 新建 / 选择 / 删除 ---------------- */
      select(w) { this.selId = w ? w.id : null; },
      defaultOptions(type) {
        const lib = LIB.find((l) => l.type === type);
        return Object.assign({}, (lib && lib.options) || {});
      },
      createWidget(type, x, y) {
        const lib = LIB.find((l) => l.type === type) || { w: 380, h: 200 };
        const w = {
          id: this.tmpId--, type,
          title: TYPES[type] || '组件', subtitle: '',
          tags: [], options: this.defaultOptions(type),
          px_x: Math.max(0, Math.min(DESIGN_W - lib.w, Math.round(x))),
          px_y: Math.max(92, Math.min(DESIGN_H - lib.h, Math.round(y))),
          px_w: lib.w, px_h: lib.h, z: 0
        };
        return w;
      },
      addWidgetAt(type, cx, cy) {
        this.snap();
        const lib = LIB.find((l) => l.type === type) || { w: 380, h: 200 };
        const w = this.createWidget(type, cx - lib.w / 2, cy - lib.h / 2);
        w.z = this.widgets.reduce((m, x) => Math.max(m, x.z || 0), 0) + 1;
        this.widgets.push(w);
        this.selId = w.id;
      },
      addWidget(t) {
        this.addWidgetAt(t.type, DESIGN_W / 2, 300 + (this.widgets.length % 5) * 40);
      },
      onDragStart(e, t) {
        this.dragType = t.type;
        e.dataTransfer.setData('text/plain', t.type);
        e.dataTransfer.effectAllowed = 'copy';
      },
      onDrop(e) {
        const type = e.dataTransfer.getData('text/plain') || this.dragType;
        if (!type) return;
        const rect = this.$refs.canvas.getBoundingClientRect();
        const x = (e.clientX - rect.left) / this.zoom;
        const y = (e.clientY - rect.top) / this.zoom;
        this.addWidgetAt(type, x, y);
        this.dragType = '';
      },
      removeWidget() {
        if (!this.sel) return;
        this.snap();
        this.widgets = this.widgets.filter((w) => w.id !== this.selId);
        this.selId = null;
      },
      duplicateWidget() {
        if (!this.sel) return;
        this.snap();
        const c = JSON.parse(JSON.stringify(this.sel));
        c.id = this.tmpId--;
        c.px_x = Math.min(DESIGN_W - c.px_w, c.px_x + 24);
        c.px_y = Math.min(DESIGN_H - c.px_h, c.px_y + 24);
        c.z = (this.sel.z || 0) + 1;
        this.widgets.push(c);
        this.selId = c.id;
      },
      bringForward() {
        if (!this.sel) return;
        this.snap();
        this.sel.z = (this.sel.z || 0) + 1;
      },
      sendBackward() {
        if (!this.sel) return;
        this.snap();
        this.sel.z = Math.max(0, (this.sel.z || 0) - 1);
      },
      centerH() {
        if (!this.sel) return;
        this.snap();
        this.sel.px_x = Math.round((DESIGN_W - this.sel.px_w) / 2);
      },

      /* ---------------- 拖动 / 缩放 ---------------- */
      startMove(e, w) {
        if (e.button !== 0) return;
        this.select(w);
        this.drag = {
          mode: 'move', id: w.id, sx: e.clientX, sy: e.clientY,
          ox: w.px_x, oy: w.px_y, ow: w.px_w, oh: w.px_h, moved: false
        };
        window.addEventListener('mousemove', this.onMove);
        window.addEventListener('mouseup', this.onUp);
      },
      startResize(e, w, handle) {
        if (e.button !== 0) return;
        this.select(w);
        this.drag = {
          mode: 'resize', handle, id: w.id, sx: e.clientX, sy: e.clientY,
          ox: w.px_x, oy: w.px_y, ow: w.px_w, oh: w.px_h, moved: false
        };
        window.addEventListener('mousemove', this.onMove);
        window.addEventListener('mouseup', this.onUp);
      },
      onMove(e) {
        const d = this.drag;
        if (!d) return;
        const w = this.byId(d.id);
        if (!w) return;
        const dx = (e.clientX - d.sx) / this.zoom;
        const dy = (e.clientY - d.sy) / this.zoom;
        if (!d.moved) {
          if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return;
          d.moved = true;
          this.snap();          /* 真正开始移动时才记一次撤销点 */
        }
        if (d.mode === 'move') {
          let nx = d.ox + dx;
          let ny = d.oy + dy;
          const snapped = this.applySnap(w, nx, ny);
          w.px_x = Math.round(Math.max(0, Math.min(DESIGN_W - w.px_w, snapped.x)));
          w.px_y = Math.round(Math.max(0, Math.min(DESIGN_H - w.px_h, snapped.y)));
        } else {
          let x = d.ox, y = d.oy, ww = d.ow, hh = d.oh;
          const h = d.handle;
          if (h.includes('e')) ww = d.ow + dx;
          if (h.includes('s')) hh = d.oh + dy;
          if (h.includes('w')) { ww = d.ow - dx; x = d.ox + dx; }
          if (h.includes('n')) { hh = d.oh - dy; y = d.oy + dy; }
          if (ww < MIN_W) { if (h.includes('w')) x = d.ox + d.ow - MIN_W; ww = MIN_W; }
          if (hh < MIN_H) { if (h.includes('n')) y = d.oy + d.oh - MIN_H; hh = MIN_H; }
          if (x < 0) { ww += x; x = 0; }
          if (y < 0) { hh += y; y = 0; }
          if (x + ww > DESIGN_W) ww = DESIGN_W - x;
          if (y + hh > DESIGN_H) hh = DESIGN_H - y;
          w.px_x = Math.round(x); w.px_y = Math.round(y);
          w.px_w = Math.round(Math.max(MIN_W, ww)); w.px_h = Math.round(Math.max(MIN_H, hh));
        }
        this.dirty = true;
      },
      applySnap(w, nx, ny) {
        const others = this.widgets.filter((o) => o.id !== w.id);
        const xs = [20, 960, 1900];
        const ys = [92, 540, 1060];
        others.forEach((o) => {
          xs.push(o.px_x, o.px_x + o.px_w / 2, o.px_x + o.px_w);
          ys.push(o.px_y, o.px_y + o.px_h / 2, o.px_y + o.px_h);
        });
        const selfX = [nx, nx + w.px_w / 2, nx + w.px_w];
        const selfY = [ny, ny + w.px_h / 2, ny + w.px_h];
        let bestX = SNAP + 1, gx = null, adjX = 0;
        xs.forEach((line) => {
          selfX.forEach((s) => {
            const diff = line - s;
            if (Math.abs(diff) < Math.abs(bestX)) { bestX = Math.abs(diff); gx = line; adjX = diff; }
          });
        });
        let bestY = SNAP + 1, gy = null, adjY = 0;
        ys.forEach((line) => {
          selfY.forEach((s) => {
            const diff = line - s;
            if (Math.abs(diff) < Math.abs(bestY)) { bestY = Math.abs(diff); gy = line; adjY = diff; }
          });
        });
        this.guides = {
          v: bestX <= SNAP ? gx : null,
          h: bestY <= SNAP ? gy : null
        };
        return {
          x: bestX <= SNAP ? nx + adjX : nx,
          y: bestY <= SNAP ? ny + adjY : ny
        };
      },
      onUp() {
        window.removeEventListener('mousemove', this.onMove);
        window.removeEventListener('mouseup', this.onUp);
        this.drag = null;
        this.guides = { v: null, h: null };
      },

      /* ---------------- 点位绑定 ---------------- */
      isPicked(id) { return !!this.sel && (this.sel.tags || []).includes(id); },
      toggleTag(t) {
        if (!this.sel) return;
        this.snap();
        const tags = this.sel.tags || (this.sel.tags = []);
        const i = tags.indexOf(t.id);
        if (this.sel.type === 'gauge') {
          this.sel.tags = i >= 0 ? [] : [t.id];
          return;
        }
        if (i >= 0) tags.splice(i, 1);
        else tags.push(t.id);
      },

      /* ---------------- 缩放 / 快捷键 ---------------- */
      fitZoom() {
        const wrap = this.$refs.wrap;
        if (!wrap) return;
        const z = Math.min((wrap.clientWidth - 48) / DESIGN_W, (wrap.clientHeight - 48) / DESIGN_H);
        this.zoom = Math.max(0.15, Math.min(1, z));
      },
      zoomStep(dir) {
        this.zoom = Math.max(0.15, Math.min(2, Math.round((this.zoom + dir * 0.1) * 100) / 100));
      },
      onKey(e) {
        const tag = (e.target && e.target.tagName) || '';
        if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return;
        const ctrl = e.ctrlKey || e.metaKey;
        if (ctrl && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? this.redo() : this.undo(); return; }
        if (ctrl && e.key.toLowerCase() === 'y') { e.preventDefault(); this.redo(); return; }
        if (ctrl && e.key.toLowerCase() === 's') { e.preventDefault(); this.save(); return; }
        if (ctrl && e.key.toLowerCase() === 'd') {
          e.preventDefault();
          if (this.sel) this.duplicateWidget();
          return;
        }
        if (!this.sel) return;
        const w = this.sel;
        const step = e.shiftKey ? 10 : 1;
        if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); this.removeWidget(); return; }
        if (e.key === 'Escape') { this.selId = null; return; }
        const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
        if (moves[e.key]) {
          e.preventDefault();
          this.snap();
          w.px_x = Math.max(0, Math.min(DESIGN_W - w.px_w, w.px_x + moves[e.key][0]));
          w.px_y = Math.max(0, Math.min(DESIGN_H - w.px_h, w.px_y + moves[e.key][1]));
        }
      },
      toastMsg(msg, type) {
        this.toast = { msg, type: type || '' };
        clearTimeout(this._tt);
        this._tt = setTimeout(() => { this.toast = { msg: '', type: '' }; }, 2600);
      },
      onBeforeUnload(e) {
        if (this.dirty) { e.preventDefault(); e.returnValue = ''; }
      }
    },
    async mounted() {
      const qs = new URLSearchParams(location.search);
      if (qs.get('token')) {
        this.token = qs.get('token');
        localStorage.setItem('ned_token', this.token);
        qs.delete('token');
        history.replaceState(null, '', location.pathname + (qs.toString() ? '?' + qs.toString() : ''));
      }
      try {
        await this.checkToken();
        await this.loadMeta();
        const q = new URLSearchParams(location.search);
        let want = parseInt(q.get('screen') || '1', 10);
        if (!this.screens.some((s) => s.id === want)) want = this.screens[0].id;
        await this.loadScreen(want);
      } catch (e) {
        this.toastMsg(e.message || '加载失败', 'err');
      }
      this.$nextTick(() => this.fitZoom());
      window.addEventListener('resize', this.fitZoom);
      window.addEventListener('keydown', this.onKey);
      window.addEventListener('beforeunload', this.onBeforeUnload);
    },
    beforeUnmount() {
      window.removeEventListener('resize', this.fitZoom);
      window.removeEventListener('keydown', this.onKey);
      window.removeEventListener('beforeunload', this.onBeforeUnload);
    }
  }).mount('#app');
})();