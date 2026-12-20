/* NE 表达式：只做安全求值，不用 eval / new Function。
   支持：数字/字符串/true/false、tag("点位")、online("设备")、param("名称", 默认值)、
         + - * / %、比较、&& || !、三元 ?:、abs/min/max/round/int/float/len。
   例：tag("水箱.液位") < 20 ? "#f43f5e" : "#22d3ee"
   例：param("line", "1#") + "线 · 实时看板"
*/
(function (global) {
  const FUNCS = ['tag', 'read', 'online', 'param', 'now', 'timestamp', 'abs', 'min', 'max', 'round', 'int', 'float', 'len'];
  const KEYWORDS = { true: true, false: false, null: null };

  function tokenize(src) {
    const out = [];
    let i = 0;
    const n = src.length;
    while (i < n) {
      const ch = src[i];
      if (/\s/.test(ch)) { i++; continue; }
      if (/[0-9]/.test(ch) || (ch === '.' && /[0-9]/.test(src[i + 1] || ''))) {
        let j = i;
        while (j < n && /[0-9.]/.test(src[j])) j++;
        const raw = src.slice(i, j);
        const num = Number(raw);
        if (Number.isNaN(num)) throw err('数字写错了：' + raw, i);
        out.push({ k: 'num', v: num, p: i });
        i = j;
        continue;
      }
      if (ch === '"' || ch === "'") {
        let j = i + 1, buf = '';
        while (j < n && src[j] !== ch) {
          if (src[j] === '\\' && j + 1 < n) { buf += src[j + 1]; j += 2; continue; }
          buf += src[j]; j++;
        }
        if (j >= n) throw err('字符串少了收尾引号', i);
        out.push({ k: 'str', v: buf, p: i });
        i = j + 1;
        continue;
      }
      if (/[A-Za-z_\u4e00-\u9fa5]/.test(ch)) {
        let j = i;
        while (j < n && /[A-Za-z0-9_\u4e00-\u9fa5]/.test(src[j])) j++;
        const name = src.slice(i, j);
        out.push({ k: 'id', v: name, p: i });
        i = j;
        continue;
      }
      const two = src.slice(i, i + 2);
      if (['==', '!=', '>=', '<=', '&&', '||'].includes(two)) {
        out.push({ k: 'op', v: two, p: i });
        i += 2;
        continue;
      }
      if ('+-*/%<>!?:(),'.includes(ch)) {
        out.push({ k: 'op', v: ch, p: i });
        i++;
        continue;
      }
      throw err('不认识的字符：' + ch, i);
    }
    out.push({ k: 'end', v: '', p: n });
    return out;
  }

  function err(msg, pos) {
    const e = new Error((pos != null ? '第 ' + (pos + 1) + ' 个字符：' : '') + msg);
    e.pos = pos;
    return e;
  }

  function parse(src) {
    if (!src || !String(src).trim()) throw err('表达式为空', 0);
    if (String(src).length > 500) throw err('表达式太长（上限 500 字符）', 0);
    const ts = tokenize(String(src));
    let p = 0;
    const peek = () => ts[p];
    const eat = (v) => {
      const t = ts[p];
      if (t.k !== 'op' || t.v !== v) throw err('这里应该是 ' + v, t.p);
      p++;
      return t;
    };
    const isOp = (v) => ts[p].k === 'op' && ts[p].v === v;

    function primary() {
      const t = peek();
      if (t.k === 'num') { p++; return { t: 'num', v: t.v }; }
      if (t.k === 'str') { p++; return { t: 'str', v: t.v }; }
      if (t.k === 'id') {
        const name = t.v;
        p++;
        if (isOp('(')) {
          p++;
          const args = [];
          if (!isOp(')')) {
            args.push(expr());
            while (isOp(',')) { p++; args.push(expr()); }
          }
          eat(')');
          if (!FUNCS.includes(name)) throw err('不支持的函数 ' + name + '()，可用：' + FUNCS.join(' / '), t.p);
          return { t: 'call', name, args };
        }
        if (Object.prototype.hasOwnProperty.call(KEYWORDS, name)) return { t: 'lit', v: KEYWORDS[name] };
        if (name === 'now') return { t: 'call', name: 'now', args: [] };
        throw err('未知标识符 ' + name + '，点位请写成 tag("点位名")', t.p);
      }
      if (t.k === 'op' && t.v === '(') {
        p++;
        const node = expr();
        eat(')');
        return node;
      }
      throw err('这里缺少数字、字符串或 tag(...)', t.p);
    }

    function unary() {
      const t = peek();
      if (t.k === 'op' && (t.v === '!' || t.v === '-' || t.v === '+')) {
        p++;
        return { t: 'un', op: t.v, a: unary() };
      }
      return primary();
    }

    function mul() {
      let node = unary();
      while (isOp('*') || isOp('/') || isOp('%')) {
        const op = peek().v; p++;
        node = { t: 'bin', op, a: node, b: unary() };
      }
      return node;
    }

    function add() {
      let node = mul();
      while (isOp('+') || isOp('-')) {
        const op = peek().v; p++;
        node = { t: 'bin', op, a: node, b: mul() };
      }
      return node;
    }

    function cmp() {
      let node = add();
      while (['<', '<=', '>', '>=', '==', '!='].some(isOp)) {
        const op = peek().v; p++;
        node = { t: 'bin', op, a: node, b: add() };
      }
      return node;
    }

    function and() {
      let node = cmp();
      while (isOp('&&')) { p++; node = { t: 'bin', op: '&&', a: node, b: cmp() }; }
      return node;
    }

    function or() {
      let node = and();
      while (isOp('||')) { p++; node = { t: 'bin', op: '||', a: node, b: and() }; }
      return node;
    }

    function expr() {
      const cond = or();
      if (isOp('?')) {
        p++;
        const a = expr();
        eat(':');
        const b = expr();
        return { t: 'cond', c: cond, a, b };
      }
      return cond;
    }

    const node = expr();
    if (peek().k !== 'end') throw err('有多余的内容', peek().p);
    return node;
  }

  function evalNode(node, env) {
    switch (node.t) {
      case 'num': case 'str': case 'lit': return node.v;
      case 'call': {
        const args = node.args.map((a) => evalNode(a, env));
        switch (node.name) {
          case 'tag': case 'read': return env.tag ? env.tag(args[0]) : undefined;
          case 'online': return env.online ? env.online(args[0]) : false;
          case 'param': {
            const key = args[0] == null ? '' : String(args[0]);
            const dft = args.length > 1 ? args[1] : '';
            if (env.param) {
              const v = env.param(key);
              return v === undefined || v === null || v === '' ? dft : v;
            }
            return dft;
          }
          case 'now': {
            // 与后端脚本一致：now() 返回 "YYYY-MM-DD HH:MM:SS"，要毫秒时间戳用 timestamp()
            const d = new Date();
            const p2 = (n) => String(n).padStart(2, '0');
            return d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate()) +
              ' ' + p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
          }
          case 'timestamp': return Date.now();
          case 'abs': return Math.abs(Number(args[0]));
          case 'min': return Math.min.apply(null, args.map(Number));
          case 'max': return Math.max.apply(null, args.map(Number));
          case 'round': {
            const digits = args.length > 1 ? Math.max(0, Math.min(4, Number(args[1]) || 0)) : 0;
            const factor = Math.pow(10, digits);
            return Math.round((Number(args[0]) || 0) * factor) / factor;
          }
          case 'int': return Math.trunc(Number(args[0])) || 0;
          case 'float': return Number(args[0]);
          case 'len': return String(args[0] == null ? '' : args[0]).length;
          default: throw new Error('不支持的函数 ' + node.name);
        }
      }
      case 'un': {
        const v = evalNode(node.a, env);
        if (node.op === '!') return !v;
        if (node.op === '-') return -Number(v);
        return Number(v);
      }
      case 'cond': return evalNode(node.c, env) ? evalNode(node.a, env) : evalNode(node.b, env);
      case 'bin': {
        const a = evalNode(node.a, env);
        if (node.op === '&&') return a ? evalNode(node.b, env) : a;
        if (node.op === '||') return a || evalNode(node.b, env);
        const b = evalNode(node.b, env);
        switch (node.op) {
          case '+':
            if (typeof a === 'string' || typeof b === 'string') return String(a == null ? '' : a) + String(b == null ? '' : b);
            return Number(a) + Number(b);
          case '-': return Number(a) - Number(b);
          case '*': return Number(a) * Number(b);
          case '/':
            if (Number(b) === 0) throw new Error('除数为 0');
            return Number(a) / Number(b);
          case '%':
            if (Number(b) === 0) throw new Error('除数为 0');
            return Number(a) % Number(b);
          case '<': return a < b;
          case '<=': return a <= b;
          case '>': return a > b;
          case '>=': return a >= b;
          case '==': return a == b; // eslint-disable-line eqeqeq
          case '!=': return a != b; // eslint-disable-line eqeqeq
          default: throw new Error('未知运算符 ' + node.op);
        }
      }
      default: throw new Error('表达式节点不支持');
    }
  }

  const cache = new Map();

  function compile(src) {
    const key = String(src || '');
    if (cache.has(key)) return cache.get(key);
    const ast = parse(key);
    if (cache.size > 200) cache.clear();
    cache.set(key, ast);
    return ast;
  }

  function collectRefs(node, out) {
    if (!node || typeof node !== 'object') return;
    if (node.t === 'call' && (node.name === 'tag' || node.name === 'read' || node.name === 'online')) {
      const a = node.args && node.args[0];
      if (a && (a.t === 'str' || a.t === 'num')) out.push(a.v);
    }
    ['a', 'b', 'c'].forEach((k) => node[k] && collectRefs(node[k], out));
    (node.args || []).forEach((x) => collectRefs(x, out));
  }

  function check(src) {
    try {
      const ast = compile(src);
      const refs = [];
      collectRefs(ast, refs);
      return { ok: true, error: '', refs };
    } catch (e) {
      return { ok: false, error: e.message || String(e), refs: [] };
    }
  }

  function run(src, env) {
    const ast = compile(src);
    return evalNode(ast, env || {});
  }

  global.NEExpr = { compile, check, run };
})(window);