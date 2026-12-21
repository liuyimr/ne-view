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
    { type: 'button', name: '操作按钮', icon: '▶', w: 200, h: 120, options: { action: 'toggle', confirm: true, on_text: '停止', off_text: '启动', color: '#22d3ee', pulse_ms: 800 } },
    { type: 'lamp', name: '指示灯', icon: '●', w: 220, h: 110, options: { blink: false, states: [{ v: 0, text: '停止', color: '#64748b' }, { v: 1, text: '运行', color: '#22c55e' }] } },
    { type: 'faceplate', name: '设备面板', icon: '▤', w: 320, h: 210, options: { slots: {}, confirm: true, pulse_ms: 800, fault_nc: false } },
    { type: 'alarms', name: '实时报警', icon: '⚠', w: 460, h: 260, options: {} },
    { type: 'status', name: '设备状态', icon: '⬡', w: 460, h: 170, options: {} },
    { type: 'text', name: '文字标题', icon: 'T', w: 520, h: 100, options: { font: 34, color: '#eafcff' } }
  ];

  const TYPES = {
    kpi: '数字卡片', line: '趋势曲线', bar: '柱状对比', pie: '环形占比', gauge: '仪表盘',
    table: '数据表格', control: '点位控制', alarms: '实时报警', status: '设备状态', text: '文字标题',
    button: '操作按钮', lamp: '指示灯', faceplate: '设备面板'
  };

  /* 事件只做声明式动作链，不开放浏览器端任意脚本 */
  const EVENTS = [
    { k: 'onClick', n: '单击' },
    { k: 'onPress', n: '按下' },
    { k: 'onRelease', n: '弹起' }
  ];
  const ACTION_TYPES = [
    { k: 'write', n: '写值' },
    { k: 'pulse', n: '点动' },
    { k: 'hold', n: '按住（jog）' },
    { k: 'release', n: '松开/复位' },
    { k: 'nav', n: '切换屏幕' },
    { k: 'show', n: '显示组件' },
    { k: 'hide', n: '隐藏组件' },
    { k: 'confirm', n: '二次确认' },
    { k: 'open_url', n: '打开链接' },
    { k: 'sound', n: '声音/播报' },
    { k: 'toast', n: '提示条' },
    { k: 'delay', n: '延时等待' },
    { k: 'script', n: '执行脚本' }
  ];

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
        widgets: [], selId: null, origIds: new Set(), multiIds: [],
        tags: [], devices: [], tagSearch: '', settings: {},
        dirty: false, saving: false,
        zoom: 1, dpr: 1,
        past: [], future: [],
        drag: null, dragType: '', guides: { v: null, h: null },
        tmpId: -1,
        tplModal: false, templates: [], tplBusy: '', layersOpen: true,
        exprMsg: '',
        EVENTS, ACTION_TYPES,
        evTab: 'onClick', evMsg: '', scripts: [],
        toast: { msg: '', type: '' }
      };
    },
    computed: {
      sel() { return this.widgets.find((w) => w.id === this.selId) || null; },
      /* 多选集合：selId 是主选中项，multiIds 是 Ctrl/Shift 追加的项 */
      selIds() {
        const ids = [this.selId, ...this.multiIds].filter((id) => id !== null && id !== undefined);
        return [...new Set(ids)].filter((id) => this.widgets.some((w) => w.id === id));
      },
      isMulti() { return this.selIds.length > 1; },
      /* 图层面板：上层在前，隐藏/锁定的排到下面也保持可点 */
      layerList() {
        return this.widgets.slice().sort((a, b) => (b.z || 0) - (a.z || 0) || b.id - a.id);
      },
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
        const writableOnly = this.sel && ['control', 'button'].includes(this.sel.type);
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
      },
      /* 事件里可选的写值点位：只列允许写入的，避免配了写不进去 */
      writableTags() {
        return this.tags.filter((t) => t.writable);
      }
    },
    methods: {
      typeName(t) { return TYPES[t] || t || '组件'; },
      deviceName(id) {
        const d = this.devices.find((x) => x.id === id);
        return d ? d.name : '';
      },
      byId(id) { return this.widgets.find((w) => w.id === id); },
      needsTags(type) { return ['kpi', 'line', 'bar', 'pie', 'gauge', 'table', 'control', 'button', 'lamp'].includes(type); },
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
        try {
          const sc = await this.api('/api/scripts');
          this.scripts = sc.scripts || [];
        } catch (e) { this.scripts = []; }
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
          subtitle: s.subtitle || '', options: opt,
          allowed_roles: s.allowed_roles || ''
        };
        this.widgets = (s.widgets || []).map((w) => ({
          id: w.id, type: w.type, title: w.title || '', subtitle: w.subtitle || '',
          tags: Array.isArray(w.tags) ? w.tags.slice() : [],
          options: Object.assign({}, w.options || {}),
          px_x: Number(w.px_x) || 0, px_y: Number(w.px_y) || 0,
          px_w: Number(w.px_w) || 240, px_h: Number(w.px_h) || 130,
          z: Number(w.z) || 0,
          locked: !!w.locked, hidden: !!w.hidden, group_id: w.group_id || ''
        }));
        this.origIds = new Set(this.widgets.map((w) => w.id));
        this.selId = null;
        this.multiIds = [];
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
      /* 保存前清洗动作链：剔除没填完的空动作，避免大屏端点到一条空提示 */
      cleanEvents(opts) {
        const o = JSON.parse(JSON.stringify(opts || {}));
        const ev = o.events;
        if (!ev || typeof ev !== 'object') return o;
        for (const k of Object.keys(ev)) {
          const list = Array.isArray(ev[k]) ? ev[k] : [];
          ev[k] = list.filter((a) => {
            if (!a || !ACTION_TYPES.some((t) => t.k === a.act)) return false;
            if (a.act === 'toast') return String(a.text || '').trim() !== '';
            if (a.act === 'sound') return a.kind === 'beep' || String(a.text || '').trim() !== '';
            if (['write', 'pulse', 'hold', 'release'].includes(a.act)) return !!a.tag;
            if (a.act === 'nav') {
              if (!a.screen) return false;
              const p = String(a.params || '').trim();
              if (p) a.params = p; else delete a.params;
              return true;
            }
            if (a.act === 'show' || a.act === 'hide') return !!a.widget;
            if (a.act === 'open_url') return String(a.url || '').trim() !== '';
            if (a.act === 'script') return !!a.id;
            if (a.act === 'delay') return Number(a.ms) > 0;
            return true;
          });
          if (!ev[k].length) delete ev[k];
        }
        if (!Object.keys(ev).length) delete o.events;
        return o;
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
              options: this.screen.options || {}, sort: this.screens.find((s) => s.id === this.screenId)?.sort || 0,
              allowed_roles: this.screen.allowed_roles || ''
            }
          });
          const alive = new Set(this.widgets.filter((w) => w.id > 0).map((w) => w.id));
          for (const id of this.origIds) {
            if (!alive.has(id)) await this.api('/api/widgets/' + id, { method: 'DELETE' });
          }
          for (const w of this.widgets) {
            const body = {
              screen_id: this.screenId, type: w.type, title: w.title || '', subtitle: w.subtitle || '',
              tags: w.tags || [], options: this.cleanEvents(w.options), x: 0, y: 0, w: 1, h: 1,
              px_x: Math.round(w.px_x), px_y: Math.round(w.px_y),
              px_w: Math.round(w.px_w), px_h: Math.round(w.px_h), z: w.z || 0, sort: 0,
              locked: !!w.locked, hidden: !!w.hidden, group_id: w.group_id || ''
            };
            if (w.id > 0) {
              await this.api('/api/widgets/' + w.id, { method: 'PUT', body });
            } else {
              const r = await this.api('/api/widgets', { method: 'POST', body });
              w.id = r.id;
            }
          }
          await this.api('/api/layout/publish', { method: 'POST', body: {} });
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
      /* 点击选择：Ctrl/Shift 追加；点了同组组件自动整组选中 */
      select(w, e) {
        if (!w) { this.selId = null; this.multiIds = []; return; }
        const add = !!(e && (e.ctrlKey || e.metaKey || e.shiftKey));
        if (add) {
          if (this.selIds.includes(w.id)) {
            const left = this.selIds.filter((id) => id !== w.id);
            this.selId = left.length ? left[left.length - 1] : null;
            this.multiIds = left.slice(0, -1);
          } else {
            this.multiIds = this.selIds.slice();
            this.selId = w.id;
          }
          return;
        }
        const group = w.group_id ? this.widgets.filter((o) => o.group_id === w.group_id) : [w];
        this.selId = w.id;
        this.multiIds = group.filter((o) => o.id !== w.id).map((o) => o.id);
      },
      selectedWidgets() { return this.selIds.map((id) => this.byId(id)).filter(Boolean); },
      isSelected(id) { return this.selIds.includes(id); },

      /* ---------------- 组合 / 锁定 / 隐藏 ---------------- */
      groupSelected() {
        if (!this.isMulti) { this.toastMsg('按住 Ctrl 或 Shift 再点，选中 2 个以上才能组合', 'warn'); return; }
        this.snap();
        const gid = 'g' + Date.now().toString(36);
        this.selectedWidgets().forEach((w) => { w.group_id = gid; });
        this.toastMsg('已组合 ' + this.selIds.length + ' 个组件，点其中任一即可整体选中', 'ok');
      },
      ungroupSelected() {
        const list = this.selectedWidgets().filter((w) => w.group_id);
        if (!list.length) { this.toastMsg('选中的组件不在组合里', 'warn'); return; }
        this.snap();
        list.forEach((w) => { w.group_id = ''; });
        this.toastMsg('已取消组合', 'ok');
      },
      toggleLock(w) {
        this.snap();
        w.locked = !w.locked;
      },
      toggleHidden(w) {
        this.snap();
        w.hidden = !w.hidden;
        if (w.hidden) this.toastMsg('已隐藏：大屏不显示，编辑器里半透明显示', 'ok');
      },
      lockSelected(val) {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        list.forEach((w) => { w.locked = val; });
      },
      hideSelected(val) {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        list.forEach((w) => { w.hidden = val; });
      },
      /* 层级：拖动排序（图层里上下移） */
      moveLayer(w, dir) {
        const sorted = this.layerList;
        const i = sorted.findIndex((o) => o.id === w.id);
        const other = sorted[i + dir];
        if (!other) return;
        this.snap();
        const z = w.z || 0;
        w.z = other.z || 0;
        other.z = z;
        if (w.z === other.z) { other.z = z + dir; }
      },

      /* ---------------- 对齐 / 分布 ---------------- */
      align(dir) {
        const list = this.selectedWidgets();
        if (list.length < 2) { this.toastMsg('先选中 2 个以上组件', 'warn'); return; }
        this.snap();
        const minX = Math.min(...list.map((w) => w.px_x));
        const maxR = Math.max(...list.map((w) => w.px_x + w.px_w));
        const minY = Math.min(...list.map((w) => w.px_y));
        const maxB = Math.max(...list.map((w) => w.px_y + w.px_h));
        list.forEach((w) => {
          if (dir === 'left') w.px_x = minX;
          if (dir === 'hcenter') w.px_x = Math.round((minX + maxR) / 2 - w.px_w / 2);
          if (dir === 'right') w.px_x = maxR - w.px_w;
          if (dir === 'top') w.px_y = minY;
          if (dir === 'vcenter') w.px_y = Math.round((minY + maxB) / 2 - w.px_h / 2);
          if (dir === 'bottom') w.px_y = maxB - w.px_h;
        });
      },
      distribute(axis) {
        const list = this.selectedWidgets();
        if (list.length < 3) { this.toastMsg('分布至少选中 3 个组件', 'warn'); return; }
        this.snap();
        const key = axis === 'x' ? 'px_x' : 'px_y';
        const size = axis === 'x' ? 'px_w' : 'px_h';
        const sorted = list.slice().sort((a, b) => a[key] - b[key]);
        const first = sorted[0], last = sorted[sorted.length - 1];
        const total = (last[key] + last[size]) - first[key];
        const used = sorted.reduce((s, w) => s + w[size], 0);
        const gap = (total - used) / (sorted.length - 1);
        let cursor = first[key];
        sorted.forEach((w, i) => {
          if (i === 0) { w[key] = first[key]; cursor = w[key] + w[size] + gap; return; }
          w[key] = Math.round(cursor);
          cursor = w[key] + w[size] + gap;
        });
      },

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
        const list = this.selectedWidgets().filter((w) => !w.locked);
        if (!list.length) { this.toastMsg('选中的组件已锁定，先解锁再删除', 'warn'); return; }
        this.snap();
        const ids = new Set(list.map((w) => w.id));
        this.widgets = this.widgets.filter((w) => !ids.has(w.id));
        this.selId = null;
        this.multiIds = [];
      },
      duplicateWidget() {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        const ids = [];
        list.forEach((w) => {
          const c = JSON.parse(JSON.stringify(w));
          c.id = this.tmpId--;
          c.px_x = Math.min(DESIGN_W - c.px_w, c.px_x + 24);
          c.px_y = Math.min(DESIGN_H - c.px_h, c.px_y + 24);
          c.z = (w.z || 0) + 1;
          c.group_id = w.group_id ? 'g' + Date.now().toString(36) + ids.length : '';
          this.widgets.push(c);
          ids.push(c.id);
        });
        this.selId = ids[0];
        this.multiIds = ids.slice(1);
      },
      bringForward() {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        list.forEach((w) => { w.z = (w.z || 0) + 1; });
      },
      sendBackward() {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        list.forEach((w) => { w.z = Math.max(0, (w.z || 0) - 1); });
      },
      centerH() {
        const list = this.selectedWidgets();
        if (!list.length) return;
        this.snap();
        const minX = Math.min(...list.map((w) => w.px_x));
        const maxR = Math.max(...list.map((w) => w.px_x + w.px_w));
        const center = (minX + maxR) / 2;
        list.forEach((w) => { w.px_x = Math.round(center - w.px_w / 2); });
      },

      /* ---------------- 拖动 / 缩放 ---------------- */
      startMove(e, w) {
        if (e.button !== 0) return;
        const additive = e.ctrlKey || e.metaKey || e.shiftKey;
        if (!this.isSelected(w.id) || additive) this.select(w, e);
        if (w.locked) { this.toastMsg('该组件已锁定：在图层面板点锁图标解锁', 'warn'); return; }
        const items = this.selectedWidgets().filter((o) => !o.locked)
          .map((o) => ({ id: o.id, x: o.px_x, y: o.px_y }));
        if (!items.some((o) => o.id === w.id)) items.push({ id: w.id, x: w.px_x, y: w.px_y });
        this.drag = {
          mode: 'move', id: w.id, sx: e.clientX, sy: e.clientY,
          ox: w.px_x, oy: w.px_y, ow: w.px_w, oh: w.px_h, moved: false, items
        };
        window.addEventListener('mousemove', this.onMove);
        window.addEventListener('mouseup', this.onUp);
      },
      startResize(e, w, handle) {
        if (e.button !== 0) return;
        if (w.locked) { this.toastMsg('该组件已锁定，不能改尺寸', 'warn'); return; }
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
          if (d.items && d.items.length > 1) {
            /* 多选/组合：整组平移，边界按整组外框算 */
            const minX = Math.min(...d.items.map((o) => o.x));
            const minY = Math.min(...d.items.map((o) => o.y));
            const maxX = Math.max(...d.items.map((o) => o.x + (this.byId(o.id) || {}).px_w));
            const maxY = Math.max(...d.items.map((o) => o.y + (this.byId(o.id) || {}).px_h));
            const clampX = Math.max(-minX, Math.min(DESIGN_W - maxX, dx));
            const clampY = Math.max(Math.max(92, -minY), Math.min(DESIGN_H - maxY, dy));
            d.items.forEach((o) => {
              const item = this.byId(o.id);
              if (!item) return;
              item.px_x = Math.round(o.x + clampX);
              item.px_y = Math.round(o.y + clampY);
            });
            this.guides = { v: null, h: null };
            this.dirty = true;
            return;
          }
          let nx = d.ox + dx;
          let ny = d.oy + dy;
          const snapped = this.applySnap(w, nx, ny);
          w.px_x = Math.round(Math.max(0, Math.min(DESIGN_W - w.px_w, snapped.x)));
          w.px_y = Math.round(Math.max(92, Math.min(DESIGN_H - w.px_h, snapped.y)));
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

      /* ---------------- 操作元件属性 ---------------- */
      slotsOf(w) {
        if (!w) return {};
        if (!w.options) w.options = {};
        if (!w.options.slots) w.options.slots = {};
        return w.options.slots;
      },
      statesOf(w) {
        if (!w || !w.options) return [];
        if (!Array.isArray(w.options.states) || !w.options.states.length) {
          w.options.states = [{ v: 0, text: '停止', color: '#64748b' }, { v: 1, text: '运行', color: '#22c55e' }];
        }
        return w.options.states;
      },
      addState(w) {
        const list = this.statesOf(w);
        if (list.length >= 4) { this.toastMsg('最多 4 个状态，够用了', 'warn'); return; }
        this.snap();
        list.push({ v: list.length, text: '状态' + (list.length + 1), color: '#38bdf8' });
      },
      delState(w, i) {
        const list = this.statesOf(w);
        if (list.length <= 2) { this.toastMsg('至少保留 2 个状态', 'warn'); return; }
        this.snap();
        list.splice(i, 1);
      },
      tagNameById(id) {
        const t = this.tags.find((x) => String(x.id) === String(id));
        return t ? t.name : '未绑定';
      },

      /* ---------------- 点位绑定 ---------------- */
      isPicked(id) { return !!this.sel && (this.sel.tags || []).includes(id); },
      toggleTag(t) {
        if (!this.sel) return;
        this.snap();
        const tags = this.sel.tags || (this.sel.tags = []);
        const i = tags.indexOf(t.id);
        if (['gauge', 'button', 'lamp'].includes(this.sel.type)) {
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
          this.duplicateWidget();
          return;
        }
        if (ctrl && e.key.toLowerCase() === 'g') {
          e.preventDefault();
          e.shiftKey ? this.ungroupSelected() : this.groupSelected();
          return;
        }
        if (ctrl && e.key.toLowerCase() === 'l') {
          e.preventDefault();
          const list = this.selectedWidgets();
          if (list.length) { const v = !list.every((w) => w.locked); this.lockSelected(v); }
          return;
        }
        if (e.key === 'Escape') { this.selId = null; this.multiIds = []; return; }
        if (!this.sel) return;
        const step = e.shiftKey ? 10 : 1;
        if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); this.removeWidget(); return; }
        const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
        if (moves[e.key]) {
          e.preventDefault();
          this.snap();
          this.selectedWidgets().filter((w) => !w.locked).forEach((w) => {
            w.px_x = Math.max(0, Math.min(DESIGN_W - w.px_w, w.px_x + moves[e.key][0]));
            w.px_y = Math.max(92, Math.min(DESIGN_H - w.px_h, w.px_y + moves[e.key][1]));
          });
        }
      },
      /* ---------------- 行业模板 ---------------- */
      async openTemplates() {
        this.tplModal = true;
        if (this.templates.length) return;
        try {
          const r = await this.api('/api/templates');
          this.templates = r.templates || [];
        } catch (e) { this.toastMsg(e.message, 'err'); }
      },
      async useTemplate(t) {
        if (this.dirty && !confirm('当前屏幕有未保存的修改。套用模板是「新建一屏」，不会覆盖当前屏，继续？')) return;
        this.tplBusy = t.id;
        try {
          const r = await this.api('/api/screens/from-template', {
            method: 'POST', body: { template: t.id, name: t.name }
          });
          await this.loadMeta();
          await this.loadScreen(r.id);
          this.tplModal = false;
          this.toastMsg(r.bound
            ? `已按「${t.name}」建屏，自动绑定 ${r.bound}/${r.total} 个组件`
            : `已按「${t.name}」建屏，但没匹配到点位，请手动绑定`, r.bound ? 'ok' : 'warn');
        } catch (e) {
          this.toastMsg(e.message || '套用失败', 'err');
        } finally { this.tplBusy = ''; }
      },

      /* ---------------- 阈值联动 ---------------- */
      rulesOf(w) {
        if (!w) return [];
        if (!Array.isArray(w.options.rules)) w.options.rules = [];
        return w.options.rules;
      },
      addRule() {
        if (!this.sel) return;
        this.snap();
        const rules = this.rulesOf(this.sel);
        rules.push({ op: '>=', value: 80, color: '#f43f5e', blink: true });
      },
      removeRule(i) {
        if (!this.sel) return;
        this.snap();
        this.rulesOf(this.sel).splice(i, 1);
      },
      applyPreset() {
        if (!this.sel) return;
        this.snap();
        this.sel.options.rules = [
          { op: '>=', value: 80, color: '#f43f5e', blink: true },
          { op: '>=', value: 60, color: '#f59e0b', blink: false },
          { op: '<=', value: 20, color: '#3b82f6', blink: false }
        ];
        this.toastMsg('已套用「高报红 / 预警橙 / 低报蓝」，数值按点位实际范围改一下', 'ok');
      },
      /* ---------------- 组件表达式 ---------------- */
      exprOf(w, kind) {
        const e = w && w.options && w.options.expr;
        return e && typeof e[kind] === 'string' ? e[kind] : '';
      },
      setExpr(kind, value) {
        if (!this.sel) return;
        if (!this.sel.options.expr) { this.snap(); this.sel.options.expr = {}; }
        this.sel.options.expr[kind] = value;
        this.dirty = true;
        this.exprMsg = '';
      },
      checkExpr(kind) {
        if (!this.sel) return;
        const src = this.exprOf(this.sel, kind);
        if (!src.trim()) { this.exprMsg = '空表达式 = 不启用'; return; }
        if (!window.NEExpr) { this.exprMsg = '表达式引擎未加载'; return; }
        const r = window.NEExpr.check(src);
        if (r.ok) {
          const refs = r.refs && r.refs.length ? '，引用：' + r.refs.join('、') : '';
          this.exprMsg = '语法通过' + refs;
        } else {
          this.exprMsg = r.error;
        }
      },
      exprSample(kind) {
        if (kind === 'visible') return 'tag("电机温度") > 75';
        if (kind === 'color') return 'tag("电机温度") > 75 ? "#f43f5e" : "#22d3ee"';
        return 'tag("运行状态") == 1 ? "自动运行" : "已停机"';
      },

      /* ---------------- 事件动作链 ---------------- */
      evActions(w, key) {
        if (!w) return [];
        if (!w.options) w.options = {};
        if (!w.options.events) w.options.events = {};
        if (!Array.isArray(w.options.events[key])) w.options.events[key] = [];
        return w.options.events[key];
      },
      evCount(w, key) {
        return w ? this.evActions(w, key).length : 0;
      },
      addAct() {
        const list = this.evActions(this.sel, this.evTab);
        if (!this.sel) return;
        if (list.length >= 10) { this.evMsg = '单次事件最多 10 个动作'; return; }
        this.snap();
        list.push({ act: 'toast', text: '' });
        this.dirty = true;
        this.evMsg = '';
      },
      removeAct(i) {
        this.snap();
        this.evActions(this.sel, this.evTab).splice(i, 1);
        this.dirty = true;
      },
      moveAct(i, d) {
        const list = this.evActions(this.sel, this.evTab);
        const j = i + d;
        if (j < 0 || j >= list.length) return;
        this.snap();
        const [item] = list.splice(i, 1);
        list.splice(j, 0, item);
        this.dirty = true;
      },
      /* 切换动作类型时清掉不相关字段，避免上个动作的 tag/值一起存进去 */
      onActChange(a) {
        ['tag', 'value', 'ms', 'max_ms', 'screen', 'widget', 'url', 'text', 'kind', 'id', 'params']
          .forEach((k) => { delete a[k]; });
        if (a.act === 'sound') a.kind = 'beep';
        if (a.act === 'pulse') a.ms = 800;
        if (a.act === 'hold') a.max_ms = 60000;
        this.dirty = true;
        this.evMsg = '';
      },
      async testEvent() {
        if (!this.sel) return;
        if (!(this.sel.id > 0)) { this.evMsg = '新加的组件请先保存，再试运行'; return; }
        this.evMsg = '正在校验…';
        try {
          const r = await this.api(`/api/screen/${this.screenId}/event`, {
            method: 'POST',
            body: { widget_id: this.sel.id, event: this.evTab, dry_run: true }
          });
          if (r.empty) { this.evMsg = '这个事件还没有动作'; return; }
          if (!r.ok) { this.evMsg = '✗ ' + (r.error || '校验失败'); return; }
          const txt = r.describe && r.describe.length ? r.describe.join(' → ') : '无动作';
          this.evMsg = '✓ 将依次执行：' + txt;
        } catch (e) {
          this.evMsg = '✗ ' + (e.message || '校验失败');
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