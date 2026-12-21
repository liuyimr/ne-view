/* 数据大屏逻辑：REST 取配置 → WebSocket 推实时 → ECharts 渲染 */
(function () {
  const { createApp } = Vue;
  const PALETTE = ['#22d3ee', '#3b82f6', '#a78bfa', '#34d399', '#f59e0b', '#f43f5e'];
  const DESIGN_W = 1920, DESIGN_H = 1080;

  function rgba(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }
  const pad = (n) => String(n).padStart(2, '0');

  /* ---------- ECharts 容器组件 ---------- */
  const VChart = {
    props: { option: { type: Object, default: null } },
    template: '<div ref="el" class="chart"></div>',
    mounted() {
      this.chart = echarts.init(this.$refs.el, null, { renderer: 'svg' });
      this.render();
      this._ro = new ResizeObserver(() => this.chart && this.chart.resize());
      this._ro.observe(this.$refs.el);
    },
    watch: { option: { handler() { this.render(); }, deep: true } },
    methods: {
      render() {
        if (this.chart && this.option) this.chart.setOption(this.option, true);
      }
    },
    beforeUnmount() {
      this._ro && this._ro.disconnect();
      this.chart && this.chart.dispose();
    }
  };

  createApp({
    components: { VChart },
    data() {
      return {
        screen: {}, widgets: [], tags: [], devices: [], settings: {},
        screens: [], screenId: 1, pagerHidden: false, rotateTimer: null,
        layoutVersion: null, layoutRefreshing: false,
        values: {}, devState: {}, alarms: {}, buf: {},
        clock: '--:--:--', dateText: '', scale: 1, connected: false, ws: null,
        logoOk: true,
        /* 移动端 */
        isMobile: false, mobTab: 'data',
        /* 报警声 / 语音播报 */
        soundOn: localStorage.getItem('ne_sound') !== '0',
        voiceOn: localStorage.getItem('ne_voice') !== '0',
        audioCtx: null, knownAlarms: {},
        /* 组件事件：按住（jog）会话，靠心跳续期，断了由服务端 deadman 兜底 */
        pressedWidget: null, holdTags: [], holdTimer: null,
        /* 写值 / 登录 */
        authToken: localStorage.getItem('ne_screen_token') || '',
        authUser: localStorage.getItem('ne_screen_user') || '',
        authRole: localStorage.getItem('ne_screen_role') || '',
        showLogin: false, loginBusy: false, loginErr: '',
        loginForm: { username: 'admin', password: '', remember: true },
        pendingTag: null, pendingThen: null,
        writeDlg: { open: false, tag: null, value: '', busy: false, msg: '', state: '' },
        /* 页面参数：从 URL 的 p.xxx 读入，切屏动作也能带过来，表达式用 param("xxx") 取 */
        params: {},
        toasts: [], toastSeq: 0
      };
    },
    computed: {
      tagMap() {
        const map = {};
        this.tags.forEach((t) => { map[t.id] = t; });
        return map;
      },
      title() {
        return this.screen.title || this.settings.site_title || 'NE 工业数据大屏';
      },
      subtitle() {
        return this.screen.subtitle || this.settings.site_subtitle || 'INDUSTRIAL DATA CENTER';
      },
      onlineCount() {
        return this.devices.filter((d) => this.devState[d.id] && this.devState[d.id].status === 'online').length;
      },
      alarmList() {
        const order = { hihi: 0, high: 1, low: 2, lolo: 3 };
        /* 先按优先级（P1 高），再按等级，最后按时间 */
        return Object.values(this.alarms).sort((a, b) =>
          (a.priority || order[a.level] + 1 || 9) - (b.priority || order[b.level] + 1 || 9)
          || (order[a.level] ?? 9) - (order[b.level] ?? 9) || b.ts - a.ts);
      },
      /* 隐藏的组件不渲染到大屏 */
      visibleWidgets() {
        return this.widgets.filter((w) => !w.hidden);
      },
      /* 手机视图：把每块屏上的点位拍平成一个列表，去重后按设备排序 */
      mobItems() {
        const seen = new Set();
        const items = [];
        this.visibleWidgets.forEach((w) => {
          if (!['kpi', 'gauge', 'table', 'control', 'bar', 'pie', 'line'].includes(w.type)) return;
          (w.tags || []).forEach((id) => {
            const tag = this.tagOf(id);
            if (!tag || seen.has(id)) return;
            seen.add(id);
            items.push({ tag });
          });
        });
        return items.sort((a, b) => (a.tag.device_id - b.tag.device_id) || String(a.tag.name).localeCompare(String(b.tag.name), 'zh'));
      },
      alarmCount() { return this.alarmList.length; }
    },
    methods: {
      devStatusText(d) {
        const st = (this.devState[d.id] || {}).status;
        if (st === 'online') {
          const lat = this.devState[d.id].latency;
          return lat ? lat + ' ms' : '在线';
        }
        if (st === 'error') return '通讯异常';
        if (st === 'connecting') return '连接中';
        if (st === 'disabled') return '已停用';
        return '离线';
      },
      pos(w) {
        return {
          left: (w.px_x || 0) + 'px',
          top: (w.px_y || 0) + 'px',
          width: (w.px_w || 240) + 'px',
          height: (w.px_h || 130) + 'px',
          zIndex: 2 + (w.z || 0)
        };
      },
      kpiStyle(w) {
        const box = Math.max(70, Number(w.px_h) || 130);
        const size = w.options && w.options.font ? Number(w.options.font)
          : Math.round(Math.min(66, Math.max(22, box * 0.36)));
        return { fontSize: size + 'px' };
      },
      tagOf(id) { return this.tagMap[id]; },
      deviceName(id) {
        const d = this.devices.find((x) => x.id === id);
        return d ? d.name.split('·')[0].trim() : '';
      },
      seriesName(t, counts) {
        if (!counts[t.name] || counts[t.name] < 2) return t.name;
        const dev = this.deviceName(t.device_id);
        const m = dev.match(/^\d+#/);
        const prefix = m ? m[0] : dev.replace(/\s+/g, '').slice(0, 3);
        return `${prefix}${t.name}`;
      },
      nameCounts(items) {
        const counts = {};
        items.forEach((t) => { counts[t.name] = (counts[t.name] || 0) + 1; });
        return counts;
      },
      valOf(id) { const v = this.values[id]; return v ? v.v : undefined; },
      quality(id) { const v = this.values[id]; return v ? v.q : 'bad'; },
      rgba(hex, a) { return rgba(String(hex || '#22d3ee'), a); },
      fmt(v, dec) {
        if (v === null || v === undefined || v === '') return '--';
        if (typeof v === 'boolean') return v ? '运行' : '停止';
        const n = Number(v);
        if (Number.isNaN(n)) return String(v);
        const d = Math.max(0, Math.min(Number(dec) || 0, 4));
        return n.toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d });
      },
      hhmmss(ts) {
        const d = new Date(ts * 1000);
        return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
      },
      levelText(level) {
        return { hihi: '高高', high: '高', low: '低', lolo: '低低' }[level] || level;
      },
      isAlarmCard(w) { return w.options && w.options.source === 'alarms'; },
      kpiValue(w) {
        if (this.isAlarmCard(w)) return this.alarmList.length;
        const vals = (w.tags || []).map((id) => Number(this.valOf(id))).filter((n) => !Number.isNaN(n));
        if (!vals.length) return null;
        if (w.options && w.options.sum) return vals.reduce((a, b) => a + b, 0);
        return vals[0];
      },
      /* ---------------- 阈值联动 ---------------- */
      /* 按顺序匹配第一条命中的规则，命中后返回 {color, blink} */
      ruleOf(w) {
        const rules = (w.options && Array.isArray(w.options.rules)) ? w.options.rules : null;
        if (!rules || !rules.length) return null;
        const v = this.kpiValue(w);
        if (v === null || v === undefined || Number.isNaN(Number(v))) return null;
        const n = Number(v);
        for (const r of rules) {
          const t = Number(r.value);
          if (Number.isNaN(t)) continue;
          const hit = (r.op === '>=' && n >= t) || (r.op === '>' && n > t) ||
                      (r.op === '<=' && n <= t) || (r.op === '<' && n < t) ||
                      (r.op === '==' && n === t);
          if (hit) return r;
        }
        return null;
      },
      /* 面板外观：命中规则时给边框和辉光染色，快接近阈值一眼就能看出来 */
      panelStyle(w) {
        const base = this.pos(w);
        if (w.type === 'text') return base;
        const rule = this.ruleOf(w);
        if (!rule) return base;
        return Object.assign(base, {
          borderColor: this.rgba(rule.color, 0.62),
          boxShadow: `0 0 0 1px ${this.rgba(rule.color, 0.28)}, 0 0 22px ${this.rgba(rule.color, 0.22)}`
        });
      },
      kpiColor(w) {
        const expr = this.exprColor(w);
        if (expr) return expr;
        const rule = this.ruleOf(w);
        return (rule && rule.color) || (w.options && w.options.color) || '#22d3ee';
      },
      /* ---------------- 组件表达式（安全求值，不用 eval） ---------------- */
      tagIdOfRef(ref) {
        if (ref === null || ref === undefined) return null;
        const s = String(ref).trim();
        if (/^\d+$/.test(s)) return Number(s);
        let device = '';
        let name = s;
        if (s.includes('/')) {
          const parts = s.split('/');
          device = parts[0].trim();
          name = parts.slice(1).join('/').trim();
        }
        const hits = this.tags.filter((t) => {
          if (t.name !== name) return false;
          if (!device) return true;
          const d = this.devices.find((x) => x.id === t.device_id) || {};
          return String(d.name || '').includes(device) || this.deviceName(t.device_id).includes(device) ||
            String(t.device_id) === device;
        });
        return hits.length ? hits[0].id : null;
      },
      exprEnv() {
        return {
          tag: (ref) => {
            const id = this.tagIdOfRef(ref);
            return id === null ? undefined : this.valOf(id);
          },
          online: (name) => {
            const n = String(name || '').trim();
            const d = this.devices.find((x) => x.name === n || x.name.split('·')[0].trim() === n);
            return !!d && (this.devState[d.id] || {}).status === 'online';
          },
          param: (key) => this.params[String(key)],
        };
      },
      /* URL 里的 p.xxx（供跳转后目标屏取值），例：?screen=2&p.line=1%23线 */
      readUrlParams() {
        const q = new URLSearchParams(location.search);
        const out = {};
        q.forEach((v, k) => {
          if (k.startsWith('p.') && k.length > 2) out[k.slice(2)] = v;
        });
        return out;
      },
      exprOf(w, kind) {
        const e = w && w.options && w.options.expr;
        return e && typeof e[kind] === 'string' ? e[kind].trim() : '';
      },
      evalExpr(w, kind, fallback) {
        const src = this.exprOf(w, kind);
        if (!src || !window.NEExpr) return fallback;
        try {
          return window.NEExpr.run(src, this.exprEnv());
        } catch (e) {
          return fallback;
        }
      },
      exprVisible(w) {
        const v = this.evalExpr(w, 'visible', true);
        return !(v === false || v === 0 || v === '' || v === null || v === undefined);
      },
      exprColor(w) {
        const c = this.evalExpr(w, 'color', '');
        return typeof c === 'string' && /^(#|rgb|hsl|[a-z]+$)/i.test(c) ? c : '';
      },
      exprText(w) {
        const t = this.evalExpr(w, 'text', '');
        return t === '' || t === null || t === undefined ? w.title : String(t);
      },
      /* ---------------- 报警声 ---------------- */
      armAudio() {
        try {
          const Ctx = window.AudioContext || window.webkitAudioContext;
          if (!Ctx) return;
          this.audioCtx = this.audioCtx || new Ctx();
          if (this.audioCtx.state === 'suspended') this.audioCtx.resume();
        } catch (e) { /* 浏览器不允许就先静默 */ }
      },
      beep(times) {
        if (!this.soundOn || !this.audioCtx) return;
        const ctx = this.audioCtx;
        const n = Math.max(1, Math.min(3, times || 1));
        for (let i = 0; i < n; i++) {
          const t0 = ctx.currentTime + i * 0.26;
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = 'triangle';
          osc.frequency.setValueAtTime(880, t0);
          osc.frequency.exponentialRampToValueAtTime(660, t0 + 0.16);
          gain.gain.setValueAtTime(0.0001, t0);
          gain.gain.exponentialRampToValueAtTime(0.16, t0 + 0.02);
          gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.2);
          osc.connect(gain).connect(ctx.destination);
          osc.start(t0);
          osc.stop(t0 + 0.22);
        }
      },
      toggleSound() {
        this.soundOn = !this.soundOn;
        localStorage.setItem('ne_sound', this.soundOn ? '1' : '0');
        if (this.soundOn) { this.armAudio(); this.beep(1); this.toast('报警声已开启', 'ok'); }
        else this.toast('报警声已静音', '');
      },
      toggleVoice() {
        this.voiceOn = !this.voiceOn;
        localStorage.setItem('ne_voice', this.voiceOn ? '1' : '0');
        if (this.voiceOn) this.speak('语音播报已开启');
        else this.toast('语音播报已关闭', '');
      },
      /* 中文语音播报：浏览器没有中文语音包时静默失败，不影响大屏 */
      speak(text) {
        try {
          if (!text || !window.speechSynthesis) return;
          const u = new SpeechSynthesisUtterance(String(text).slice(0, 80));
          u.lang = 'zh-CN';
          u.rate = 1.05;
          window.speechSynthesis.cancel();
          window.speechSynthesis.speak(u);
        } catch (e) { /* 忽略 */ }
      },
      isShelved(a) {
        if (!a) return false;
        if (a.shelved) return true;
        return !!(a.shelved_until && a.shelved_until * 1000 > Date.now());
      },
      /* 只对「新高报/高报」响，避免每次刷新都叫；已搁置的不响不播 */
      checkAlarms(list) {
        const fresh = list.filter((a) => ['hihi', 'high'].includes(a.level)
          && !this.knownAlarms[a.id] && !this.isShelved(a));
        list.forEach((a) => { this.knownAlarms[a.id] = 1; });
        if (!fresh.length) return;
        this.beep(fresh.length);
        if (this.voiceOn) {
          const txt = fresh.slice(0, 2).map((a) => String(a.message || '').replace(/[：:]/g, ' ')).join('，');
          this.speak(txt);
        }
      },
      async ackAlarm(a) {
        if (!this.authToken) { this.toast('请先登录再确认报警', 'err'); return; }
        try {
          const r = await fetch(`/api/alarms/${a.id}/ack`, {
            method: 'POST', headers: { Authorization: 'Bearer ' + this.authToken }
          });
          if (r.status === 401) { this.authToken = ''; this.toast('登录已过期，请重新登录', 'err'); return; }
          const d = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(d.detail || '确认失败');
          a.ack = 1; a.ack_by = d.ack_by || this.authUser; a.ack_at = d.ack_at;
          this.toast('已确认：' + (a.message || ''), 'ok');
        } catch (e) { this.toast(e.message || '确认失败', 'err'); }
      },
      async shelveAlarm(a) {
        if (!this.authToken) { this.toast('请先登录再搁置报警', 'err'); return; }
        const reason = window.prompt(`搁置「${a.message || '该报警'}」的原因（15 分钟内不再响铃，可填写检修/调试）：`, '');
        if (reason === null) return;
        if (!reason.trim()) { this.toast('搁置必须填写原因', 'err'); return; }
        try {
          const r = await fetch(`/api/alarms/${a.id}/shelve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + this.authToken },
            body: JSON.stringify({ minutes: 15, reason: reason.trim() })
          });
          const d = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(d.detail || '搁置失败');
          a.shelved_until = d.shelved_until; a.shelve_reason = reason.trim(); a.ack = 1;
          this.toast('已搁置 15 分钟：' + reason.trim(), 'ok');
        } catch (e) { this.toast(e.message || '搁置失败', 'err'); }
      },
      rowLimit(w) {
        const h = Number(w.px_h) || 130;
        return Math.max(2, Math.floor((h - 70) / 28));
      },
      alarmRows(w) {
        const h = Number(w.px_h) || 130;
        return Math.max(1, Math.floor((h - 72) / 44));
      },
      ctrlRows(w) {
        const h = Number(w.px_h) || 130;
        return Math.max(1, Math.floor((h - 54) / 47));
      },
      tableRows(w) {
        const h = Number(w.px_h) || 130;
        return Math.max(1, Math.floor((h - 70) / 34));
      },
      statusChips(w) {
        const h = Number(w.px_h) || 130;
        return Math.max(1, Math.floor((h - 50) / 62));
      },

      /* ---------------- 写值 ---------------- */
      isBoolTag(t) { return t && (t.data_type === 'bool'); },
      writableTagOf(w) {
        if (!['kpi', 'gauge'].includes(w.type)) return null;
        const t = this.tagOf((w.tags || [])[0]);
        return t && t.writable ? t : null;
      },
      ctrlTags(w) { return (w.tags || []).map((id) => this.tagOf(id)).filter((t) => t && t.writable); },

      /* ---------------- 操作元件：写权限 / 在线判断 ---------------- */
      devOfTag(t) { return t ? this.devices.find((d) => d.id === t.device_id) : null; },
      devOnline(t) {
        const d = this.devOfTag(t);
        const st = d ? (this.devState[d.id] || {}).status : 'offline';
        return st === 'online';
      },
      roleAllowed(t) {
        if (!t) return false;
        if (this.authRole === 'admin') return true;
        const allow = String(t.write_roles || '').split(',').filter(Boolean);
        return !allow.length || allow.includes(this.authRole);
      },
      canWrite(t) { return !!(t && t.writable && this.devOnline(t) && this.roleAllowed(t)); },
      writeDenyReason(t) {
        if (!t) return '未绑定点位';
        if (!t.writable) return '该点位未开启写入权限';
        if (!this.devOnline(t)) return '设备离线，暂不能写值';
        if (!this.roleAllowed(t)) return '当前账号没有该点位的写权限';
        return '';
      },
      /* 统一入口：未登录先弹登录，登录后再回到原动作 */
      ensureWritable(t, then) {
        const deny = this.writeDenyReason(t);
        if (deny) { this.toast(deny, 'err'); return false; }
        if (!this.authToken) {
          this.pendingTag = t;
          this.pendingThen = then || null;
          this.openLogin();
          return false;
        }
        return true;
      },
      confirmBox(text) {
        return window.confirm(text);
      },
      async sendWrite(t, value) {
        const res = await fetch(`/api/tags/${t.id}/write`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + this.authToken },
          body: JSON.stringify({ value })
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) {
          this.authToken = '';
          localStorage.removeItem('ne_screen_token');
          throw new Error('登录已过期，请重新登录');
        }
        if (!res.ok) throw new Error(data.detail || '写入失败');
        return data;
      },
      async sendPulse(t, value, ms) {
        const res = await fetch(`/api/tags/${t.id}/pulse`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + this.authToken },
          body: JSON.stringify({ value, ms })
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) {
          this.authToken = '';
          localStorage.removeItem('ne_screen_token');
          throw new Error('登录已过期，请重新登录');
        }
        if (!res.ok) throw new Error(data.detail || '点动失败');
        return data;
      },
      async doWrite(t, value, okText) {
        try {
          await this.sendWrite(t, value);
          this.toast(okText || `${t.name} 已下发`, 'ok');
        } catch (e) {
          this.toast(e.message || '写入失败', 'err');
        }
      },
      async doPulse(t, value, ms, okText) {
        try {
          await this.sendPulse(t, value, ms);
          this.toast(okText || `${t.name} 点动 ${ms}ms`, 'ok');
        } catch (e) {
          this.toast(e.message || '点动失败', 'err');
        }
      },
      /* ---------------- 操作元件：按钮 / 指示灯 / 设备面板 ---------------- */
      btnTag(w) { return this.tagOf((w.tags || [])[0]); },
      btnVal(w) { const t = this.btnTag(w); return t ? this.valOf(t.id) : undefined; },
      btnOn(w) {
        const v = this.btnVal(w);
        return v === true || v === 1 || v === '1' || v === 'on';
      },
      btnText(w) {
        const o = w.options || {};
        if (o.action === 'on') return o.text || o.on_text || '启动';
        if (o.action === 'off') return o.text || o.off_text || '停止';
        if (o.action === 'pulse') return o.text || '点动';
        if (o.action === 'set') return o.text || '设定值…';
        return this.btnOn(w) ? (o.on_text || '停止') : (o.off_text || '启动');
      },
      btnIcon(w) {
        const a = (w.options || {}).action || 'toggle';
        if (a === 'pulse') return '⟳';
        if (a === 'set') return '✎';
        if (a === 'on') return '▶';
        if (a === 'off') return '■';
        return this.btnOn(w) ? '■' : '▶';
      },
      btnStyle(w) {
        const o = w.options || {};
        const c = o.color || '#22d3ee';
        const t = this.btnTag(w);
        const dis = !this.canWrite(t);
        return {
          '--btn': c,
          borderColor: this.rgba(c, dis ? 0.18 : 0.5),
          background: `linear-gradient(180deg, ${this.rgba(c, dis ? 0.06 : 0.2)}, ${this.rgba(c, 0.04)})`,
          color: dis ? 'rgba(203,213,225,.5)' : '#e8f4ff',
          cursor: dis ? 'not-allowed' : 'pointer'
        };
      },
      btnTitle(w) {
        const t = this.btnTag(w);
        return this.writeDenyReason(t) || (this.authToken ? '点击下发' : '点击后需登录');
      },
      async pressButton(w) {
        const t = this.btnTag(w);
        if (!t) { this.toast('按钮未绑定点位', 'err'); return; }
        if (!this.ensureWritable(t, () => this.pressButton(w))) return;
        const o = w.options || {};
        const action = o.action || 'toggle';
        let value = 1, ms = Number(o.pulse_ms) || 800;
        if (action === 'toggle') value = this.btnOn(w) ? 0 : 1;
        else if (action === 'off') value = 0;
        else if (action === 'set') { this.openWrite(t); return; }
        const txt = action === 'toggle' ? (value ? (o.on_text || '启动') : (o.off_text || '停止')) : this.btnText(w);
        if (o.confirm !== false && action !== 'pulse') {
          const q = (o.confirm_text || `确认对「${t.name}」执行 ${txt} 吗？`).replace('{name}', t.name);
          if (!this.confirmBox(q)) return;
        }
        if (action === 'pulse') await this.doPulse(t, value, ms, `${t.name} 点动`);
        else await this.doWrite(t, value, `${t.name} → ${value ? '开' : '关'}`);
      },
      lampTag(w) { return this.tagOf((w.tags || [])[0]); },
      lampOf(w) {
        const t = this.lampTag(w);
        const o = w.options || {};
        const states = Array.isArray(o.states) && o.states.length ? o.states
          : [{ v: 0, text: '停止', color: '#64748b' }, { v: 1, text: '运行', color: '#22c55e' }];
        const v = t ? this.valOf(t.id) : undefined;
        const bad = t ? this.quality(t.id) === 'bad' : true;
        let hit = null;
        if (!bad && v !== undefined) {
          const num = Number(v);
          hit = states.find((s) => String(s.v) === String(v) || (!Number.isNaN(num) && Number(s.v) === num));
        }
        return {
          tag: t, bad, states,
          text: bad ? '通讯异常' : (hit ? hit.text : this.fmt(v, t && t.decimals)),
          color: bad ? '#475569' : (hit ? (hit.color || '#22d3ee') : '#22d3ee'),
          blink: !bad && !!(o.blink && hit && hit.blink !== false && String(hit.v) !== '0')
        };
      },
      fpSlot(w, key) { return this.tagOf((((w.options || {}).slots) || {})[key]); },
      /* 面板上的运行/故障灯：故障点支持常闭（fault_nc），现场急停/故障回路多为常闭 */
      fpLamp(w, key) {
        const t = this.fpSlot(w, key);
        if (!t) return { text: '未绑定', color: '#475569', blink: false };
        const o = w.options || {};
        const v = this.valOf(t.id);
        const bad = this.quality(t.id) === 'bad';
        let on = v === true || v === 1 || v === '1' || v === 'on';
        if (key === 'fault' && o.fault_nc) on = !on;
        if (bad) return { text: '通讯异常', color: '#475569', blink: false };
        if (key === 'fault') {
          return { text: on ? '故障' : '正常', color: on ? '#f43f5e' : '#22c55e', blink: on };
        }
        return { text: on ? '运行' : '停止', color: on ? '#22c55e' : '#64748b', blink: false };
      },
      fpMode(w) {
        const t = this.fpSlot(w, 'mode');
        if (!t) return '';
        const v = this.valOf(t.id);
        const on = v === true || v === 1 || v === '1';
        return `${t.name}：${on ? '自动' : '手动'}`;
      },
      fpVal(w, key) {
        const t = this.fpSlot(w, key);
        if (!t) return '--';
        const v = this.valOf(t.id);
        if (v === undefined) return '--';
        return `${this.fmt(v, t.decimals ?? 0)}${t.unit || ''}`;
      },
      async fpPress(w, key) {
        const t = this.fpSlot(w, key);
        if (!t) { this.toast('该按钮未绑定点位', 'err'); return; }
        if (!this.ensureWritable(t, () => this.fpPress(w, key))) return;
        const o = w.options || {};
        const label = { start: '启动', stop: '停止', reset: '复位' }[key] || key;
        if (o.confirm !== false) {
          const q = (o.confirm_text || `确认对「${t.name}」执行 ${label} 吗？`).replace('{name}', t.name);
          if (!this.confirmBox(q)) return;
        }
        await this.doPulse(t, 1, Number(o.pulse_ms) || 800, `${t.name}：${label}指令已下发`);
      },
      toast(msg, type) {
        const id = ++this.toastSeq;
        this.toasts.push({ id, msg, type: type || '' });
        setTimeout(() => { this.toasts = this.toasts.filter((t) => t.id !== id); }, 3200);
      },

      /* ---------------- 组件事件（点击 / 按下 / 弹起） ----------------
         写值类动作全部由服务端按动作链执行并审计；前端只处理切屏、显隐、
         弹窗、链接、声音这类无副作用动作，避免浏览器端被注入任意脚本。 */
      authHeaders() {
        const h = {};
        if (this.authToken) h.Authorization = 'Bearer ' + this.authToken;
        return h;
      },
      wEvents(w) {
        const e = (w.options || {}).events;
        return e && typeof e === 'object' ? e : {};
      },
      eventList(w, ev) {
        const a = this.wEvents(w)[ev];
        return Array.isArray(a) ? a.filter((x) => x && x.act) : [];
      },
      hasEvent(w, ev) {
        return this.eventList(w, ev).length > 0;
      },
      /* 事件链首个动作是 confirm 时，前端先弹确认，取消则整链不执行 */
      needsConfirm(w, ev) {
        const a = this.eventList(w, ev)[0];
        return !!(a && a.act === 'confirm');
      },
      async runEvents(w, ev, fallback) {
        const acts = this.eventList(w, ev);
        if (!acts.length) { if (fallback) fallback(); return; }
        const head = acts[0];
        if (head && head.act === 'confirm') {
          const label = { onPress: '按下', onRelease: '弹起' }[ev] || '点击';
          const q = (head.text || `确认执行「${w.title || '该组件'}」的${label}动作？`)
            .replace('{name}', w.title || '');
          if (!this.confirmBox(q)) return;
        }
        try {
          const r = await fetch(`/api/screen/${this.screenId}/event`, {
            method: 'POST',
            headers: Object.assign({ 'Content-Type': 'application/json' }, this.authHeaders()),
            body: JSON.stringify({ widget_id: w.id, event: ev })
          });
          if (r.status === 401) { this.authToken = ''; this.toast('登录已过期，请重新登录', 'err'); return; }
          const d = await r.json().catch(() => ({}));
          if (d.throttled) return;
          if (!d.ok) this.toast(d.error || '事件执行失败', 'err');
          (d.results || []).forEach((x) => {
            if (x.act === 'hold' && x.ok && x.tag_id) this.startHoldBeat(x.tag_id, w);
            else if (x.act === 'release' && x.ok && x.tag_id) this.stopHold(x.tag_id);
          });
          this.applySteps(d.steps || []);
        } catch (e) { this.toast('事件请求失败，请检查网络', 'err'); }
      },
      applySteps(steps) {
        steps.forEach((s) => {
          if (!s) return;
          if (s.act === 'nav') {
            /* 切屏动作可带参数：目标屏用 param("名称") 取，刷新也不丢 */
            if (s.params && typeof s.params === 'object') this.params = Object.assign({}, s.params);
            this.loadScreen(s.screen);
          }
          else if (s.act === 'show') this.setWidgetHidden(s.widget, false);
          else if (s.act === 'hide') this.setWidgetHidden(s.widget, true);
          else if (s.act === 'open_url' && s.url) window.open(s.url, '_blank', 'noopener');
          else if (s.act === 'sound') {
            if (s.kind === 'speak') this.speak(s.text);
            else { this.armAudio(); this.beep(1); }
          } else if (s.act === 'toast' && s.text) this.toast(s.text, 'ok');
        });
      },
      /* 运行时显隐只改本地，不动后端配置，刷新后恢复设计态 */
      setWidgetHidden(id, hidden) {
        const w = this.widgets.find((x) => x.id === id);
        if (!w) return;
        w.hidden = !!hidden;
        this.widgets = this.widgets.slice();
      },
      widgetClick(w, fallback) {
        if (this.hasEvent(w, 'onClick')) { this.runEvents(w, 'onClick', fallback); return; }
        if (fallback) fallback();
      },
      widgetDown(w) {
        this.pressedWidget = w.id;
        if (this.hasEvent(w, 'onPress')) this.runEvents(w, 'onPress');
      },
      widgetUp(w) {
        if (!w || this.pressedWidget === w.id) this.pressedWidget = null;
        if (w && this.hasEvent(w, 'onRelease')) this.runEvents(w, 'onRelease');
        this.releaseAllHolds();          /* 没配 onRelease 也要兜底松手 */
      },
      /* 按住心跳：800ms 一次，断网/切后台超过 2.5s 由服务端自动写 0 */
      startHoldBeat(tagId, w) {
        if (!tagId) return;
        if (!this.holdTags.includes(tagId)) this.holdTags.push(tagId);
        if (!this.holdTimer) this.holdTimer = setInterval(() => this.beatHolds(), 800);
        if (this.pressedWidget === null || (w && this.pressedWidget !== w.id)) this.stopHold(tagId);
      },
      async beatHolds() {
        if (!this.holdTags.length) {
          clearInterval(this.holdTimer);
          this.holdTimer = null;
          return;
        }
        for (const tid of [...this.holdTags]) {
          try {
            const r = await fetch(`/api/tags/${tid}/hold/heartbeat`, { method: 'POST', headers: this.authHeaders() });
            const d = await r.json().catch(() => ({}));
            if (!r.ok || d.ok === false || d.expired) this.holdTags = this.holdTags.filter((x) => x !== tid);
          } catch (e) { /* 断网就交给服务端 deadman */ }
        }
      },
      async stopHold(tagId) {
        this.holdTags = this.holdTags.filter((x) => x !== tagId);
        if (!this.holdTags.length && this.holdTimer) {
          clearInterval(this.holdTimer);
          this.holdTimer = null;
        }
        try { await fetch(`/api/tags/${tagId}/hold/release`, { method: 'POST', headers: this.authHeaders() }); } catch (e) { /* 已超时复位 */ }
      },
      releaseAllHolds() {
        const tids = [...this.holdTags];
        if (!tids.length) return;
        if (this.holdTimer) { clearInterval(this.holdTimer); this.holdTimer = null; }
        this.holdTags = [];
        tids.forEach((tid) => {
          fetch(`/api/tags/${tid}/hold/release`, { method: 'POST', headers: this.authHeaders() }).catch(() => {});
        });
      },
      openLogin() {
        this.loginErr = '';
        this.loginForm.password = '';
        this.showLogin = true;
      },
      async doLogin() {
        if (this.loginBusy) return;
        this.loginBusy = true;
        this.loginErr = '';
        try {
          const res = await fetch('/api/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              username: this.loginForm.username.trim(),
              password: this.loginForm.password,
              days: this.loginForm.remember ? 30 : 0
            })
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '登录失败');
          this.authToken = data.token;
          this.authUser = data.username;
          this.authRole = data.role || '';
          localStorage.setItem('ne_screen_token', data.token);
          localStorage.setItem('ne_screen_user', data.username);
          localStorage.setItem('ne_screen_role', this.authRole);
          this.showLogin = false;
          const rn = { admin: '管理员', engineer: '工程师', operator: '操作员' }[this.authRole] || this.authRole;
          this.toast(`已登录：${data.username}${rn ? '（' + rn + '）' : ''}，可下发写值`, 'ok');
          const tag = this.pendingTag, then = this.pendingThen;
          this.pendingTag = null;
          this.pendingThen = null;
          if (then) then();
          else if (tag) this.openWrite(tag);
        } catch (e) {
          this.loginErr = e.message || '登录失败';
        } finally {
          this.loginBusy = false;
        }
      },
      logout() {
        this.authToken = '';
        this.authUser = '';
        this.authRole = '';
        localStorage.removeItem('ne_screen_token');
        localStorage.removeItem('ne_screen_user');
        localStorage.removeItem('ne_screen_role');
        this.toast('已退出，大屏恢复只读', '');
      },
      requireAuth(tag) {
        if (this.authToken) return true;
        this.pendingTag = tag;
        this.openLogin();
        return false;
      },
      askWrite(tag) {
        if (!tag) return;
        if (!this.ensureWritable(tag, () => this.openWrite(tag))) return;
        this.openWrite(tag);
      },
      openWrite(tag) {
        const cur = this.valOf(tag.id);
        const isBool = this.isBoolTag(tag);
        this.writeDlg = {
          open: true, tag,
          value: isBool ? (cur ? 1 : 0) : (cur === undefined || cur === null ? '' : String(cur)),
          busy: false, msg: '', state: ''
        };
        this.$nextTick(() => {
          const el = this.$refs.setterInput;
          if (el) { el.focus(); el.select && el.select(); }
        });
      },
      closeWrite() { this.writeDlg.open = false; },
      stepValue(dir) {
        const t = this.writeDlg.tag;
        const base = Number(this.writeDlg.value) || 0;
        const unitStep = Math.pow(10, -(Number(t && t.decimals) || 0)) || 1;
        const step = unitStep >= 1 ? 1 : unitStep * 10;
        const next = Math.round((base + dir * step) * 1e6) / 1e6;
        this.writeDlg.value = String(next);
      },
      readbackMatches(tag, back, target) {
        if (back === null || back === undefined) return false;
        if (this.isBoolTag(tag)) {
          const truth = (v) => [true, 1, '1', 'true', 'on', 'yes', '开', '是'].includes(
            typeof v === 'string' ? v.toLowerCase() : v);
          return truth(back) === truth(target);
        }
        const a = Number(back), b = Number(target);
        if (Number.isFinite(a) && Number.isFinite(b)) {
          const tolerance = Math.pow(10, -Math.max(0, Number(tag.decimals ?? 2))) / 2;
          return Math.abs(a - b) <= Math.max(1e-9, tolerance);
        }
        return String(back) === String(target);
      },
      async submitWrite() {
        const dlg = this.writeDlg;
        if (dlg.busy || !dlg.tag) return;
        const t = dlg.tag;
        let value;
        if (this.isBoolTag(t)) {
          value = Number(dlg.value) !== 0;
        } else {
          value = Number(dlg.value);
          if (Number.isNaN(value)) { dlg.state = 'err'; dlg.msg = '请输入数字'; return; }
        }
        dlg.busy = true;
        dlg.state = '';
        dlg.msg = '正在下发…';
        try {
          const res = await fetch(`/api/tags/${t.id}/write`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + this.authToken },
            body: JSON.stringify({ value })
          });
          const data = await res.json().catch(() => ({}));
          if (res.status === 401) {
            this.authToken = '';
            localStorage.removeItem('ne_screen_token');
            throw new Error('登录已过期，请重新登录');
          }
          if (!res.ok) throw new Error(data.detail || '写入失败');
          dlg.state = 'ok';
          dlg.msg = '已下发，等待 PLC 回读…';
          this.toast(`已下发 ${t.name} = ${value}${t.unit || ''}`, 'ok');
          setTimeout(() => {
            const live = this.valOf(t.id);
            const now = live === undefined || live === null ? data.readback : live;
            if (dlg.open && dlg.tag && dlg.tag.id === t.id) {
              if (this.readbackMatches(t, now, value)) {
                dlg.msg = `回读确认：${this.fmt(now, t.decimals ?? 1)} ${t.unit || ''}`;
                dlg.state = 'ok';
              } else if (now === undefined || now === null) {
                dlg.msg = '已下发，但暂未收到回读值，请稍后核对设备状态';
                dlg.state = '';
              } else {
                dlg.msg = `当前回读 ${this.fmt(now, t.decimals ?? 1)}，与目标 ${value} 不一致（可能被 PLC 程序覆盖或写入地址不对）`;
                dlg.state = '';
              }
            }
          }, 1500);
        } catch (e) {
          dlg.state = 'err';
          dlg.msg = e.message || '写入失败';
          this.toast(e.message || '写入失败', 'err');
        } finally {
          dlg.busy = false;
        }
      },
      async toggleBool(t, w) {
        if (!this.ensureWritable(t, () => this.toggleBool(t, w))) return;
        const target = !(this.valOf(t.id) === true || this.valOf(t.id) === 1);
        const o = (w && w.options) || {};
        if (o.confirm === true) {
          const q = (o.confirm_text || `确认将「${t.name}」切换为 ${target ? '运行' : '停止'} 吗？`).replace('{name}', t.name);
          if (!this.confirmBox(q)) return;
        }
        await this.doWrite(t, target, `${t.name} → ${target ? '运行' : '停止'}`);
      },

      /* ---------------- 图表配置 ---------------- */
      lineOption(w) {
        const series = [];
        const items = (w.tags || []).map((id) => this.tagOf(id)).filter(Boolean);
        const counts = this.nameCounts(items);
        (w.tags || []).forEach((id, i) => {
          const t = this.tagOf(id);
          if (!t) return;
          const color = PALETTE[i % PALETTE.length];
          series.push({
            name: this.seriesName(t, counts), type: 'line', smooth: true, showSymbol: false, animation: false,
            lineStyle: { width: 1.8, color },
            itemStyle: { color },
            areaStyle: {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: rgba(color, 0.26) },
                { offset: 1, color: rgba(color, 0) }
              ])
            },
            data: this.buf[String(id)] || []
          });
        });
        return {
          animation: false,
          grid: { left: 46, right: 16, top: 30, bottom: 26 },
          tooltip: {
            trigger: 'axis',
            backgroundColor: 'rgba(8,20,36,.94)',
            borderColor: 'rgba(56,189,248,.3)',
            textStyle: { color: '#dbeafe', fontSize: 11 },
            axisPointer: { lineStyle: { color: 'rgba(56,189,248,.35)' } }
          },
          legend: {
            top: 2, right: 8, itemWidth: 10, itemHeight: 4, itemGap: 12,
            textStyle: { color: '#8fb0d4', fontSize: 11 }
          },
          xAxis: {
            type: 'time',
            min: Date.now() - 5 * 60 * 1000,
            max: Date.now() + 2000,
            axisLine: { lineStyle: { color: 'rgba(56,189,248,.22)' } },
            axisLabel: { color: '#6f8bad', fontSize: 10, formatter: '{HH}:{mm}:{ss}' },
            splitLine: { show: false }
          },
          yAxis: {
            type: 'value', scale: true,
            axisLabel: { color: '#6f8bad', fontSize: 10 },
            splitLine: { lineStyle: { color: 'rgba(56,189,248,.08)' } }
          },
          series
        };
      },

      barOption(w) {
        const items = (w.tags || []).map((id) => this.tagOf(id)).filter(Boolean);
        const counts = this.nameCounts(items);
        const names = items.map((t) => this.seriesName(t, counts)).map((n) => (n.length > 8 ? n.slice(0, 8) : n));
        const data = items.map((t) => Number(this.valOf(t.id)) || 0);
        const unit = (w.options && w.options.unit) || (items[0] ? items[0].unit : '');
        return {
          animationDuration: 320,
          grid: { left: 46, right: 18, top: 26, bottom: 30 },
          tooltip: {
            trigger: 'axis', backgroundColor: 'rgba(8,20,36,.94)',
            borderColor: 'rgba(56,189,248,.3)', textStyle: { color: '#dbeafe', fontSize: 11 },
            valueFormatter: (v) => `${v} ${unit}`
          },
          xAxis: {
            type: 'category', data: names,
            axisLine: { lineStyle: { color: 'rgba(56,189,248,.22)' } },
            axisTick: { show: false },
            axisLabel: { color: '#8fb0d4', fontSize: 11 }
          },
          yAxis: {
            type: 'value',
            axisLabel: { color: '#6f8bad', fontSize: 10 },
            splitLine: { lineStyle: { color: 'rgba(56,189,248,.08)' } }
          },
          series: [{
            type: 'bar', barWidth: '42%', data,
            itemStyle: {
              borderRadius: [3, 3, 0, 0],
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: '#22d3ee' },
                { offset: 1, color: 'rgba(59,130,246,.25)' }
              ])
            },
            label: {
              show: true, position: 'top', color: '#bfe9ff', fontSize: 11,
              formatter: (p) => (Number(p.value) || 0).toFixed(0)
            }
          }]
        };
      },

      pieOption(w) {
        const items = (w.tags || []).map((id) => this.tagOf(id)).filter(Boolean);
        const counts = this.nameCounts(items);
        const data = items.map((t, i) => ({
          name: this.seriesName(t, counts), value: Math.abs(Number(this.valOf(t.id)) || 0),
          itemStyle: { color: PALETTE[i % PALETTE.length] }
        }));
        const total = data.reduce((a, b) => a + b.value, 0);
        return {
          animationDuration: 400,
          tooltip: {
            trigger: 'item', backgroundColor: 'rgba(8,20,36,.94)',
            borderColor: 'rgba(56,189,248,.3)', textStyle: { color: '#dbeafe', fontSize: 11 },
            formatter: (p) => `${p.name}<br/>${p.value.toFixed(1)} (${p.percent}%)`
          },
          legend: {
            bottom: 0, left: 'center', itemWidth: 8, itemHeight: 8, itemGap: 10,
            textStyle: { color: '#8fb0d4', fontSize: 11 }
          },
          graphic: [{
            type: 'text', left: 'center', top: '38%',
            style: {
              text: total.toFixed(0),
              fill: '#eafcff', fontSize: 24, fontWeight: 600,
              fontFamily: 'Bahnschrift, DIN Alternate, sans-serif', textAlign: 'center'
            }
          }, {
            type: 'text', left: 'center', top: '50%',
            style: { text: 'kW 合计', fill: '#5f7d9e', fontSize: 11, textAlign: 'center' }
          }],
          series: [{
            type: 'pie', radius: ['48%', '68%'], center: ['50%', '44%'],
            avoidLabelOverlap: true, label: { show: false },
            labelLine: { show: false },
            itemStyle: { borderColor: '#071120', borderWidth: 2 },
            data
          }]
        };
      },

      gaugeOption(w) {
        const t = this.tagOf((w.tags || [])[0]);
        const value = Number(this.valOf((w.tags || [])[0])) || 0;
        const min = w.options && w.options.min !== undefined ? w.options.min : 0;
        const max = w.options && w.options.max !== undefined ? w.options.max : 100;
        const unit = (w.options && w.options.unit) || (t ? t.unit : '');
        const rule = this.ruleOf(w);
        return {
          animationDuration: 500,
          series: [{
            type: 'gauge', min, max,
            startAngle: 215, endAngle: -35, radius: '92%', center: ['50%', '58%'],
            progress: {
              show: true, width: 9, roundCap: true,
              itemStyle: {
                color: rule ? rule.color : new echarts.graphic.LinearGradient(0, 0, 1, 1, [
                  { offset: 0, color: '#22d3ee' },
                  { offset: 1, color: '#3b82f6' }
                ])
              }
            },
            axisLine: { lineStyle: { width: 9, color: [[1, 'rgba(56,189,248,.12)']] } },
            pointer: { width: 3, length: '56%', itemStyle: { color: '#8fe8ff' } },
            anchor: { show: true, size: 8, itemStyle: { color: '#8fe8ff' } },
            axisTick: { distance: -14, length: 4, lineStyle: { color: 'rgba(56,189,248,.3)' } },
            splitLine: { distance: -16, length: 8, lineStyle: { color: 'rgba(56,189,248,.45)', width: 1.5 } },
            axisLabel: { distance: 12, color: '#5f7d9e', fontSize: 10 },
            detail: {
              valueAnimation: true, offsetCenter: [0, '42%'],
              formatter: (v) => `${Number(v).toFixed(1)}${unit ? ' ' + unit : ''}`,
              color: '#eafcff', fontSize: 22,
              fontFamily: 'Bahnschrift, DIN Alternate, sans-serif'
            },
            title: { show: false },
            data: [{ value }]
          }]
        };
      },

      /* ---------------- 数据 ---------------- */
      async boot() {
        this.applyTokenFromUrl();
        const q = new URLSearchParams(location.search);
        const want = parseInt(q.get('screen') || '1', 10);
        this.screenId = Number.isNaN(want) || want < 1 ? 1 : want;
        this.params = this.readUrlParams();
        const res = await fetch('/api/monitor/bootstrap?screen_id=' + this.screenId,
          { headers: this.authHeaders() });
        const boot = await res.json();
        this.screen = boot.screen || {};
        this.widgets = (boot.screen && boot.screen.widgets) || [];
        this.screens = boot.screens || [];
        if (this.screen.id) this.screenId = this.screen.id;   /* 无权看原屏时后端会回退 */
        if (this.screens.length && !this.screens.some((s) => s.id === this.screenId)) {
          this.screenId = this.screens[0].id;
          await this.loadScreen(this.screenId);
        }
        this.tags = boot.tags || [];
        this.devices = boot.devices || [];
        this.settings = boot.settings || {};
        this.layoutVersion = Number(boot.layout_version || 0);
        this.values = boot.values || {};
        this.deviceStateApply({ devices: boot.device_state, stats: {} });
        (boot.alarms || []).forEach((a) => { this.alarms[a.tag_id] = a; });
        await this.prefill();
        this.connectWS();
        this.setupRotate();
        this.hidePagerLater();
      },

      /* ---------- 多屏 ---------- */
      /* params 传对象=替换，传 null=清空，不传=沿用当前（切屏动作带参时用） */
      async loadScreen(id, params) {
        if (params === null) this.params = {};
        else if (params && typeof params === 'object') this.params = Object.assign({}, params);
        try {
          const r = await fetch('/api/screen?screen_id=' + id, { headers: this.authHeaders() });
          if (r.status === 403) { this.toast('当前账号没有这块屏幕的查看权限', 'err'); return; }
          const s = await r.json();
          this.screenId = id;
          this.screen = s || {};
          this.widgets = (s && s.widgets) || [];
          await this.prefill();
        } catch (e) { /* 保持旧屏，等下一轮轮询 */ }
        const url = new URL(location.href);
        url.searchParams.set('screen', String(this.screenId));
        Array.from(url.searchParams.keys()).forEach((k) => {
          if (k.startsWith('p.')) url.searchParams.delete(k);
        });
        Object.keys(this.params || {}).forEach((k) => {
          url.searchParams.set('p.' + k, String(this.params[k]));
        });
        history.replaceState(null, '', url.pathname + '?' + url.searchParams.toString());
      },
      async reloadLayout(version) {
        if (this.layoutRefreshing) return;
        this.layoutRefreshing = true;
        try {
          const res = await fetch('/api/monitor/bootstrap?screen_id=' + this.screenId,
            { headers: this.authHeaders() });
          if (!res.ok) throw new Error('画面配置刷新失败');
          const boot = await res.json();
          this.screen = boot.screen || {};
          this.widgets = (boot.screen && boot.screen.widgets) || [];
          this.screens = boot.screens || [];
          if (this.screen.id) this.screenId = this.screen.id;
          this.tags = boot.tags || [];
          this.devices = boot.devices || [];
          this.settings = boot.settings || {};
          this.layoutVersion = Number(version || boot.layout_version || 0);
          this.values = Object.assign({}, this.values, boot.values || {});
          this.deviceStateApply({ devices: boot.device_state, stats: {} });
          (boot.alarms || []).forEach((a) => { this.alarms[a.tag_id] = a; });
          await this.prefill();
          this.setupRotate();
          this.toast('画面配置已自动更新', 'ok');
        } catch (e) { /* 保留当前画面，下一帧配置版本仍会触发重试 */ }
        finally { this.layoutRefreshing = false; }
      },
      screenLabel(s) { return s.name || ('第 ' + s.id + ' 屏'); },
      setupRotate() {
        clearInterval(this.rotateTimer);
        const opt = (this.screen && this.screen.options) || {};
        const sec = Number(opt.rotate || 0);
        if (sec > 0 && this.screens.length > 1) {
          this.rotateTimer = setInterval(() => {
            const ids = this.screens.map((s) => s.id);
            const i = ids.indexOf(this.screenId);
            this.loadScreen(ids[(i + 1) % ids.length], null);
          }, sec * 1000);
        }
      },
      hidePagerLater() {
        if (this.screens.length < 2) return;
        setTimeout(() => { this.pagerHidden = true; }, 8000);
      },
      revealPager() {
        this.pagerHidden = false;
        clearTimeout(this._pagerT);
        this._pagerT = setTimeout(() => { this.pagerHidden = true; }, 6000);
      },

      /* ←/→ 翻页，Home/End 跳到首/末屏（现场用无线键盘或遥控器很顺手） */
      stepScreen(delta) {
        if (this.screens.length < 2) return;
        const ids = this.screens.map((s) => s.id);
        const i = ids.indexOf(this.screenId);
        const n = ids.length;
        const next = ids[((i + delta) % n + n) % n];
        this.loadScreen(next, null);
        this.revealPager();
      },
      firstScreen() { this.screens.length && this.loadScreen(this.screens[0].id, null); this.revealPager(); },
      lastScreen() {
        const n = this.screens.length;
        n && this.loadScreen(this.screens[n - 1].id, null);
        this.revealPager();
      },
      onKey(e) {
        const t = e.target;
        if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
        if (e.key === 'ArrowLeft' || e.key === 'PageUp') { e.preventDefault(); this.stepScreen(-1); }
        else if (e.key === 'ArrowRight' || e.key === 'PageDown') { e.preventDefault(); this.stepScreen(1); }
        else if (e.key === 'Home') { e.preventDefault(); this.firstScreen(); }
        else if (e.key === 'End') { e.preventDefault(); this.lastScreen(); }
      },

      /* 支持 http://ip:8000/?token=xxx 直接带登录态打开（一体机/开机自启用） */
      async applyTokenFromUrl() {
        const q = new URLSearchParams(location.search);
        const t = q.get('token');
        if (t) {
          localStorage.setItem('ne_screen_token', t);
          this.authToken = t;
          /* 只摘掉 token，保留 screen 与 p.* 业务参数 */
          const u = new URL(location.href);
          u.searchParams.delete('token');
          const qs = u.searchParams.toString();
          history.replaceState(null, '', u.pathname + (qs ? '?' + qs : ''));
        }
        if (!this.authToken) return;
        try {
          const r = await fetch('/api/me', { headers: { Authorization: 'Bearer ' + this.authToken } });
          if (!r.ok) throw new Error('expired');
          const me = await r.json();
          this.authUser = me.username;
          this.authRole = me.role || '';
          localStorage.setItem('ne_screen_user', me.username);
          localStorage.setItem('ne_screen_role', this.authRole);
        } catch (e) {
          this.authToken = '';
          this.authUser = '';
          this.authRole = '';
          localStorage.removeItem('ne_screen_token');
          localStorage.removeItem('ne_screen_user');
          localStorage.removeItem('ne_screen_role');
        }
      },

      async prefill() {
        const ids = new Set();
        this.widgets.filter((w) => w.type === 'line').forEach((w) => (w.tags || []).forEach((id) => ids.add(id)));
        await Promise.all([...ids].map(async (id) => {
          try {
            const r = await fetch(`/api/history?tag_id=${id}&hours=0.1&points=320`);
            const h = await r.json();
            if (h.points && h.points.length) this.buf[String(id)] = h.points;
          } catch (e) { /* 忽略单点失败 */ }
        }));
      },

      deviceStateApply(snap) {
        const next = {};
        Object.entries(snap.devices || {}).forEach(([id, d]) => {
          const stats = (snap.stats || {})[id] || {};
          next[id] = { ...d, latency: stats.latency ?? d.latency ?? null };
        });
        this.devState = next;
      },

      applySnapshot(snap) {
        const layoutVersion = Number(snap.layout_version || 0);
        if (this.layoutVersion !== null && layoutVersion !== this.layoutVersion) {
          this.reloadLayout(layoutVersion);
        }
        (snap.values || {}) && Object.entries(snap.values).forEach(([id, v]) => {
          this.values[id] = v;
          const arr = this.buf[id] || (this.buf[id] = []);
          const last = arr[arr.length - 1];
          if (!last || last[0] !== v.t) {
            arr.push([v.t, typeof v.v === 'boolean' ? (v.v ? 1 : 0) : Number(v.v)]);
            if (arr.length > 360) arr.splice(0, arr.length - 360);
          }
        });
        this.deviceStateApply(snap);
        this.alarms = {};
        Object.values(snap.alarms || {}).forEach((a) => { this.alarms[a.tag_id] = a; });
        this.checkAlarms(this.alarmList);
        this.connected = true;
      },

      connectWS() {
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const ws = new WebSocket(`${proto}://${location.host}/ws`);
        this.ws = ws;
        ws.onmessage = (ev) => {
          try { this.applySnapshot(JSON.parse(ev.data)); } catch (e) { /* ignore */ }
        };
        ws.onclose = () => {
          this.connected = false;
          setTimeout(() => this.connectWS(), 2000);
        };
        ws.onerror = () => ws.close();
      },

      tick() {
        const d = new Date();
        this.clock = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
        const week = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'][d.getDay()];
        this.dateText = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${week}`;
      },

      resize() {
        this.scale = Math.min(window.innerWidth / DESIGN_W, window.innerHeight / DESIGN_H);
        const forced = new URLSearchParams(location.search).get('mobile');
        this.isMobile = forced === '1' ? true
          : forced === '0' ? false
          : window.matchMedia('(max-width: 860px)').matches;
      }
    },
    mounted() {
      this.tick();
      this.timer = setInterval(this.tick, 1000);
      window.addEventListener('resize', this.resize);
      /* 浏览器要求先有一次用户操作才允许出声，这里挂一次性监听解锁音频 */
      this._unlock = () => { this.armAudio(); window.removeEventListener('pointerdown', this._unlock); };
      window.addEventListener('pointerdown', this._unlock);
      this._mm = (e) => {
        if (this.screens.length > 1 && e.clientY > window.innerHeight - 140) this.revealPager();
      };
      window.addEventListener('mousemove', this._mm);
      this._kd = (e) => this.onKey(e);
      window.addEventListener('keydown', this._kd);
      /* 按住（jog）五路兜底：手指滑出组件、来电切后台、系统弹窗都会走到这里 */
      this._pu = () => { this.pressedWidget = null; this.releaseAllHolds(); };
      window.addEventListener('pointerup', this._pu);
      window.addEventListener('pointercancel', this._pu);
      this._vis = () => { if (document.hidden) this.releaseAllHolds(); };
      document.addEventListener('visibilitychange', this._vis);
      this.resize();
      this.boot().catch((e) => console.error(e));
    },
    beforeUnmount() {
      clearInterval(this.timer);
      clearInterval(this.rotateTimer);
      window.removeEventListener('resize', this.resize);
      window.removeEventListener('mousemove', this._mm);
      this._kd && window.removeEventListener('keydown', this._kd);
      this._pu && window.removeEventListener('pointerup', this._pu);
      this._pu && window.removeEventListener('pointercancel', this._pu);
      this._vis && document.removeEventListener('visibilitychange', this._vis);
      this.releaseAllHolds();
      this.ws && this.ws.close();
    }
  }).mount('#app');
})();