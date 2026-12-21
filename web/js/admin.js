/* 配置后台逻辑 */
(function () {
  const { createApp } = Vue;

  /* 开源仓库地址：「关于」页会显示成链接 */
  const REPO_URL = 'https://github.com/liuyimr/ne-view';

  const TYPE_OPTIONS = [
    { value: 'auto', label: '自动（按地址判断）' },
    { value: 'bool', label: '布尔 BOOL' },
    { value: 'int16', label: '16 位有符号 INT' },
    { value: 'uint16', label: '16 位无符号 UINT/WORD' },
    { value: 'int32', label: '32 位有符号 DINT' },
    { value: 'uint32', label: '32 位无符号 UDINT' },
    { value: 'float32', label: '32 位浮点 REAL' },
    { value: 'float64', label: '64 位浮点 LREAL' },
    { value: 'string', label: '字符串 STRING' }
  ];

  const WIDGET_TYPES = [
    { value: 'kpi', label: '数字卡片 KPI' },
    { value: 'line', label: '实时曲线 Line' },
    { value: 'bar', label: '柱状对比 Bar' },
    { value: 'pie', label: '环形占比 Pie' },
    { value: 'gauge', label: '仪表盘 Gauge' },
    { value: 'table', label: '实时数据表 Table' },
    { value: 'control', label: '点位控制 Control' },
    { value: 'alarms', label: '报警列表 Alarms' },
    { value: 'status', label: '设备状态 Status' },
    { value: 'text', label: '文字标题 Text' }
  ];

  const api = {
    token: localStorage.getItem('ned_token') || '',
    async req(path, options = {}) {
      const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
      if (this.token) headers.Authorization = 'Bearer ' + this.token;
      const res = await fetch('/api' + path, Object.assign({}, options, { headers }));
      if (res.status === 401) {
        this.token = '';
        localStorage.removeItem('ned_token');
        throw new Error('登录已过期');
      }
      const text = await res.text();
      const data = text ? JSON.parse(text) : {};
      if (!res.ok) throw new Error(data.detail || ('请求失败 ' + res.status));
      return data;
    },
    get(p) { return this.req(p); },
    post(p, body) { return this.req(p, { method: 'POST', body: JSON.stringify(body) }); },
    put(p, body) { return this.req(p, { method: 'PUT', body: JSON.stringify(body) }); },
    del(p) { return this.req(p, { method: 'DELETE' }); }
  };

  const pad = (n) => String(n).padStart(2, '0');
  const HIST_COLORS = ['#22d3ee', '#a78bfa', '#fbbf24', '#34d399'];

  createApp({
    data() {
      return {
        token: api.token,
        view: 'devices',
        logging: false,
        logoOk: true,
        repoUrl: REPO_URL,
        login: { username: 'admin', password: '' },
        menus: [
          { key: 'overview', name: '运行概览', icon: ['M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-3H4zM14 7h6V4h-6z'] },
          { key: 'devices', name: '设备管理', icon: ['M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3', 'M7 7h10v10H7z'] },
          { key: 'diagnostics', name: '驱动诊断', icon: ['M3 12h3l2-6 3 12 2.5-7 2 4H21'] },
          { key: 'tags', name: '点位管理', icon: ['M4 7h16M4 12h16M4 17h16', 'M8 5v4M15 10v4M11 15v4'] },
          { key: 'layout', name: '大屏布局', icon: ['M4 4h16v16H4z', 'M4 10h16', 'M10 10v10'] },
          { key: 'alarms', name: '报警记录', icon: ['M18 8a6 6 0 1 0-12 0c0 6-2 7-2 8h16c0-1-2-2-2-8', 'M10 20a2 2 0 0 0 4 0'] },
          { key: 'scripts', name: '脚本', icon: ['M8 4h8l4 4v12H4V4z', 'M9 9l-2 3 2 3M15 9l2 3-2 3'] },
          { key: 'oplogs', name: '操作日志', icon: ['M5 3h9l5 5v13H5z', 'M14 3v5h5', 'M8 13h8M8 17h5'] },
          { key: 'history', name: '历史曲线', icon: ['M4 4v16h16', 'M7 15l3.5-4.5 3 2.5L20 7'] },
          { key: 'users', name: '用户管理', icon: ['M16 20v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1', 'M9.5 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7', 'M20 20v-1a4 4 0 0 0-3-3.87', 'M15 4.13a4 4 0 0 1 0 7.75'] },
          { key: 'settings', name: '系统设置', icon: ['M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9c.14.63.7 1.09 1.35 1.09H21a2 2 0 1 1 0 4h-.09c-.65 0-1.21.46-1.35 1.09z'] },
          { key: 'about', name: '关于', icon: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M12 11v5M12 8h.01'] }
        ],
        devices: [], drivers: [], tags: [], widgets: [], settings: {}, info: {},
        screens: [], screenId: 1, screenWidgets: {},
        alarms: [], alarmTab: 'active',
        logs: [], logTotal: 0, logPage: 1, logPageSize: 30, logUsers: [],
        logStats: { writes: 0, write_ok: 0, write_fail: 0, logins: 0, fails: 0 },
        logFilter: { kind: '', username: '', q: '', ok: '', start: '', end: '' },
        screen: { title: '', subtitle: '', options: {} },
        tagDeviceId: null,
        deviceModal: false, editDeviceId: null,
        deviceForm: { name: '', driver: 'modbus_tcp', config: {}, poll_interval: 1, enabled: true },
        tagModal: false, editTagId: null,
        tagForm: {}, addrHelpOpen: false, addrHelpDriver: '',
        exprHelpOpen: false, calcCheck: { busy: false, ok: null, error: '', refs: [] },
        exprHelp: [
          { code: 'tag("设备名.点位名")', note: '读一个点位的当前值' },
          { code: 'round(tag("A") * 100 / tag("B"), 1)', note: '两个点位算比值，保留 1 位小数' },
          { code: 'tag("电机温度") > 80 ? 1 : 0', note: '超过 80 输出 1，否则 0' },
          { code: 'online("1# 装配线") ? tag("实时产量") : 0', note: '设备离线时按 0 计' },
          { code: 'max(tag("A"), tag("B")) - min(tag("A"), tag("B"))', note: '两个点位的差值' }
        ],
        importOpen: false, importText: '', importMode: 'append', importPreview: null, importBusy: false,
        tplOpen: false, tplTab: 'apply', tplList: [], tplPick: null, tplApplyBusy: false,
        tplForm: { device_id: null, new_device_name: '', name_prefix: '', address_from: '', address_to: '' },
        tplSave: { name: '', note: '' },
        /* 报警推送 */
        notify: {
          enabled: false, min_level: 1, merge_sec: 60, escalate_on: true, escalate_min: 15,
          on_clear: false, quiet_on: false, quiet_start: '22:00', quiet_end: '07:00',
          wecom: { on: false, webhook: '' },
          dingtalk: { on: false, webhook: '', secret: '' },
          mail: { on: false, host: '', port: 465, ssl: true, user: '', password: '', to: '', subject: '' }
        },
        notifyLog: [], notifyBusy: false, notifyMsg: '',
        notifyTest: { wecom: false, dingtalk: false, mail: false },
        widgetModal: false, editWidgetId: null,
        widgetForm: { title: '', subtitle: '', type: 'kpi', tags: [], options: {}, x1: 1, y1: 1, w: 3, h: 1 },
        pwd: { old_password: '', new_password: '', confirm: '' },
        me: { role: '', role_name: '', can_config: false, can_admin: false },
        diag: { devices: [], system: {} }, diagLoading: false,
        users: [], roles: [], userModal: false, editUserId: null,
        userForm: { username: '', password: '', role: 'operator' },
        templates: [], tplBusy: '',
        scripts: [], scriptMeta: { triggers: [], edges: [], examples: [], timeout: 6 },
        scriptModal: false, editScriptId: null, scriptBusy: false, scriptCheckMsg: '',
        scriptLogs: [],
        scriptForm: { name: '', description: '', trigger: 'timer', interval_sec: 60, tag_id: null, edge: 'any', code: '', enabled: true },
        histTag: null, histHours: 1, histStats: {}, histChart: null,
        histCompare: [], histSeries: [],
        toasts: [], testingAll: false,
        typeOptions: TYPE_OPTIONS, widgetTypes: WIDGET_TYPES
      };
    },
    computed: {
      /* 按角色过滤菜单：操作员只看概览/报警/历史，改不了配置 */
      visibleMenus() {
        const role = this.me.role || 'admin';
        const allow = {
          admin: ['overview', 'devices', 'diagnostics', 'tags', 'layout', 'alarms', 'scripts', 'oplogs', 'history', 'users', 'settings', 'about'],
          engineer: ['overview', 'devices', 'diagnostics', 'tags', 'layout', 'alarms', 'scripts', 'oplogs', 'history', 'settings', 'about'],
          operator: ['overview', 'alarms', 'history', 'about']
        }[role] || [];
        return this.menus.filter((m) => allow.includes(m.key));
      },
      roleName() { return this.me.role_name || ''; },
      currentMenu() { return this.menus.find((m) => m.key === this.view) || this.menus[0]; },
      menuHint() {
        return {
          overview: '设备与报警一览',
          devices: '连接现场控制器',
          diagnostics: '采集质量、延迟与最近错误',
          tags: '配置采集点位与报警阈值',
          layout: '拖拽式组件编排',
          alarms: '实时与历史报警',
          scripts: '定时/点位触发的小脚本，独立进程跑',
          oplogs: '写值与登录留痕，可导出',
          history: '趋势回溯',
          users: '账号与角色权限',
          settings: '标题、数据、备份',
          about: '版本、开源许可与联系方式'
        }[this.view] || '';
      },
      logPages() {
        return Math.max(1, Math.ceil(this.logTotal / this.logPageSize));
      },
      onlineDevices() {
        return this.devices.filter((d) => d.status === 'online').length;
      },
      activeAlarms() {
        return this.alarms.filter((a) => !a.cleared_at);
      },
      deviceTags() {
        return this.tags.filter((t) => t.device_id === this.tagDeviceId);
      },
      calcTags() {
        return this.tags.filter((t) => t.kind === 'virtual');
      },
      /* 点位写值角色：后端存逗号分隔字符串，前端用多选框数组 */
      tagRoleList: {
        get() { return String((this.tagForm && this.tagForm.write_roles) || '').split(',').filter(Boolean); },
        set(list) { this.tagForm.write_roles = (list || []).join(','); }
      },
      currentDriver() {
        return this.drivers.find((d) => d.key === this.deviceForm.driver) || { fields: [], desc: '', address_hint: '' };
      },
      tagDriver() {
        const dev = this.devices.find((d) => d.id === this.tagDeviceId);
        return this.drivers.find((d) => d.key === (dev && dev.driver)) || { address_hint: '' };
      },
      addrHelpMeta() {
        if (this.addrHelpDriver) {
          const d = this.drivers.find((x) => x.key === this.addrHelpDriver);
          if (d) return d;
        }
        return this.tagDriver;
      },
      addrAlias() {
        if (!this.tagDriver || this.tagDriver.key !== 'siemens_s7') return '';
        const m = /^V([BWD])?(\d+)(?:\.([0-7]))?$/.exec(String(this.tagForm.address || '').trim().toUpperCase().replace(/\s+/g, ''));
        if (!m) return '';
        const kind = m[1] || 'B';
        if (m[3] !== undefined) {
          if (kind === 'W' || kind === 'D') return '';
          return `保存为 DB1.DBX${m[2]}.${m[3]}（200 SMART 的 V 区 = DB1）`;
        }
        return `保存为 DB1.DB${kind}${m[2]}（200 SMART 的 V 区 = DB1）`;
      },
      addrWarn() {
        if (!this.tagDriver || this.tagDriver.key !== 'siemens_s7') return '';
        const s = String(this.tagForm.address || '').trim().toUpperCase().replace(/\s+/g, '');
        if (/^(M|MB|MW|MD|I|IB|IW|ID|E|EB|EW|ED|Q|QB|QW|QD|A|AB|AW|AD|PI|PQ)\d+/.test(s)) {
          return '如果这台是 S7-200 SMART：它只对 V 区开放读写，M/I/Q 区会读不到，建议改填 VW100 这类 V 区地址';
        }
        return '';
      },
      uptimeText() {
        const s = Number(this.info.uptime || 0);
        const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
        return h ? `${h} 小时 ${m} 分` : `${m} 分钟`;
      }
    },
    methods: {
      /* ---------------- 基础 ---------------- */
      toast(msg, type = '') {
        const id = Date.now() + Math.random();
        this.toasts.push({ id, msg, type });
        setTimeout(() => { this.toasts = this.toasts.filter((t) => t.id !== id); }, 3600);
      },
      fmtTime(ts) {
        if (!ts) return '—';
        const d = new Date(ts * 1000);
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
      },
      copyVersion() {
        const text = `NE-View v${this.info.version || '1.6.0'} | Python ${this.info.python || ''} | ${this.info.os || ''} ${this.info.arch || ''}`;
        const done = () => this.toast('版本信息已复制，反馈问题时请附上', 'ok');
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(text).then(done).catch(() => this.toast(text));
        } else {
          const ta = document.createElement('textarea');
          ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select();
          try { document.execCommand('copy'); done(); } catch (e) { this.toast(text); }
          ta.remove();
        }
      },
      driverName(key) {
        const d = this.drivers.find((x) => x.key === key);
        return d ? d.name : key;
      },
      typeName(t) {
        const x = WIDGET_TYPES.find((w) => w.value === t);
        return x ? x.label.split(' ')[0] : t;
      },
      levelText(l) {
        return { hihi: '高高限', high: '高限', low: '低限', lolo: '低低限' }[l] || l;
      },
      statusText(d) {
        if (d.status === 'online') return '在线';
        if (d.status === 'error') return '通讯异常';
        if (d.status === 'connecting') return '连接中';
        if (d.status === 'disabled') return '已停用';
        return '离线';
      },
      statusClass(d) {
        if (d.status === 'online') return 'on';
        if (d.status === 'error') return 'err';
        if (d.status === 'connecting') return 'warn';
        return 'off';
      },
      statusTip(d) {
        if (d.status === 'error') return d.runtime_error || '通讯失败，正在自动重试';
        if (d.status === 'connecting') return '正在建立连接…';
        if (d.status === 'disabled') return '已关闭「启用采集」，不会连接设备';
        if (d.status === 'offline') return '采集线程未运行';
        return '最近通讯正常';
      },
      addressOf(d) {
        const c = d.config || {};
        if (d.driver === 'simulator') return '内置模拟';
        if (c.endpoint) return String(c.endpoint).replace(/^opc\.tcp:\/\//i, '');
        if (c.host) {
          const meta = this.drivers.find((x) => x.key === d.driver) || {};
          const pf = (meta.fields || []).find((f) => f.key === 'port');
          return `${c.host}:${c.port || (pf && pf.default) || ''}`;
        }
        if (c.port) return `${c.port}${c.baudrate ? ' @' + c.baudrate : ''}`;
        return '—';
      },
      deviceName(id) {
        const d = this.devices.find((x) => x.id === id);
        return d ? d.name.split('·')[0].trim() : '';
      },
      tagsOf(deviceId) {
        return this.tags.filter((t) => t.device_id === deviceId);
      },

      /* ---------------- 登录 ---------------- */
      async doLogin() {
        if (!this.login.username || !this.login.password) return this.toast('请输入用户名和密码', 'err');
        this.logging = true;
        try {
          const res = await api.post('/login', this.login);
          api.token = res.token;
          this.token = res.token;
          localStorage.setItem('ned_token', res.token);
          this.toast('登录成功，欢迎 ' + res.username, 'ok');
          await this.loadAll();
          if (res.default_password) this.toast('安全提醒：仍在使用默认密码，请立即到「系统设置 → 修改密码」更换', 'err');
        } catch (e) {
          this.toast(e.message, 'err');
        } finally {
          this.logging = false;
        }
      },
      logout() {
        api.token = '';
        this.token = '';
        localStorage.removeItem('ned_token');
      },

      /* ---------------- 导航 ---------------- */
      go(view) {
        if (this.view === 'history' && view !== 'history' && this.histChart) {
          this.histChart.dispose();
          this.histChart = null;
        }
        this.view = view;
        if (view === 'tags' && (this.tagDeviceId === null || this.tagDeviceId === undefined) && this.devices.length) {
          this.tagDeviceId = this.devices[0].id;
        }
        if (view === 'history') {
          this.$nextTick(() => this.loadHistory());
        }
        if (view === 'alarms') this.loadAlarms();
        if (view === 'scripts') this.loadScripts();
        if (view === 'oplogs') this.loadLogs(1);
        if (view === 'diagnostics') this.loadDiag();
        if (view === 'settings') this.loadNotify();
        if (view === 'users') this.loadUsers();
        if (view === 'layout') { this.loadScreens().catch(() => {}); this.loadTemplates().catch(() => {}); }
      },

      /* ---------------- 数据加载 ---------------- */
      async loadAll() {
        try {
          await this.loadMe();
          await Promise.all([this.loadDevices(), this.loadTags(), this.loadScreens(), this.loadScreen(), this.loadSettings(), this.loadInfo()]);
          if (!this.visibleMenus.some((m) => m.key === this.view)) {
            this.view = this.visibleMenus[0] ? this.visibleMenus[0].key : 'overview';
          }
          if (!this.screen.title) this.screen.title = this.settings.site_title || '';
          if (!this.screen.subtitle) this.screen.subtitle = this.settings.site_subtitle || '';
          if ((this.tagDeviceId === null || this.tagDeviceId === undefined) && this.devices.length) {
            this.tagDeviceId = this.devices[0].id;
          }
          if (!this.histTag && this.tags.length) this.histTag = this.tags[0].id;
          await this.loadAlarms();
        } catch (e) {
          if (!this.token) return;
          this.toast(e.message, 'err');
        }
      },
      async loadMe() {
        try {
          const me = await api.get('/me');
          this.me = {
            role: me.role || 'admin', role_name: me.role_name || '',
            can_config: !!me.can_config, can_admin: !!me.can_admin
          };
        } catch (e) { /* 老版本后端无此接口时按管理员处理 */ }
      },
      /* ---------------- 驱动诊断 ---------------- */
      async loadDiag() {
        this.diagLoading = true;
        try {
          this.diag = await api.get('/diagnostics');
        } catch (e) {
          this.toast(e.message, 'err');
        } finally {
          this.diagLoading = false;
        }
      },
      async restartDevice(d) {
        try {
          await api.post('/devices/' + d.id + '/restart', {});
          this.toast('已重启「' + (d.name || d.device_name) + '」驱动', 'ok');
          await this.loadDiag();
        } catch (e) { this.toast(e.message, 'err'); }
      },
      diagDevices() {
        const list = (this.diag && this.diag.devices) || [];
        return list.map((d) => Object.assign({}, d, {
          status_text: { online: '在线', offline: '离线', error: '通讯异常', disabled: '已停用' }[d.status] || d.status || '未知'
        }));
      },
      fmtBytes(n) {
        const b = Number(n) || 0;
        if (b > 1024 * 1024 * 1024) return (b / 1073741824).toFixed(2) + ' GB';
        if (b > 1024 * 1024) return (b / 1048576).toFixed(1) + ' MB';
        if (b > 1024) return (b / 1024).toFixed(0) + ' KB';
        return b + ' B';
      },
      uptimeOf(sec) {
        const s = Number(sec) || 0;
        const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
        if (d) return `${d} 天 ${h} 小时`;
        if (h) return `${h} 小时 ${m} 分`;
        return `${m} 分钟`;
      },

      /* ---------------- 用户管理 ---------------- */
      async loadUsers() {
        try {
          const res = await api.get('/users');
          this.users = res.users || [];
          this.roles = res.roles || [];
        } catch (e) {
          this.toast(e.message, 'err');
        }
      },
      roleText(k) {
        const r = (this.roles || []).find((x) => x.key === k);
        return r ? r.name : k;
      },
      roleDesc(k) {
        const r = (this.roles || []).find((x) => x.key === k);
        return r ? r.desc : '';
      },
      openUser(u) {
        if (u) {
          this.editUserId = u.id;
          this.userForm = { username: u.username, password: '', role: u.role };
        } else {
          this.editUserId = null;
          this.userForm = { username: '', password: '', role: 'operator' };
        }
        this.userModal = true;
      },
      async saveUser() {
        const f = this.userForm;
        if (!f.username.trim()) return this.toast('请填写用户名', 'err');
        if (!this.editUserId && (!f.password || f.password.length < 6)) return this.toast('新用户密码至少 6 位', 'err');
        if (this.editUserId && f.password && f.password.length < 6) return this.toast('新密码至少 6 位', 'err');
        try {
          if (this.editUserId) {
            const body = { role: f.role };
            if (f.password) body.password = f.password;
            await api.put('/users/' + this.editUserId, body);
          } else {
            await api.post('/users', { username: f.username.trim(), password: f.password, role: f.role });
          }
          this.userModal = false;
          await this.loadUsers();
          this.toast('账号已保存', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async removeUser(u) {
        if (!confirm(`删除账号「${u.username}」？该用户将无法再登录。`)) return;
        try {
          await api.del('/users/' + u.id);
          await this.loadUsers();
          this.toast('账号已删除', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },

      /* ---------------- 行业模板 ---------------- */
      async loadTemplates() {
        try {
          const res = await api.get('/templates');
          this.templates = res.templates || [];
        } catch (e) { /* 忽略 */ }
      },
      async useTemplate(t) {
        if (this.tplBusy) return;
        if (!confirm(`用模板「${t.name}」新建一个屏幕？\n系统会自动匹配同单位、同类型的点位，匹配不到的留空，之后可在编辑器里改。`)) return;
        this.tplBusy = t.id;
        try {
          const res = await api.post('/screens/from-template', { template: t.id, name: t.name });
          await this.loadScreens();
          await this.loadScreen(res.id);
          this.toast(`已新建「${t.name}」，自动绑定点位 ${res.bound}/${res.total}`, 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.tplBusy = ''; }
      },

      async loadDevices() {
        const [dev, drv] = await Promise.all([api.get('/devices'), api.get('/drivers')]);
        this.devices = dev.devices;
        this.drivers = drv.drivers;
        this.typeOptions = drv.types && drv.types.length ? drv.types : TYPE_OPTIONS;
      },
      async loadTags() {
        const res = await api.get('/tags');
        this.tags = res.tags;
      },
      async loadScreen(id) {
        const sid = id || this.screenId || 1;
        const res = await api.get('/screen?screen_id=' + sid);
        this.screenId = res.id || sid;
        this.screen = { id: res.id, name: res.name, title: res.title, subtitle: res.subtitle, options: res.options || {} };
        this.widgets = res.widgets || [];
        this.screenWidgets = Object.assign({}, this.screenWidgets, { [this.screenId]: this.widgets });
      },
      async loadScreens() {
        const res = await api.get('/screens');
        this.screens = res.screens || [];
        if (!this.screens.some((s) => s.id === this.screenId) && this.screens.length) {
          this.screenId = this.screens[0].id;
        }
        const map = {};
        await Promise.all(this.screens.map(async (s) => {
          try {
            const d = await api.get('/screen?screen_id=' + s.id);
            map[s.id] = d.widgets || [];
          } catch (e) { map[s.id] = []; }
        }));
        this.screenWidgets = map;
      },
      async selectScreen(id) {
        await this.loadScreen(id);
      },
      openEditor(id) {
        window.open('/editor.html?screen=' + (id || this.screenId), '_blank');
      },
      async newScreen() {
        const name = prompt('新屏幕名称（大屏底部切换按钮上显示）', '第 ' + (this.screens.length + 1) + ' 屏');
        if (!name) return;
        try {
          const r = await api.post('/screens', { name, title: this.screen.title, subtitle: this.screen.subtitle, options: { rotate: 0, cols: 12, rows: 8 } });
          await this.loadScreens();
          await this.loadScreen(r.id);
          this.toast('已新建屏幕，可打开编辑器拖拽组件', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async dupScreen(s) {
        try {
          const r = await api.post(`/screens/${s.id}/duplicate`, {});
          await this.loadScreens();
          this.toast('已复制为「' + s.name + ' 副本」', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async delScreen(s) {
        if (this.screens.length <= 1) return this.toast('至少要保留一个屏幕', 'err');
        if (!confirm(`删除屏幕「${s.name}」及其全部组件？`)) return;
        try {
          await api.del('/screens/' + s.id);
          await this.loadScreens();
          await this.loadScreen(this.screens[0] && this.screens[0].id);
          this.toast('已删除', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      pct(v, total) { return ((Number(v) || 0) / total * 100) + '%'; },
      async loadSettings() {
        this.settings = await api.get('/settings');
      },
      async loadInfo() {
        try { this.info = await api.get('/system/info'); } catch (e) { /* 忽略 */ }
      },
      async loadAlarms() {
        try {
          const res = await api.get('/alarms?active_only=' + (this.alarmTab === 'active'));
          this.alarms = res.alarms;
        } catch (e) { /* 忽略 */ }
      },

      /* ---------------- 脚本 ---------------- */
      async loadScripts() {
        try {
          const res = await api.get('/scripts');
          this.scripts = res.scripts || [];
          this.scriptMeta = {
            triggers: res.triggers || [], edges: res.edges || [],
            examples: res.examples || [], timeout: res.timeout || 6
          };
          const logs = await api.get('/scripts/logs?limit=20');
          this.scriptLogs = logs.rows || logs.logs || [];
        } catch (e) { this.toast(e.message, 'err'); }
      },
      openScript(s) {
        this.scriptCheckMsg = '';
        if (s) {
          this.editScriptId = s.id;
          this.scriptForm = {
            name: s.name, description: s.description || '', trigger: s.trigger,
            interval_sec: s.interval_sec || 60, tag_id: s.tag_id || null, edge: s.edge || 'any',
            code: s.code || '', enabled: !!s.enabled
          };
        } else {
          this.editScriptId = null;
          this.scriptForm = {
            name: '', description: '', trigger: 'timer', interval_sec: 60, tag_id: null,
            edge: 'any', code: 'log("hello")\n', enabled: true
          };
        }
        this.scriptModal = true;
      },
      useScriptExample(i) {
        const ex = (this.scriptMeta.examples || [])[Number(i)];
        if (!ex) return;
        this.scriptForm.name = ex.name;
        this.scriptForm.description = ex.desc || ex.description || '';
        this.scriptForm.trigger = ex.trigger || 'timer';
        this.scriptForm.interval_sec = ex.interval_sec || 60;
        this.scriptForm.edge = ex.edge || 'any';
        this.scriptForm.code = ex.code || '';
        this.scriptForm.tag_id = null;
        this.scriptCheckMsg = '';
        this.toast('已填入示例，按现场点位名改一下代码里的名字', 'ok');
      },
      async checkScript() {
        try {
          const r = await api.post('/scripts/validate', { code: this.scriptForm.code });
          this.scriptCheckMsg = r.ok ? '语法通过' : r.error;
        } catch (e) { this.scriptCheckMsg = e.message; }
      },
      async saveScript() {
        if (this.scriptBusy) return;
        this.scriptBusy = true;
        try {
          const body = Object.assign({}, this.scriptForm);
          if (body.trigger !== 'tag') body.tag_id = null;
          if (body.trigger !== 'timer') body.interval_sec = 0;
          if (body.trigger !== 'tag') body.edge = 'any';
          if (this.editScriptId) await api.put(`/scripts/${this.editScriptId}`, body);
          else await api.post('/scripts', body);
          this.scriptModal = false;
          await this.loadScripts();
          this.toast('已保存，调度立即生效', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.scriptBusy = false; }
      },
      async runScript(s, apply) {
        try {
          const r = await api.post(`/scripts/${s.id}/run`, { apply: !!apply });
          const w = (r.writes || []).length;
          this.toast(r.ok
            ? `试运行完成：${r.duration_ms} ms，日志 ${(r.logs || []).length} 条${w ? '，写值 ' + w + ' 个' + (apply ? '（已下发）' : '（未下发）') : ''}`
            : '试运行失败：' + (r.error || ''), r.ok ? 'ok' : 'err');
          await this.loadScripts();
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async toggleScript(s) {
        try {
          await api.put(`/scripts/${s.id}`, {
            name: s.name, description: s.description || '', trigger: s.trigger,
            interval_sec: s.interval_sec || 0, tag_id: s.tag_id || null, edge: s.edge || 'any',
            code: s.code || '', enabled: !s.enabled, sort: s.sort || 0
          });
          await this.loadScripts();
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async removeScript(s) {
        if (!confirm(`删除脚本「${s.name}」？`)) return;
        try {
          await api.del(`/scripts/${s.id}`);
          await this.loadScripts();
          this.toast('已删除', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      triggerName(k) {
        const t = (this.scriptMeta.triggers || []).find((x) => (x.value || x.key) === k);
        return t ? (t.label || t.name) : k;
      },
      edgeName(k) {
        const t = (this.scriptMeta.edges || []).find((x) => (x.value || x.key) === k);
        return t ? (t.label || t.name) : k;
      },
      triggerDesc(k) {
        return {
          start: '服务启动后跑一次，适合初始化、开机复位',
          timer: '按固定间隔循环执行，最短 1 秒',
          tag: '指定点位发生变化时执行，可选上升/下降沿',
          alarm: '出现一条新报警时执行，适合联动处置'
        }[k] || '';
      },

      /* ---------------- 设备 ---------------- */
      openDevice(d) {
        if (d) {
          this.editDeviceId = d.id;
          this.deviceForm = {
            name: d.name, driver: d.driver, poll_interval: d.poll_interval,
            enabled: d.enabled, config: Object.assign({}, d.config)
          };
        } else {
          this.editDeviceId = null;
          this.deviceForm = { name: '', driver: 'modbus_tcp', config: {}, poll_interval: 1, enabled: true };
        }
        this.applyDriverDefaults();
        this.deviceModal = true;
      },
      onDriverChange() {
        this.deviceForm.config = {};
        this.applyDriverDefaults();
      },
      applyDriverDefaults() {
        const drv = this.drivers.find((d) => d.key === this.deviceForm.driver);
        if (!drv) return;
        (drv.fields || []).forEach((f) => {
          if (this.deviceForm.config[f.key] === undefined) this.deviceForm.config[f.key] = f.default;
        });
      },
      async saveDevice() {
        if (!this.deviceForm.name.trim()) return this.toast('请填写设备名称', 'err');
        try {
          const body = {
            name: this.deviceForm.name, driver: this.deviceForm.driver,
            config: this.deviceForm.config, poll_interval: Number(this.deviceForm.poll_interval) || 1,
            enabled: this.deviceForm.enabled
          };
          if (this.editDeviceId) await api.put('/devices/' + this.editDeviceId, body);
          else await api.post('/devices', body);
          this.deviceModal = false;
          await this.loadAll();
          this.toast('设备已保存', 'ok');
        } catch (e) {
          this.toast(e.message, 'err');
        }
      },
      async removeDevice(d) {
        if (!confirm(`确定删除设备「${d.name}」？其下所有点位会一并删除。`)) return;
        try {
          await api.del('/devices/' + d.id);
          await this.loadAll();
          this.toast('设备已删除', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async testDevice(d) {
        this.toast(`正在连接「${d.name}」…`);
        try {
          const res = await api.post('/devices/' + d.id + '/test', {});
          const lines = res.sample ? res.sample.map((s) => `${s.name}（${s.address}）= ${s.value}`) : [];
          this.toast(`${res.ok ? '✓ ' : '✗ '}${res.message}（${res.elapsed_ms} ms）` + (lines.length ? '\n' + lines.join('\n') : ''), res.ok ? 'ok' : 'err');
        } catch (e) {
          this.toast(e.message, 'err');
        }
      },

      /* ---------------- 点位 ---------------- */
      emptyTag(kind) {
        const k = kind === 'virtual' ? 'virtual' : 'device';
        return {
          device_id: k === 'virtual' ? 0 : this.tagDeviceId, kind: k,
          name: '', address: '', expr: '', data_type: k === 'virtual' ? 'float64' : 'auto', word_order: 'auto',
          scale: 1, offset: 0, decimals: 2, unit: '', length: 0, writable: false, write_roles: '', record: true,
          sim: '', alarm_enabled: true, alarm_hihi: null, alarm_high: null, alarm_low: null, alarm_lolo: null,
          alarm_delay: 0, alarm_deadband: 0, sort: 0
        };
      },
      openTag(t, kind) {
        this.editTagId = t ? t.id : null;
        const base = this.emptyTag(t ? (t.kind || 'device') : (kind || 'device'));
        this.tagForm = t ? Object.assign(base, t, { device_id: t.device_id }) : base;
        this.calcCheck = { busy: false, ok: null, error: '', refs: [] };
        this.addrHelpOpen = false;
        this.tagModal = true;
      },
      useExpr(code) {
        this.tagForm.expr = code;
        this.calcCheck = { busy: false, ok: null, error: '', refs: [] };
      },
      async checkCalc() {
        const expr = String(this.tagForm.expr || '').trim();
        if (!expr) {
          this.calcCheck = { busy: false, ok: false, error: '公式还是空的', refs: [] };
          return;
        }
        this.calcCheck = { busy: true, ok: null, error: '', refs: [] };
        try {
          const res = await api.post('/tags/validate', { expr, exclude_id: this.editTagId || null });
          this.calcCheck = { busy: false, ok: !!res.ok, error: res.error || '', refs: res.refs || [] };
        } catch (e) {
          this.calcCheck = { busy: false, ok: false, error: e.message, refs: [] };
        }
      },
      openAddrHelp(driverKey) {
        this.addrHelpDriver = typeof driverKey === 'string' ? driverKey : '';
        this.addrHelpOpen = true;
      },
      useAddr(v) {
        this.tagForm.address = v;
        this.addrHelpOpen = false;
      },
      async saveTag() {
        const f = this.tagForm;
        const isCalc = f.kind === 'virtual';
        if (!String(f.name || '').trim()) return this.toast('点位名称必填', 'err');
        if (!isCalc && !String(f.address || '').trim()) return this.toast('地址必填', 'err');
        if (isCalc && !String(f.expr || '').trim()) return this.toast('公式必填', 'err');
        if (isCalc && this.calcCheck.ok === false) return this.toast('公式还有问题：' + this.calcCheck.error, 'err');
        const numOrNull = (v) => (v === '' || v === null || v === undefined || Number.isNaN(Number(v)) ? null : Number(v));
        try {
          const body = Object.assign({}, f, {
            device_id: isCalc ? 0 : (f.device_id || this.tagDeviceId),
            kind: isCalc ? 'virtual' : 'device',
            scale: numOrNull(f.scale) ?? 1,
            offset: numOrNull(f.offset) ?? 0,
            decimals: numOrNull(f.decimals) ?? 2,
            length: numOrNull(f.length) ?? 0,
            alarm_hihi: numOrNull(f.alarm_hihi),
            alarm_high: numOrNull(f.alarm_high),
            alarm_low: numOrNull(f.alarm_low),
            alarm_lolo: numOrNull(f.alarm_lolo),
            alarm_delay: Math.max(0, Math.min(3600, numOrNull(f.alarm_delay) ?? 0)),
            alarm_deadband: Math.max(0, numOrNull(f.alarm_deadband) ?? 0)
          });
          if (this.editTagId) await api.put('/tags/' + this.editTagId, body);
          else await api.post('/tags', body);
          this.tagModal = false;
          await this.loadTags();
          this.toast(isCalc ? '计算点位已保存，大屏上马上能看到' : '点位已保存', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async removeTag(t) {
        if (!confirm(`删除点位「${t.name}」？`)) return;
        try {
          await api.del('/tags/' + t.id);
          await this.loadTags();
          await this.loadAll();
        } catch (e) { this.toast(e.message, 'err'); }
      },
      openImport() {
        this.importPreview = null;
        this.importBusy = false;
        this.importOpen = true;
      },
      readCsvFile(e) {
        const f = e.target.files && e.target.files[0];
        if (!f) return;
        const reader = new FileReader();
        reader.onload = () => {
          this.importText = String(reader.result || '').replace(/^\ufeff/, '');
          this.importPreview = null;
        };
        reader.onerror = () => this.toast('文件读不出来，换个编码再试（UTF-8）', 'err');
        reader.readAsText(f, 'utf-8');
        e.target.value = '';
      },
      importBody(dryRun) {
        return {
          csv: this.importText,
          device_id: this.tagDeviceId || null,
          mode: this.importMode,
          dry_run: !!dryRun
        };
      },
      async previewImport() {
        if (!String(this.importText || '').trim()) return this.toast('请粘贴或选择 CSV 内容', 'err');
        this.importBusy = true;
        try {
          this.importPreview = await api.post('/tags/import', this.importBody(true));
          if (!this.importPreview.created && !this.importPreview.updated) {
            this.toast('没有可导入的行，看下面的提示', 'err');
          }
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.importBusy = false; }
      },
      async doImport() {
        if (!String(this.importText || '').trim()) return this.toast('请粘贴或选择 CSV 内容', 'err');
        this.importBusy = true;
        try {
          const res = await api.post('/tags/import', this.importBody(false));
          this.importPreview = res;
          await this.loadTags();
          await this.loadAll();
          const bad = (res.errors || []).length;
          this.toast(`新增 ${res.created} · 更新 ${res.updated} · 跳过 ${res.skipped}` + (bad ? ` · ${bad} 行有问题` : ''),
            (res.created || res.updated) ? 'ok' : 'err');
          if (!bad) {
            this.importOpen = false;
            this.importText = '';
            this.importPreview = null;
          }
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.importBusy = false; }
      },
      async exportTags() {
        const qs = this.tagDeviceId ? `?device_id=${this.tagDeviceId}` : '';
        try {
          const res = await fetch('/api/tags/export.csv' + qs, { headers: { Authorization: 'Bearer ' + api.token } });
          if (!res.ok) throw new Error('导出失败（' + res.status + '）');
          const blob = await res.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          const d = new Date();
          a.href = url;
          a.download = `ne-view-tags-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}.csv`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 3000);
          this.toast('CSV 已导出，Excel 双击就能改', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async openTemplates() {
        this.tplOpen = true;
        this.tplTab = 'apply';
        this.tplPick = null;
        this.tplForm = { device_id: this.tagDeviceId || null, new_device_name: '', name_prefix: '', address_from: '', address_to: '' };
        this.tplSave = { name: '', note: '' };
        try {
          const res = await api.get('/tag-templates');
          this.tplList = res.templates || [];
        } catch (e) { this.toast(e.message, 'err'); }
      },
      pickTpl(t) {
        this.tplPick = t;
        this.tplForm.device_id = this.tagDeviceId || null;
        this.tplForm.new_device_name = '';
        this.tplForm.name_prefix = '';
        this.tplForm.address_from = '';
        this.tplForm.address_to = '';
      },
      async applyTpl() {
        const t = this.tplPick;
        if (!t) return;
        if (!this.tplForm.device_id && !String(this.tplForm.new_device_name || '').trim()) {
          return this.toast('选一台设备，或者填个新设备名称', 'err');
        }
        this.tplApplyBusy = true;
        try {
          const res = await api.post('/tag-templates/' + t.id + '/apply', {
            device_id: this.tplForm.device_id || null,
            new_device_name: this.tplForm.new_device_name || '',
            name_prefix: this.tplForm.name_prefix || '',
            address_from: this.tplForm.address_from || '',
            address_to: this.tplForm.address_to || ''
          });
          await this.loadDevices();
          await this.loadTags();
          if (res.created_device) this.tagDeviceId = res.created_device;
          await this.loadAll();
          this.toast(`已导入 ${res.created} 个点位` + (res.skipped ? `，跳过 ${res.skipped} 个同名` : ''),
            res.created ? 'ok' : 'err');
          if (res.created) this.tplOpen = false;
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.tplApplyBusy = false; }
      },
      async saveTpl() {
        if (!String(this.tplSave.name || '').trim()) return this.toast('给模板起个名字', 'err');
        try {
          await api.post('/tag-templates', {
            name: this.tplSave.name.trim(), kind: 'tags',
            device_id: this.tagDeviceId, note: this.tplSave.note || ''
          });
          this.toast('模板已保存', 'ok');
          this.tplSave = { name: '', note: '' };
          this.tplTab = 'apply';
          const res = await api.get('/tag-templates');
          this.tplList = res.templates || [];
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async removeTpl(t) {
        if (!confirm(`删除模板「${t.name}」？`)) return;
        try {
          await api.del('/tag-templates/' + t.id);
          this.tplPick = null;
          const res = await api.get('/tag-templates');
          this.tplList = res.templates || [];
          this.toast('模板已删除', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },

      /* ---------------- 大屏布局 ---------------- */
      async saveScreen() {
        try {
          await api.put('/screen/' + this.screenId, {
            name: this.screen.name || '主屏', title: this.screen.title,
            subtitle: this.screen.subtitle, options: this.screen.options || {}
          });
          await api.post('/layout/publish', {});
          await this.loadSettings();
          await this.loadScreens();
          this.toast('标题已保存', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      openWidget(w) {
        if (w) {
          this.editWidgetId = w.id;
          this.widgetForm = {
            title: w.title, subtitle: w.subtitle, type: w.type, tags: (w.tags || []).slice(),
            options: Object.assign({}, w.options), x1: w.x + 1, y1: w.y + 1, w: w.w, h: w.h
          };
        } else {
          this.editWidgetId = null;
          this.widgetForm = { title: '', subtitle: '', type: 'kpi', tags: [], options: {}, x1: 1, y1: 1, w: 3, h: 1 };
        }
        this.widgetModal = true;
      },
      async saveWidget() {
        const f = this.widgetForm;
        if (!f.title.trim()) return this.toast('请填写标题', 'err');
        const body = {
          screen_id: this.screenId, type: f.type, title: f.title, subtitle: f.subtitle || '',
          tags: f.tags || [], options: f.options || {},
          x: Math.max(0, (f.x1 || 1) - 1), y: Math.max(0, (f.y1 || 1) - 1),
          w: Math.max(1, f.w || 3), h: Math.max(1, f.h || 1), sort: 0,
          px_x: f.px_x, px_y: f.px_y, px_w: f.px_w, px_h: f.px_h
        };
        try {
          if (this.editWidgetId) await api.put('/widgets/' + this.editWidgetId, body);
          else await api.post('/widgets', body);
          await api.post('/layout/publish', {});
          this.widgetModal = false;
          await this.loadScreen();
          this.toast('组件已保存，大屏端会自动刷新', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async removeWidget(w) {
        if (!confirm(`删除组件「${w.title}」？`)) return;
        try {
          await api.del('/widgets/' + w.id);
          await api.post('/layout/publish', {});
          await this.loadScreen();
        } catch (e) { this.toast(e.message, 'err'); }
      },

      /* ---------------- 操作日志 ---------------- */
      logQuery() {
        const f = this.logFilter;
        const p = new URLSearchParams();
        if (f.kind) p.set('kind', f.kind);
        if (f.username) p.set('username', f.username);
        if (f.q) p.set('q', f.q);
        if (f.ok !== '') p.set('ok', f.ok);
        if (f.start) p.set('start', String(Math.floor(new Date(f.start + 'T00:00:00').getTime() / 1000)));
        if (f.end) p.set('end', String(Math.floor(new Date(f.end + 'T23:59:59').getTime() / 1000)));
        return p;
      },
      async loadLogs(page) {
        if (page) this.logPage = page;
        const p = this.logQuery();
        p.set('limit', String(this.logPageSize));
        p.set('offset', String((this.logPage - 1) * this.logPageSize));
        try {
          const res = await api.get('/oplogs?' + p.toString());
          this.logs = res.rows || [];
          this.logTotal = res.total || 0;
          this.logUsers = res.users || [];
          this.logStats = res.stats || this.logStats;
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async exportLogs() {
        const p = this.logQuery();
        try {
          const res = await fetch('/api/oplogs/export.csv?' + p.toString(), {
            headers: { Authorization: 'Bearer ' + api.token }
          });
          if (!res.ok) throw new Error('导出失败 ' + res.status);
          const blob = await res.blob();
          const a = document.createElement('a');
          a.href = URL.createObjectURL(blob);
          const d = new Date();
          a.download = `操作日志-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}.csv`;
          a.click();
          URL.revokeObjectURL(a.href);
          this.toast('已导出 CSV（Excel 可直接打开）', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      logKind(k) { return { write: '写值', login: '登录', config: '配置', alarm: '报警', user: '账号', script: '脚本', hold: '点动' }[k] || k; },

      /* ---------------- 报警 ---------------- */
      async ack(a) {
        try { await api.post(`/alarms/${a.id}/ack`, {}); await this.loadAlarms(); } catch (e) { this.toast(e.message, 'err'); }
      },
      async ackAll() {
        try { await api.post('/alarms/ack-all', {}); await this.loadAlarms(); this.toast('已全部确认', 'ok'); } catch (e) { this.toast(e.message, 'err'); }
      },
      isShelved(a) {
        if (!a) return false;
        if (a.shelved) return true;
        return !!(a.shelved_until && a.shelved_until * 1000 > Date.now());
      },
      async shelve(a) {
        const reason = window.prompt(`搁置「${a.message}」多久？（分钟，1-240）\n搁置期间不响铃不播报，到点自动恢复。`, '15');
        if (reason === null) return;
        const minutes = parseInt(reason, 10);
        if (!minutes || minutes < 1 || minutes > 240) { this.toast('请输入 1-240 之间的分钟数', 'err'); return; }
        const why = window.prompt('搁置原因（必填，会记入审计）：', '');
        if (why === null) return;
        if (!why.trim()) { this.toast('搁置必须填写原因', 'err'); return; }
        try {
          await api.post(`/alarms/${a.id}/shelve`, { minutes, reason: why.trim() });
          await this.loadAlarms();
          this.toast(`已搁置 ${minutes} 分钟`, 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async unshelve(a) {
        try {
          await api.post(`/alarms/${a.id}/unshelve`, {});
          await this.loadAlarms();
          this.toast('已取消搁置', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },

      /* ---------------- 历史 ---------------- */
      tagLabel(id) {
        const t = this.tags.find((x) => x.id === id);
        return t ? `${this.deviceName(t.device_id)} · ${t.name}` : '#' + id;
      },
      compareIds() {
        return [this.histTag, ...this.histCompare.filter((id) => id !== this.histTag)].filter(Boolean);
      },
      addCompare(id) {
        const n = parseInt(id, 10);
        if (!n || n === this.histTag || this.histCompare.includes(n)) return;
        if (this.histCompare.length >= 3) return;
        this.histCompare.push(n);
        this.loadHistory();
      },
      removeCompare(i) {
        this.histCompare.splice(i, 1);
        this.loadHistory();
      },
      async exportHistory() {
        const ids = this.compareIds();
        if (!ids.length) return this.toast('先选一个点位', 'err');
        try {
          const res = await fetch(`/api/history/export.csv?tag_ids=${ids.join(',')}&hours=${this.histHours}`,
            { headers: { Authorization: 'Bearer ' + api.token } });
          if (!res.ok) throw new Error('导出失败（' + res.status + '）');
          const blob = await res.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = `ne-view-history-${this.histHours}h.csv`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 3000);
          this.toast('已导出 ' + ids.length + ' 个点位的趋势数据', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async loadHistory() {
        if (!this.histTag) return;
        /* 快速点菜单时可能连着触发两次，只让最后一次真正画图，避免 ECharts 在 reset 中途被重入 */
        const seq = this._histSeq = (this._histSeq || 0) + 1;
        await this.$nextTick();
        const ids = this.compareIds();
        const res = await api.get(`/history/compare?tag_ids=${ids.join(',')}&hours=${this.histHours}&points=800`);
        if (seq !== this._histSeq) return;
        const list = res.series || [];
        this.histSeries = list.map((s, i) => ({
          tag_id: s.tag_id,
          name: s.device_name ? `${s.device_name} · ${s.name}` : s.name,
          unit: s.unit || '',
          color: HIST_COLORS[i % HIST_COLORS.length],
          stats: s.stats || {}
        }));
        const first = list.find((s) => s.tag_id === this.histTag) || list[0];
        this.histStats = (first && first.stats) || {};
        const el = document.getElementById('histChart');
        if (!el) return;
        try {
          if (!this.histChart || this.histChart.isDisposed()) this.histChart = echarts.init(el);
        } catch (e) {
          return;
        }
        const multi = list.length > 1;
        this.histChart.setOption({
          backgroundColor: 'transparent',
          grid: { left: 60, right: 26, top: multi ? 40 : 26, bottom: 66 },
          legend: multi ? {
            top: 4, right: 10, itemWidth: 12, itemHeight: 8, icon: 'roundRect',
            textStyle: { color: '#9ec3e0', fontSize: 11 }
          } : { show: false },
          tooltip: {
            trigger: 'axis', backgroundColor: 'rgba(8,20,36,.95)',
            borderColor: 'rgba(56,189,248,.3)', textStyle: { color: '#dbeafe', fontSize: 12 }
          },
          xAxis: {
            type: 'time',
            axisLine: { lineStyle: { color: 'rgba(56,189,248,.25)' } },
            axisLabel: { color: '#6f8bad', fontSize: 11 }
          },
          yAxis: {
            type: 'value', scale: true,
            axisLabel: { color: '#6f8bad', fontSize: 11 },
            splitLine: { lineStyle: { color: 'rgba(56,189,248,.08)' } }
          },
          dataZoom: [{ type: 'inside' }, { type: 'slider', height: 16, bottom: 6, borderColor: 'transparent', backgroundColor: 'rgba(56,189,248,.06)', fillerColor: 'rgba(34,211,238,.15)', handleStyle: { color: '#22d3ee' }, textStyle: { color: '#6f8bad' } }],
          series: (list.length ? list : [{ points: [] }]).map((s, i) => ({
            name: this.histSeries[i] ? this.histSeries[i].name : s.name,
            type: 'line', smooth: true, showSymbol: false,
            lineStyle: { color: HIST_COLORS[i % HIST_COLORS.length], width: 2 },
            itemStyle: { color: HIST_COLORS[i % HIST_COLORS.length] },
            areaStyle: i === 0 ? {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: 'rgba(34,211,238,.35)' },
                { offset: 1, color: 'rgba(34,211,238,0)' }
              ])
            } : undefined,
            data: s.points || []
          })),
          color: HIST_COLORS
        }, true);   /* notMerge：曲线条数变少时要整份替换，否则旧序列会残留 */
        try { this.histChart.resize(); } catch (e) { /* 容器切走时忽略 */ }
      },

      /* ---------------- 报警推送 ---------------- */
      fillNotify(cfg) {
        const c = cfg || {};
        const pick = (base, src) => Object.assign({}, base, src || {});
        this.notify = {
          enabled: !!c.enabled,
          min_level: Number(c.min_level || 1),
          merge_sec: Number(c.merge_sec === 0 ? 0 : (c.merge_sec || 60)),
          escalate_on: c.escalate_on !== false,
          escalate_min: Number(c.escalate_min === 0 ? 0 : (c.escalate_min || 15)),
          on_clear: !!c.on_clear,
          quiet_on: !!c.quiet_on,
          quiet_start: c.quiet_start || '22:00',
          quiet_end: c.quiet_end || '07:00',
          wecom: pick(this.notify.wecom, c.wecom),
          dingtalk: pick(this.notify.dingtalk, c.dingtalk),
          mail: pick(this.notify.mail, c.mail)
        };
        if (this.notify.mail.password === '******' || this.notify.mail.has_password) {
          this.notify.mail.password = '';
        }
      },
      notifyPayload() {
        const c = JSON.parse(JSON.stringify(this.notify));
        ['wecom', 'dingtalk', 'mail'].forEach((ch) => {
          delete c[ch].webhook_shown;
          delete c[ch].has_password;
        });
        if (c.mail.password === '******') c.mail.password = '';
        return c;
      },
      async loadNotify() {
        try {
          const res = await api.get('/notify/config');
          this.fillNotify(res.config);
          await this.loadNotifyLog();
        } catch (e) { this.notifyMsg = e.message; }
      },
      async loadNotifyLog() {
        try {
          const res = await api.get('/notify/log?limit=20');
          this.notifyLog = res.rows || [];
        } catch (e) { this.notifyLog = []; }
      },
      async saveNotify() {
        this.notifyBusy = true;
        this.notifyMsg = '';
        try {
          const res = await api.put('/notify/config', { config: this.notifyPayload() });
          this.fillNotify(res.config);
          this.toast('推送设置已保存', 'ok');
          this.notifyMsg = '已保存 ' + new Date().toLocaleTimeString();
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.notifyBusy = false; }
      },
      async testNotify(ch) {
        if (this.notifyTest[ch]) return;
        this.notifyTest[ch] = true;
        try {
          const res = await api.post('/notify/test', { channel: ch });
          this.toast((res.ok ? '✓ ' : '✗ ') + (res.channel_cn || ch) + '：' + (res.message || ''), res.ok ? 'ok' : 'err');
          await this.loadNotifyLog();
        } catch (e) { this.toast(e.message, 'err'); }
        finally { this.notifyTest[ch] = false; }
      },

      /* ---------------- 设置 ---------------- */
      async saveSettings() {
        const values = {};
        ['site_title', 'site_subtitle', 'history_days', 'refresh_ms', 'record_interval'].forEach((k) => { values[k] = String(this.settings[k] || ''); });
        try {
          await api.put('/settings', { values });
          this.toast('设置已保存', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async changePwd() {
        if (!this.pwd.new_password || this.pwd.new_password.length < 6) return this.toast('新密码至少 6 位', 'err');
        if (this.pwd.new_password !== this.pwd.confirm) return this.toast('两次输入不一致', 'err');
        try {
          await api.post('/password', { old_password: this.pwd.old_password, new_password: this.pwd.new_password });
          this.pwd = { old_password: '', new_password: '', confirm: '' };
          this.toast('密码已修改，旧登录状态已失效，请重新登录', 'ok');
          this.logout();
        } catch (e) { this.toast(e.message, 'err'); }
      },
      async downloadBackup() {
        try {
          const data = await api.get('/backup');
          const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
          const a = document.createElement('a');
          a.href = URL.createObjectURL(blob);
          a.download = `ned-backup-${new Date().toISOString().slice(0, 10)}.json`;
          a.click();
          URL.revokeObjectURL(a.href);
          this.toast('备份已下载；其中可能含设备/推送密码，请妥善保管', 'ok');
        } catch (e) { this.toast(e.message, 'err'); }
      },
      restoreBackup(ev) {
        const file = ev.target.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = async () => {
          if (!confirm('导入会覆盖当前全部设备、点位、大屏、脚本、模板和系统设置，确定继续？\n系统会先在本机 data/backups 自动备份当前配置。')) return;
          try {
            const data = JSON.parse(reader.result);
            const res = await api.post('/restore', data);
            await this.loadAll();
            const c = res.counts || {};
            const suffix = (res.warnings || []).length ? `；${res.warnings.length} 条失效引用已留空/移除` : '';
            this.toast(`配置已恢复：${c.screens || 0} 屏、${c.tags || 0} 点位、${c.scripts || 0} 脚本${suffix}`, 'ok');
          } catch (e) { this.toast('导入失败：' + e.message, 'err'); }
        };
        reader.readAsText(file);
        ev.target.value = '';
      },
      async runSelftest() {
        this.testingAll = true;
        for (const d of this.devices) {
          await this.testDevice(d);
        }
        this.testingAll = false;
      }
    },
    async mounted() {
      /* 支持 /admin?token=xxx&view=tags 直达（现场调试、书签收藏用），取到后立刻从地址栏抹掉 */
      const q = new URLSearchParams(location.search);
      if (q.get('token')) {
        api.token = q.get('token');
        this.token = api.token;
        localStorage.setItem('ned_token', api.token);
        history.replaceState({}, '', '/admin' + (q.get('view') ? '?view=' + q.get('view') : ''));
      }
      if (q.get('view') && this.menus.some((m) => m.key === q.get('view'))) this.view = q.get('view');

      if (this.token) {
        try {
          await api.get('/me');
          await this.loadAll();
          this.go(this.view);
        } catch (e) {
          this.logout();
        }
      }
      setInterval(() => { if (this.token) this.loadInfo(); }, 5000);
      setInterval(() => { if (this.token && this.view === 'overview') this.loadAlarms(); }, 4000);
      setInterval(() => { if (this.token && this.view === 'diagnostics') this.loadDiag(); }, 5000);
    }
  }).mount('#app');
})();
