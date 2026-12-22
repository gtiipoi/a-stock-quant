# -*- coding: utf-8 -*-
"""
生成「纪律与学习」单文件 HTML
================================================================
纯静态、无后端、可直接部署到 GitHub Pages / 任何静态托管
设计：顶部标签 + 卡片流，深色 + 暖金
"""
import json
import os

# ══════════ 读取数据 ══════════
DATA = json.load(open("_export.json", encoding="utf-8"))

HTML = '''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=5">
<title>纪律与学习</title>
<style>
:root{
  --bg:#0f1520; --card:#161d2b; --card2:#1b2334; --border:#232d3f;
  --text:#d7dee8; --muted:#8b98ac; --dim:#6b7688;
  --gold:#d4a24c; --gold-dim:rgba(212,162,76,.12); --gold-border:rgba(212,162,76,.35);
  --red:#f87171; --green:#4ade80; --amber:#fbbf24;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{
  background:var(--bg);color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;
  font-size:14px;line-height:1.7;
  padding-bottom:60px;
}

/* ── 顶部 ── */
header{
  position:sticky;top:0;z-index:100;
  background:rgba(15,21,32,.96);backdrop-filter:blur(12px);
  border-bottom:1px solid var(--border);
  padding:14px 20px 0;
}
.hd-top{display:flex;align-items:center;gap:12px;margin-bottom:12px}
.hd-title{font-size:17px;font-weight:700;color:#fff;letter-spacing:.5px}
.hd-sub{font-size:11px;color:var(--dim);margin-left:auto}

.tabs{display:flex;gap:4px}
.tab{
  padding:10px 22px;font-size:14px;font-weight:500;cursor:pointer;
  color:var(--muted);border-bottom:2px solid transparent;
  transition:all .18s;user-select:none;
}
.tab:hover{color:var(--text)}
.tab.on{color:var(--gold);border-bottom-color:var(--gold)}

/* ── 内容区 ── */
main{max-width:1200px;margin:0 auto;padding:18px 20px}
.page{display:none}
.page.on{display:block;animation:fade .25s ease}
@keyframes fade{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}

/* ── 卡片 ── */
.card{
  background:var(--card);border:1px solid var(--border);
  border-radius:12px;padding:18px 20px;margin-bottom:14px;
}
.card-title{
  font-size:14px;font-weight:600;color:var(--gold);
  margin-bottom:14px;display:flex;align-items:center;gap:8px;
}
.card-title .count{
  font-size:11px;color:var(--dim);font-weight:400;margin-left:auto;
}
.card-title .ico{font-size:15px}

/* ── 网格 ── */
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}
.grid3{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}

/* ── 纪律分（大环） ── */
.score-box{
  display:flex;align-items:center;gap:28px;flex-wrap:wrap;
  padding:8px 0;
}
.ring{position:relative;width:130px;height:130px;flex-shrink:0}
.ring svg{transform:rotate(-90deg)}
.ring-bg{fill:none;stroke:#232d3f;stroke-width:9}
.ring-fg{fill:none;stroke:var(--gold);stroke-width:9;stroke-linecap:round;
  transition:stroke-dashoffset .8s cubic-bezier(.4,0,.2,1)}
.ring-txt{
  position:absolute;inset:0;display:flex;flex-direction:column;
  align-items:center;justify-content:center;
}
.ring-num{font-size:34px;font-weight:800;color:var(--gold);line-height:1}
.ring-lbl{font-size:11px;color:var(--dim);margin-top:2px}
.score-info{flex:1;min-width:200px}
.score-grade{font-size:26px;font-weight:800;margin-bottom:6px}
.score-desc{font-size:12.5px;color:var(--muted);line-height:1.8;margin-bottom:12px}
.score-bar{
  height:6px;background:#232d3f;border-radius:3px;overflow:hidden;margin:10px 0 6px;
}
.score-bar-fill{height:100%;background:var(--gold);border-radius:3px;
  transition:width .8s cubic-bezier(.4,0,.2,1)}
.score-meta{display:flex;justify-content:space-between;font-size:11px;color:var(--dim)}

/* ── 铁律列表 ── */
.rule{
  display:flex;gap:12px;padding:11px 0;border-bottom:1px solid #1d2636;
  align-items:flex-start;cursor:pointer;transition:opacity .2s;
}
.rule:last-child{border-bottom:none}
.rule:hover{opacity:.85}
.rule-box{
  width:19px;height:19px;flex-shrink:0;margin-top:2px;border-radius:5px;
  border:1.5px solid #2f3d52;display:flex;align-items:center;justify-content:center;
  font-size:12px;color:transparent;transition:all .18s;
}
.rule.ok .rule-box{
  background:var(--gold);border-color:var(--gold);color:#0f1520;font-weight:800;
}
.rule-body{flex:1;min-width:0}
.rule-name{font-size:13px;color:var(--text);margin-bottom:2px}
.rule.ok .rule-name{color:var(--muted)}
.rule-desc{font-size:11.5px;color:var(--dim);line-height:1.7}
.rule-tag{
  font-size:10px;padding:1px 7px;border-radius:4px;margin-left:6px;
  background:#232d3f;color:var(--dim);font-weight:400;
}

/* ── 原文（章节） ── */
.chapter{border-bottom:1px solid #1d2636}
.chapter:last-child{border-bottom:none}
.chapter-hd{
  padding:13px 0;cursor:pointer;display:flex;align-items:center;gap:10px;
  font-size:13px;font-weight:600;color:var(--text);user-select:none;
}
.chapter-hd:hover{color:var(--gold)}
.chapter-n{
  width:24px;height:24px;flex-shrink:0;border-radius:6px;
  background:var(--gold-dim);border:1px solid var(--gold-border);
  display:flex;align-items:center;justify-content:center;
  font-size:11px;color:var(--gold);font-weight:700;
}
.chapter-arrow{margin-left:auto;color:var(--dim);font-size:11px;transition:transform .2s}
.chapter.open .chapter-arrow{transform:rotate(90deg)}
.chapter-body{display:none;padding:0 0 14px 34px}
.chapter.open .chapter-body{display:block}
.clause{
  font-size:12.5px;color:var(--muted);line-height:1.9;
  padding:4px 0 4px 14px;position:relative;
}
.clause::before{
  content:'';position:absolute;left:0;top:13px;
  width:5px;height:5px;border-radius:50%;background:var(--gold-border);
}

/* ── 口诀 ── */
.creed-item{
  font-size:13px;color:var(--text);padding:9px 0;
  border-bottom:1px dashed #1d2636;line-height:1.8;
}
.creed-item:last-child{border-bottom:none}

/* ── 徽章 ── */
.badge{
  display:flex;align-items:center;gap:11px;padding:12px 14px;
  background:var(--card2);border:1px solid var(--border);border-radius:9px;
}
.badge.got{border-color:var(--gold-border);background:var(--gold-dim)}
.badge-ico{font-size:22px;filter:grayscale(1);opacity:.4}
.badge.got .badge-ico{filter:none;opacity:1}
.badge-txt{flex:1;min-width:0}
.badge-name{font-size:12.5px;color:var(--muted);font-weight:500}
.badge.got .badge-name{color:var(--gold)}
.badge-desc{font-size:10.5px;color:var(--dim);margin-top:1px}

/* ── 人生 K 线 ── */
.life-wrap{overflow-x:auto;padding:6px 0}
.life-sum{display:flex;gap:18px;flex-wrap:wrap;font-size:12px;margin-bottom:14px}
.life-sum b{font-size:16px;font-weight:800}

/* ── 每日一句 ── */
.quote-big{
  text-align:center;padding:34px 24px;
  background:linear-gradient(135deg,var(--gold-dim),transparent);
  border:1px solid var(--gold-border);border-radius:14px;margin-bottom:14px;
}
.quote-txt{
  font-size:17px;color:var(--gold);line-height:2;font-weight:500;
  margin-bottom:12px;
}
.quote-who{font-size:12.5px;color:var(--muted)}

/* ── 术语 / 策略 / 名言 列表 ── */
.item{
  padding:12px 0;border-bottom:1px solid #1d2636;
}
.item:last-child{border-bottom:none}
.item-hd{display:flex;align-items:baseline;gap:9px;margin-bottom:4px;flex-wrap:wrap}
.item-name{font-size:13px;color:var(--text);font-weight:600}
.item-tag{
  font-size:10px;padding:1px 7px;border-radius:4px;
  background:var(--gold-dim);color:var(--gold);border:1px solid var(--gold-border);
}
.item-desc{font-size:12px;color:var(--muted);line-height:1.8}

/* ── 网站 / 书籍 ── */
.link-card{
  display:flex;align-items:flex-start;gap:11px;padding:13px 14px;
  background:var(--card2);border:1px solid var(--border);border-radius:9px;
  text-decoration:none;color:inherit;transition:all .18s;
}
.link-card:hover{border-color:var(--gold-border);background:var(--gold-dim)}
.link-ico{font-size:17px;flex-shrink:0;margin-top:1px}
.link-body{flex:1;min-width:0}
.link-name{font-size:12.5px;color:var(--text);font-weight:500;margin-bottom:2px}
.link-desc{font-size:11px;color:var(--dim);line-height:1.6}
.link-arrow{color:var(--dim);font-size:11px;margin-top:2px;flex-shrink:0}

/* ── 筛选按钮 ── */
.chips{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:14px}
.chip{
  padding:5px 13px;font-size:12px;border-radius:16px;cursor:pointer;
  background:var(--card2);border:1px solid var(--border);color:var(--muted);
  transition:all .15s;user-select:none;
}
.chip:hover{border-color:var(--gold-border)}
.chip.on{background:var(--gold-dim);border-color:var(--gold);color:var(--gold)}

/* ── 底部 ── */
footer{
  text-align:center;padding:30px 20px;font-size:11px;color:var(--dim);line-height:2;
}

/* ── 移动端 ── */
@media(max-width:640px){
  header{padding:11px 14px 0}
  main{padding:14px}
  .card{padding:15px 16px;border-radius:10px}
  .tab{padding:9px 15px;font-size:13px}
  .hd-title{font-size:15px}
  .ring{width:105px;height:105px}
  .ring-num{font-size:27px}
  .score-grade{font-size:22px}
  .quote-txt{font-size:15px}
  .grid3{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
}
</style>
</head>
<body>

<header>
  <div class="hd-top">
    <div class="hd-title">⚔️ 纪律与学习</div>
    <div class="hd-sub" id="hdSub"></div>
  </div>
  <div class="tabs">
    <div class="tab on" onclick="switchTab('disc')" id="tabDisc">纪律</div>
    <div class="tab" onclick="switchTab('learn')" id="tabLearn">学习</div>
  </div>
</header>

<main>
  <div class="page on" id="pageDisc"></div>
  <div class="page" id="pageLearn"></div>
</main>

<footer>
  数据存在你自己的浏览器里（换设备不同步）<br>
  本工具仅供学习，不构成投资建议
</footer>

<script>
const DATA = __DATA__;

/* ══════════ 状态 ══════════ */
const KEY = 'disc_learn_v1';
let S = load();

function load(){
  try{
    const s = JSON.parse(localStorage.getItem(KEY) || '{}');
    return { done: s.done || {}, got: s.got || {}, tab: s.tab || 'disc' };
  }catch(e){ return { done:{}, got:{}, tab:'disc' }; }
}
function save(){
  try{ localStorage.setItem(KEY, JSON.stringify(S)); }catch(e){}
}

/* ══════════ 纪律分计算 ══════════ */
function calcScore(){
  const rules = DATA.rules;
  const total = rules.length;
  let ok = 0;
  rules.forEach(function(r, i){
    if (S.done[i]) ok++;
  });
  // 基础分：遵守比例
  const score = total ? Math.round(ok / total * 100) : 0;
  // 等级
  let grade = 'F', color = '#f87171';
  const G = DATA.grades;
  for (let i = 0; i < G.length; i++){
    const g = G[i];
    const min = g.min || g.score || 0;
    if (score >= min){ grade = g.grade || g.name || '?'; color = g.color || '#d4a24c'; break; }
  }
  return { score, ok, total, grade, color };
}

/* ══════════ 渲染：纪律 ══════════ */
function renderDisc(){
  const sc = calcScore();
  const pct = sc.score;
  const C = 2 * Math.PI * 54;
  const dash = C * (1 - pct / 100);

  let h = '';

  /* ① 今日纪律分 */
  h += '<div class="card">';
  h += '<div class="score-box">';
  h += '<div class="ring"><svg width="130" height="130" viewBox="0 0 130 130">' +
       '<circle class="ring-bg" cx="65" cy="65" r="54"></circle>' +
       '<circle class="ring-fg" cx="65" cy="65" r="54" ' +
       'stroke-dasharray="' + C.toFixed(1) + '" stroke-dashoffset="' + dash.toFixed(1) + '" ' +
       'style="stroke:' + sc.color + '"></circle></svg>' +
       '<div class="ring-txt"><div class="ring-num" style="color:' + sc.color + '">' + sc.score +
       '</div><div class="ring-lbl">/100</div></div></div>';

  h += '<div class="score-info">';
  h += '<div class="score-grade" style="color:' + sc.color + '">' + sc.grade + ' 级</div>';
  const left = sc.total - sc.ok;
  h += '<div class="score-desc">' + (left === 0
      ? '全部遵守，继续保持'
      : '还有 <b style="color:' + sc.color + '">' + left + '</b> 条没做到。点下面的铁律打勾，分数会实时算。') + '</div>';
  h += '<div class="score-bar"><div class="score-bar-fill" style="width:' + pct + '%;background:' + sc.color + '"></div></div>';
  h += '<div class="score-meta"><span>已遵守 ' + sc.ok + ' / ' + sc.total + '</span><span>' + pct + '%</span></div>';
  h += '</div></div></div>';

  /* ② 21 条铁律 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">📜</span>21 条铁律' +
       '<span class="count">点一下切换 遵守/未遵守</span></div>';
  const cats = {};
  DATA.rules.forEach(function(r, i){
    const c = r.cat || r.category || '其他';
    cats[c] = cats[c] || [];
    cats[c].push({ r: r, i: i });
  });
  Object.keys(cats).forEach(function(cat){
    h += '<div style="font-size:11.5px;color:var(--dim);margin:12px 0 6px;font-weight:500">' + cat + '</div>';
    cats[cat].forEach(function(x){
      const ok = !!S.done[x.i];
      h += '<div class="rule' + (ok ? ' ok' : '') + '" onclick="toggleRule(' + x.i + ')">' +
           '<div class="rule-box">✓</div>' +
           '<div class="rule-body">' +
           '<div class="rule-name">' + (x.r.name || x.r.title || '') + '</div>' +
           '<div class="rule-desc">' + (x.r.desc || x.r.detail || '') + '</div>' +
           '</div></div>';
    });
  });
  h += '</div>';

  /* ③ 核心口诀 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🎯</span>核心口诀<span class="count">' + DATA.creed.length + ' 句</span></div>';
  DATA.creed.forEach(function(c){
    const txt = typeof c === 'string' ? c : (c.text || c.say || '');
    h += '<div class="creed-item">' + txt + '</div>';
  });
  h += '</div>';

  /* ④ 成就徽章 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🏅</span>成就徽章<span class="count">' + DATA.badges.length + ' 个</span></div>';
  h += '<div class="grid3">';
  DATA.badges.forEach(function(b, i){
    const got = !!S.got[i];
    h += '<div class="badge' + (got ? ' got' : '') + '" onclick="toggleBadge(' + i + ')">' +
         '<div class="badge-ico">' + (b.icon || '🏅') + '</div>' +
         '<div class="badge-txt"><div class="badge-name">' + (b.name || '') + '</div>' +
         '<div class="badge-desc">' + (b.desc || '') + '</div></div></div>';
  });
  h += '</div></div>';

  /* ⑤ 人生 K 线 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🌱</span>我的人生</div>';
  h += '<div class="life-sum">' +
       '<span style="color:var(--muted)">人生指数 <b style="color:var(--gold)">' +
       (DATA.life[DATA.life.length-1].close || 0).toFixed(1) + '</b></span>' +
       '<span style="color:var(--muted)">最大回撤 <b style="color:var(--red)">' +
       Math.min.apply(null, DATA.life.map(function(x){return x.change || 0;})).toFixed(0) + '%</b></span>' +
       '<span style="color:var(--muted)">' + DATA.life.length + ' 个事件</span></div>';
  h += '<div class="life-wrap">' + lifeSvg() + '</div>';
  h += '</div>';

  /* ⑥ 原文 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">📖</span>完整原文<span class="count">' +
       DATA.chapters.length + ' 章</span></div>';
  DATA.chapters.forEach(function(ch, i){
    const items = ch.items || ch.clauses || [];
    h += '<div class="chapter" id="ch' + i + '">' +
         '<div class="chapter-hd" onclick="toggleChapter(' + i + ')">' +
         '<span class="chapter-n">' + (i + 1) + '</span>' +
         '<span>' + (ch.title || ch.name || '') + '</span>' +
         '<span class="chapter-arrow">▶</span></div>' +
         '<div class="chapter-body">';
    items.forEach(function(it){
      h += '<div class="clause">' + (typeof it === 'string' ? it : (it.text || '')) + '</div>';
    });
    h += '</div></div>';
  });
  h += '</div>';

  document.getElementById('pageDisc').innerHTML = h;
}

/* ══════════ 人生 K 线（SVG）══════════ */
function lifeSvg(){
  const bars = DATA.life;
  const W = Math.max(760, bars.length * 68);
  const H = 260;
  const padL = 44, padR = 20, padT = 20, padB = 54;
  const iw = W - padL - padR, ih = H - padT - padB;

  let max = 0, min = 0;
  bars.forEach(function(b){
    max = Math.max(max, b.high || b.close || 0);
    min = Math.min(min, b.low || b.close || 0);
  });
  const range = max - min || 1;

  function y(v){ return padT + ih - (v - min) / range * ih; }

  let s = '<svg width="' + W + '" height="' + H + '" style="display:block">';

  /* 网格 */
  for (let i = 0; i <= 4; i++){
    const v = min + range * i / 4;
    const yy = y(v);
    s += '<line x1="' + padL + '" y1="' + yy + '" x2="' + (W - padR) + '" y2="' + yy +
         '" stroke="#1d2636" stroke-width="1"/>';
    s += '<text x="' + (padL - 6) + '" y="' + (yy + 3) + '" fill="#6b7688" font-size="9" ' +
         'text-anchor="end">' + Math.round(v) + '</text>';
  }

  const bw = 22;
  bars.forEach(function(b, i){
    const cx = padL + iw * (i + 0.5) / bars.length;
    const o = b.open != null ? b.open : (b.close || 0);
    const c = b.close != null ? b.close : 0;
    const hi = b.high != null ? b.high : Math.max(o, c);
    const lo = b.low != null ? b.low : Math.min(o, c);
    const up = c >= o;
    const col = up ? '#f87171' : '#4ade80';

    /* 影线 */
    s += '<line x1="' + cx + '" y1="' + y(hi) + '" x2="' + cx + '" y2="' + y(lo) +
         '" stroke="' + col + '" stroke-width="1.5"/>';
    /* 实体 */
    const top = y(Math.max(o, c));
    const bot = y(Math.min(o, c));
    const hh = Math.max(2, bot - top);
    s += '<rect x="' + (cx - bw / 2) + '" y="' + top + '" width="' + bw + '" height="' + hh +
         '" fill="' + col + '" rx="1.5"/>';

    /* 标签 */
    const chg = b.change || 0;
    s += '<text x="' + cx + '" y="' + (H - padB + 14) + '" fill="#8b98ac" font-size="9" ' +
         'text-anchor="middle">' + (b.icon || '') + '</text>';
    s += '<text x="' + cx + '" y="' + (H - padB + 25) + '" fill="#6b7688" font-size="8.5" ' +
         'text-anchor="middle">' + (b.title || '').slice(0, 4) + '</text>';
    s += '<text x="' + cx + '" y="' + (H - padB + 36) + '" fill="' + col + '" font-size="8.5" ' +
         'text-anchor="middle">' + (chg >= 0 ? '+' : '') + chg.toFixed(0) + '%</text>';
  });

  s += '</svg>';
  return s;
}

/* ══════════ 渲染：学习 ══════════ */
function renderLearn(){
  let h = '';

  /* ① 每日一句 */
  const d = new Date();
  const qi = (d.getFullYear() * 400 + d.getMonth() * 31 + d.getDate()) % DATA.quotes.length;
  const q = DATA.quotes[qi];
  h += '<div class="quote-big">';
  h += '<div class="quote-txt">「' + (q.text || q.quote || '') + '」</div>';
  h += '<div class="quote-who">—— ' + (q.who || q.author || '') + '</div>';
  h += '</div>';

  /* ② 交易策略 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">📊</span>交易策略<span class="count">' +
       DATA.strategies.length + ' 条</span></div>';
  DATA.strategies.forEach(function(s){
    h += '<div class="item"><div class="item-hd">' +
         '<span class="item-name">' + (s.name || s.title || '') + '</span>' +
         (s.tag ? '<span class="item-tag">' + s.tag + '</span>' : '') +
         '</div><div class="item-desc">' + (s.desc || s.detail || '') + '</div></div>';
  });
  h += '</div>';

  /* ③ 金融术语 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">📚</span>金融术语<span class="count">' +
       DATA.terms.length + ' 条</span></div>';
  DATA.terms.forEach(function(t){
    h += '<div class="item"><div class="item-hd">' +
         '<span class="item-name">' + (t.name || t.term || '') + '</span>' +
         (t.cat ? '<span class="item-tag">' + t.cat + '</span>' : '') +
         '</div><div class="item-desc">' + (t.desc || t.meaning || '') + '</div></div>';
  });
  h += '</div>';

  /* ④ 名人名言 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">💬</span>名人名言<span class="count">' +
       DATA.quotes.length + ' 条</span></div>';
  DATA.quotes.forEach(function(q){
    h += '<div class="item"><div class="item-desc" style="color:var(--text)">「' +
         (q.text || q.quote || '') + '」</div>' +
         '<div class="item-desc" style="color:var(--dim);margin-top:3px">—— ' +
         (q.who || q.author || '') + '</div></div>';
  });
  h += '</div>';

  /* ⑤ 网站 + 书籍 */
  const cats = {};
  DATA.sites.forEach(function(s){
    const c = s.cat || '其他';
    cats[c] = cats[c] || [];
    cats[c].push(s);
  });
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🔗</span>网站导航与书单<span class="count">' +
       DATA.sites.length + ' 个</span></div>';
  Object.keys(cats).forEach(function(cat){
    h += '<div style="font-size:11.5px;color:var(--gold);margin:14px 0 8px;font-weight:600">' +
         cat + ' <span style="color:var(--dim);font-weight:400">' + cats[cat].length + '</span></div>';
    h += '<div class="grid2">';
    cats[cat].forEach(function(s){
      const url = s.url || '#';
      const ico = cat === '书籍' ? '📕' : cat === '行情' ? '📈' : cat === '数据' ? '📊' :
                  cat === '社区' ? '💬' : cat === '工具' ? '🔧' : '🌐';
      h += '<a class="link-card" href="' + url + '" target="_blank" rel="noopener noreferrer">' +
           '<div class="link-ico">' + ico + '</div>' +
           '<div class="link-body"><div class="link-name">' + (s.name || '') + '</div>' +
           '<div class="link-desc">' + (s.desc || '') + '</div></div>' +
           '<div class="link-arrow">↗</div></a>';
    });
    h += '</div>';
  });
  h += '</div>';

  /* ⑥ 新手必读 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🌱</span>新手必读<span class="count">' +
       DATA.beginner.length + ' 条</span></div>';
  DATA.beginner.forEach(function(b, i){
    h += '<div class="item"><div class="item-hd">' +
         '<span class="item-tag">' + (i + 1) + '</span>' +
         '<span class="item-name">' + (b.title || b.name || '') + '</span></div>' +
         '<div class="item-desc">' + (b.desc || b.text || '') + '</div></div>';
  });
  h += '</div>';

  /* ⑦ 工具定位 */
  h += '<div class="card">';
  h += '<div class="card-title"><span class="ico">🧭</span>工具定位</div>';
  DATA.about.forEach(function(a){
    h += '<div class="item">' +
         (a.title ? '<div class="item-hd"><span class="item-name">' + a.title + '</span></div>' : '') +
         '<div class="item-desc">' + (a.desc || a.text || a.content || '') + '</div></div>';
  });
  h += '</div>';

  document.getElementById('pageLearn').innerHTML = h;
}

/* ══════════ 交互 ══════════ */
function switchTab(t){
  S.tab = t; save();
  document.getElementById('pageDisc').classList.toggle('on', t === 'disc');
  document.getElementById('pageLearn').classList.toggle('on', t === 'learn');
  document.getElementById('tabDisc').classList.toggle('on', t === 'disc');
  document.getElementById('tabLearn').classList.toggle('on', t === 'learn');
  document.getElementById('hdSub').textContent = t === 'disc'
    ? '21 条铁律 · 10 章原文 · 人生K线'
    : '策略 · 术语 · 名言 · 书单';
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function toggleRule(i){
  S.done[i] = !S.done[i];
  save();
  renderDisc();
}

function toggleBadge(i){
  S.got[i] = !S.got[i];
  save();
  renderDisc();
}

function toggleChapter(i){
  document.getElementById('ch' + i).classList.toggle('open');
}

function toggleQuoteCat(){}

/* ══════════ 启动 ══════════ */
renderDisc();
renderLearn();
switchTab(S.tab || 'disc');
</script>
</body>
</html>
'''

# ══════════ 注入数据 ══════════
data_json = json.dumps(DATA, ensure_ascii=False)
html = HTML.replace("__DATA__", data_json)

out_dir = "D:/dsh/discipline"
os.makedirs(out_dir, exist_ok=True)
out_file = os.path.join(out_dir, "index.html")
open(out_file, "w", encoding="utf-8").write(html)

print(f"✅ 生成: {out_file}")
print(f"   大小: {len(html)//1024} KB")
print(f"   数据: {len(data_json)//1024} KB 内嵌")
