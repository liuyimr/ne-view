/* NE 建屏向导：3 步生成大屏 + 屏幕规格 JSON 导入 */
(function () {
  const { createApp } = Vue;

  const api = {
    token: localStorage.getItem('ned_token') || '',
    setToken(t) { this.token = t || ''; if (t) localStorage.setItem('ned_token', t); else localStorage.removeItem('ned_token'); },
    async req(path, options = {}) {
      const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
      if (this.token) headers.Authorization = 'Bearer ' + this.token;
      const res = await fetch('/api' + path, Object.assign({}, options, { headers }));
      if (res.status === 401) { this.setToken(''); throw new Error('登录已过期，请重新登录'); }
      const text = await res.text();
      let data = {};
      try { data = text ? JSON.parse(text) : {}; } catch (e) { throw new Error('返回内容不是 JSON'); }
      if (!res.ok) throw new Error(data.detail || ('请求失败 ' + res.status));
      return data;
    },
    get(p) { return this.req(p); },
    post(p, body) { return this.req(p, { method: 'POST', body: JSON.stringify(body) }); }
  };

  const TYPES = {
    kpi: '指标', line: '曲线', bar: '柱状', pie: '占比', gauge: '仪表', table: '表格',
    control: '点位控制', alarms: '报警', status: '设备状态', text: '文字',
    button: '按钮', lamp: '指示灯', faceplate: '设备面板'
  };

  createApp({
    data() {
      return {
        token: api.token, logoOk: true, logging: false,
        login: { username: 'admin', password: '' },
        tab: 'guide', step: 1,
        tpls: [], devices: [], picked: [],
        form: { template_id: '', name: '', title: '', subtitle: '' },
        preview: null, warnings: [], busy: false, toast: '', lastScreen: 0,
        specText: '', specResult: '', scene: '', copied: false
      };
    },
    computed: {
      previewWidgets() { return this.preview ? this.preview.widgets : []; },
      stats() { return this.preview ? this.preview.stats : null; }
    },
    watch: {
      picked() { this.refreshPreview(); }
    },
    mounted() {
      if (this.token) this.boot();
    },
    methods: {
      typLabel(t) { return TYPES[t] || t; },
      statusText(s) {
        return ({ online: '在线', connecting: '连接中', offline: '离线', error: '通讯异常', disabled: '已停用' })[s] || s || '未知';
      },
      tplIcon(id) {
        const icons = {
          pump: '<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="14" cy="18" r="7"/><path d="M21 18h7M14 11V4h8"/><path d="M11 18l3-3 3 3"/></svg>',
          air: '<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 12h11a4 4 0 1 0-4-4"/><path d="M4 18h16a4 4 0 1 1-4 4"/><path d="M4 24h8"/></svg>',
          power: '<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M17 4 8 18h6l-2 10 10-15h-6z"/></svg>',
          blank: '<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="5" y="6" width="22" height="16" rx="2"/><path d="M16 12v8M12 16h8"/><path d="M11 26h10"/></svg>'
        };
        return icons[id] || icons.blank;
      },
      say(msg) { this.toast = msg; clearTimeout(this._tt); this._tt = setTimeout(() => { this.toast = ''; }, 3200); },
      async doLogin() {
        if (!this.login.password) return this.say('请输入密码');
        this.logging = true;
        try {
          const r = await api.post('/login', { username: this.login.username || 'admin', password: this.login.password });
          api.setToken(r.token); this.token = r.token;
          this.say('已登录：' + r.username);
          this.boot();
        } catch (e) { this.say(e.message); }
        this.logging = false;
      },
      async boot() {
        try {
          const [t, d] = await Promise.all([api.get('/templates'), api.get('/devices')]);
          this.tpls = t.templates || [];
          this.devices = d.devices || [];
        } catch (e) { this.say(e.message); }
      },
      pickTemplate(t) {
        this.form.template_id = t.id;
        if (!this.form.name) this.form.name = t.name;
        if (!this.form.title) this.form.title = t.title || t.name;
        if (!this.form.subtitle) this.form.subtitle = t.subtitle || '';
      },
      pickBlank() {
        this.form.template_id = 'blank';
        if (!this.form.name) this.form.name = '自定义大屏';
        if (!this.form.title) this.form.title = 'NE 数据大屏';
        this.form.subtitle = this.form.subtitle || 'NE-VIEW DASHBOARD';
      },
      toStep2() {
        this.step = 2;
        this.refreshPreview();
      },
      async refreshPreview() {
        if (this.form.template_id === 'blank') { this.preview = null; this.warnings = []; return; }
        if (!this.form.template_id || !this.token) return;
        try {
          const r = await api.post('/wizard/preview', { template_id: this.form.template_id, device_ids: this.picked });
          this.preview = r;
          this.warnings = r.warnings || [];
        } catch (e) { this.say(e.message); }
      },
      toStep3() {
        if (this.form.template_id !== 'blank' && !this.preview) return this.say('先生成绑定预览');
        this.step = 3;
      },
      blkStyle(w) {
        return {
          left: (w.px_x / 1920 * 100) + '%', top: ((w.px_y - 92) / 988 * 100) + '%',
          width: (w.px_w / 1920 * 100) + '%', height: (w.px_h / 988 * 100) + '%'
        };
      },
      async create() {
        this.busy = true;
        try {
          let r;
          if (this.form.template_id === 'blank') {
            r = await api.post('/screens', { name: this.form.name, title: this.form.title, subtitle: this.form.subtitle });
          } else {
            r = await api.post('/wizard/create', {
              template_id: this.form.template_id, device_ids: this.picked,
              name: this.form.name, title: this.form.title, subtitle: this.form.subtitle
            });
          }
          this.lastScreen = r.id;
          this.say('已生成屏幕 ' + r.id + '，正在打开编辑器…');
          setTimeout(() => { location.href = '/editor?screen=' + r.id; }, 900);
        } catch (e) { this.say(e.message); }
        this.busy = false;
      },
      parseSpec() {
        try {
          const obj = JSON.parse(this.specText);
          return obj;
        } catch (e) { throw new Error('JSON 解析失败：' + e.message); }
      },
      async checkSpec() {
        this.busy = true; this.specResult = '';
        try {
          const spec = this.parseSpec();
          const r = await api.post('/screens/from-spec', { spec, device_ids: this.picked, dry_run: true });
          this.specResult = `校验通过：${r.widgets} 个组件，${r.bound} 个已绑定点位${r.warnings.length ? '，' + r.warnings.length + ' 条提醒' : ''}`;
          if (r.warnings.length) this.say(r.warnings[0]);
        } catch (e) { this.specResult = ''; this.say(e.message); }
        this.busy = false;
      },
      async createSpec() {
        this.busy = true;
        try {
          const spec = this.parseSpec();
          const r = await api.post('/screens/from-spec', { spec, device_ids: this.picked });
          this.lastScreen = r.id;
          this.say(`已生成屏幕 ${r.id}（${r.widgets} 个组件，绑定 ${r.bound} 个）`);
          setTimeout(() => { location.href = '/editor?screen=' + r.id; }, 900);
        } catch (e) { this.say(e.message); }
        this.busy = false;
      },
      loadSample() {
        this.specText = JSON.stringify({
          version: 1, name: '示例屏', title: '示例数据大屏', subtitle: 'NE-VIEW SAMPLE',
          widgets: [
            { type: 'kpi', title: '第 1 个点位', px_x: 20, px_y: 104, px_w: 455, px_h: 150, tags: [1], options: { unit: '', decimals: 1, color: '#22d3ee' } },
            { type: 'line', title: '趋势', px_x: 20, px_y: 274, px_w: 930, px_h: 330, tags: [1, 2, 3] },
            { type: 'table', title: '实时数据', px_x: 970, px_y: 274, px_w: 930, px_h: 330, tags: [1, 2, 3] },
            { type: 'alarms', title: '实时报警', px_x: 20, px_y: 624, px_w: 930, px_h: 250 },
            { type: 'status', title: '设备状态', px_x: 970, px_y: 624, px_w: 930, px_h: 250 }
          ]
        }, null, 2);
      },
      async copyPrompt() {
        try {
          const qs = this.picked.length ? '?' + this.picked.map(i => 'device_id=' + i).join('&') : '';
          const sep = qs ? '&' : '?';
          const r = await api.get('/wizard/ai-prompt' + qs + (this.scene ? sep + 'scene=' + encodeURIComponent(this.scene) : ''));
          this.copyText(r.prompt);
          this.copied = true;
          this.say('提示词已复制（' + r.tags + ' 个点位）');
          setTimeout(() => { this.copied = false; }, 2500);
        } catch (e) { this.say('复制失败：' + e.message); }
      },
      copyText(text) {
        // HTTPS / localhost 用剪贴板 API；局域网 http 下退回到 execCommand，避免“必须 HTTPS”卡住
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(text).catch(() => this.copyFallback(text));
          return;
        }
        this.copyFallback(text);
      },
      copyFallback(text) {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.cssText = 'position:fixed;left:-9999px;top:0';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); } catch (e) { /* 交给用户手动全选 */ }
        document.body.removeChild(ta);
      }
    }
  }).mount('#app');
})();