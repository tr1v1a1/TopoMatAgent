'use strict';
const { rows, ledger, dataset, physics } = window.STAGE;
const $ = id => document.getElementById(id);

const names = {
    overview: '结果',
    method: '搜索方法',
    physics: '理化信息特征',
    experiments: '实验展示',
    nextstage: '局限与展望'
};
const NB = '\u00a0';           // 数字与单位之间不断行
// 配色：终版用陶土橙突出，基线用近黑，其余实验组用蓝/深灰并配不同线型（保证白底对比度 >= 4.5:1）
const INK = '#3d3d3a';        // 图中文字
const MUTED = '#5e5d59';      // 次要文字
const GRID = '#e8e6dc';       // 网格线
const ACCENT = '#d97757';     // 正文重点
const NEUTRAL = '#b9b5aa';    // 柱图默认色
const physicalLabels = {
    joint: '联合凸包非磁',
    pressure: '能量上移后稳定',
    pairs: '排除稀疏及同族共存',
    pairsShort: '去稀疏及同族'
};
const classNames = {
    trivial: '平庸',
    TSM: '拓扑半金属（TSM）',
    TI_or_TCI: '拓扑绝缘体类（TI/TCI）'
};
// 实验组在图表中显示的名称；底层数据原名保持不变
const armLabels = {
    '单点替位基线': '基线：单点替换',
    '58元素配方排重': '58 元素 + 配方查重',
    '四重物理筛选': '加入四项物理检查',
    '并发物理筛选': '物理检查 + 并发',
    '995晶对照': '995 结构对照',
    '千晶终版': '最终方案'
};
const armName = arm => armLabels[arm] || arm.replace('母根', '种子');
const coreArms = new Set([
    '单点替位基线', '联合分配一组', '联合分配二组', '外部材料库盲测',
    '分折验证一组', '分折验证二组', '并发搜索', '独立母根四组', '独立母根五组', '58元素配方排重', '四重物理筛选', '并发物理筛选', '995晶对照', '千晶终版'
]);
// 每个实验组固定颜色与线型，首页与实验页保持一致；灰线加深至 #76736a 以确保白底可读性
const armStyle = {
    '单点替位基线': ['#30302e', '7 3'],
    '并发搜索': ['#6a9bcc', '2 3'],
    '58元素配方排重': ['#2f5f8f', '8 3 2 3'],
    '并发物理筛选': ['#76736a', '10 4'],
    '千晶终版': ['#c96442', '']
};
function armBarColor(arm) {
    if (arm === '千晶终版' || arm === '单点替位基线') return armStyle[arm][0];
    return NEUTRAL;
}

const display = v => (
    v === null || v === undefined ? '未提供'
        : typeof v === 'boolean' ? (v ? '是' : '否')
            : typeof v === 'number' ? Number(v.toFixed(3)).toLocaleString('zh-CN')
                : v
);
// 能量近零值用科学记数法，避免 1.26e-5 显示成 0.0000 或 -7.99e-6 显示成 -0.0000
function formatEnergy(v) {
    if (v === null || v === undefined) return '未提供';
    if (v === 0) return '0';
    if (Math.abs(v) < 1e-4) return v.toExponential(2);
    return v.toFixed(4);
}
const displayClass = v => classNames[v] || display(v);
// 化学式中的计量数写成下标，如 Zr2CuBiSb2 → Zr₂CuBiSb₂
const formulaHTML = f => String(f).replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'})[c])
    .replace(/([A-Za-z)\]])(\d+(?:\.\d+)?)/g, '$1<sub>$2</sub>');
const byArm = arm => ledger.find(r => r.arm === arm);

function el(tag, text, parent) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (parent) parent.append(node);
    return node;
}

//============================================================
//                       视图切换与页内锚点路由
//============================================================
function openView(targetId) {
    const raw = targetId || 'overview';
    let sectionId = names[raw] ? raw : 'overview';
    let anchor = null;
    if (!names[raw]) {
        const node = $(raw);
        const owner = node && node.closest('main > section');
        if (owner && names[owner.id]) {
            sectionId = owner.id;
            anchor = node;
        }
    }
    for (const k of Object.keys(names)) {
        $(k).hidden = k !== sectionId;
        const tab = document.querySelector('[data-view="' + k + '"]');
        tab.classList.toggle('active', k === sectionId);
        tab.setAttribute('aria-current', k === sectionId ? 'page' : 'false');
    }
    $('toggle').setAttribute('aria-expanded', 'false');
    document.body.classList.remove('open');
    if (anchor) {
        anchor.scrollIntoView({behavior: 'auto', block: 'start'});
    } else {
        window.scrollTo(0, 0);
    }
}

for (const [id, name] of Object.entries(names)) {
    const b = el('button', name, document.querySelector('nav'));
    b.dataset.view = id;
    b.onclick = () => { location.hash = id; openView(id); };
}
onhashchange = () => openView(location.hash.slice(1));
$('toggle').onclick = () => {
    $('toggle').setAttribute('aria-expanded', String(document.body.classList.toggle('open')));
};
openView(location.hash.slice(1));

//============================================================
//                       SVG 绘图工具
//============================================================
function svgNode(tag, attrs, parent, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    parent.append(node);
    return node;
}

const chartLayouts = new WeakMap();
const activeLayouts = new Map();
const chartObserver = new ResizeObserver(entries => {
    for (const {target, contentRect} of entries) {
        if (contentRect.width > 0 && chartLayouts.has(target)) {
            chartLayouts.get(target)(contentRect.width);
        }
    }
});

function plot(target, title, draw, ariaSummary) {
    const figure = el('figure', '', $(target));
    figure.className = 'chart';
    el('figcaption', title, figure);
    const svg = svgNode('svg', {role: 'img', 'aria-label': ariaSummary || title}, figure);
    let previousWidth;
    function layout(width) {
        width = Math.round(width);
        if (width === previousWidth) return;
        previousWidth = width;
        svg.replaceChildren();
        if (ariaSummary) svgNode('title', {}, svg, ariaSummary);
        const height = draw(svg, width);
        svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    }
    layout(svg.clientWidth || 610);
    chartLayouts.set(svg, layout);
    activeLayouts.set(svg, () => {
        if (!svg.isConnected) {
            activeLayouts.delete(svg);
            chartObserver.unobserve(svg);
            return;
        }
        previousWidth = undefined;
        layout(svg.clientWidth || 610);
    });
    chartObserver.observe(svg);
    return figure;
}

function line(s, x1, y1, x2, y2, stroke = GRID) {
    return svgNode('line', {x1, y1, x2, y2, stroke}, s);
}

function txt(s, x, y, value, anchor = 'start', size = 16, fill = INK) {
    return svgNode('text', {x, y, 'text-anchor': anchor, 'font-size': size, fill}, s, value);
}

// 计数轴取整：把最大值向上取到 4 等分后仍为“好看”刻度的上限
function niceMax(v, limit) {
    if (limit) return limit;
    if (v <= 0) return 4;
    const rawStep = v / 4;
    const pow = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const norm = rawStep / pow;
    const mult = norm <= 1 ? 1 : norm <= 1.25 ? 1.25 : norm <= 1.5 ? 1.5 : norm <= 2 ? 2
        : norm <= 2.5 ? 2.5 : norm <= 3 ? 3 : norm <= 4 ? 4 : norm <= 5 ? 5 : norm <= 7.5 ? 7.5 : 10;
    let step = mult * pow;
    if (Number.isInteger(v) && v >= 4) step = Math.ceil(step);
    return step * 4;
}

// 横向柱状图（图内文字统一 >= 15px；过长说明改用可换行的 HTML .chart-foot）
function bars(target, title, entries, unit, limit, footNote) {
    const max = niceMax(Math.max(...entries.map(e => e[1]), 1), limit);
    const measure = document.createElement('canvas').getContext('2d');
    const summary = title + '：' + entries.map(([name, value]) => name + ' ' + display(value)).join('，');
    const figure = plot(target, title, (s, width) => {
        const fontSize = 15;
        measure.font = fontSize + 'px ' + getComputedStyle(s).fontFamily;
        const labelWidth = Math.ceil(Math.max(...entries.map(([label]) => measure.measureText(label).width)));
        const compact = width < 420 || labelWidth > width * 0.45;
        const start = compact ? 12 : labelWidth + 14;
        const end = width - 58;
        const step = compact ? 54 : 40;
        const top = 4;
        const axis = top + entries.length * step + 8;
        const position = v => start + (end - start) * v / max;
        for (let i = 0; i <= 4; i++) {
            const x = position(max * i / 4);
            line(s, x, top, x, axis);
            txt(s, x, axis + 21, display(max * i / 4), 'middle', 15, MUTED);
        }
        entries.forEach(([name, value, fill = NEUTRAL], i) => {
            const y = top + i * step + (compact ? 33 : 19);
            const label = txt(s, compact ? 2 : start - 10, compact ? y - 12 : y + 5, name, compact ? 'start' : 'end', fontSize);
            label.classList.add('bar-label');
            const barW = Math.max(0, position(value) - start);
            svgNode('rect', {x: start, y: y - 7, width: barW, height: 14, rx: 4, fill}, s);
            txt(s, start + barW + 8, y + 5, display(value), 'start', 15, INK);
        });
        if (unit) {
            txt(s, (start + end) / 2, axis + 46, unit, 'middle', 15, MUTED);
            return axis + 54;
        }
        return axis + 30;
    }, summary);
    if (footNote) {
        const foot = el('p', footNote, figure);
        foot.className = 'chart-foot';
    }
    return figure;
}

// 累计命中曲线：仅绘真实观测曲线，不混入奖金口径参考线；宽屏在右侧标末值，窄屏由图例承担
function cumulative(target, title, arms, key, ymax) {
    const summary = title + '：' + arms.map(r => {
        const last = r.curve.at(-1);
        return armName(r.arm) + ' ' + last[key] + ' 个（' + (last[key] / last[0] * 100).toFixed(1) + '%）';
    }).join('，');
    const figure = plot(target, title, (s, width) => {
        const wide = width >= 540;
        const left = width < 400 ? 46 : 58;
        const right = wide ? width - 118 : width - 18;
        const top = 32;
        const bottom = top + Math.min(350, Math.max(195, width * .32));
        const x = n => left + n / 1000 * (right - left);
        const y = v => bottom - v / ymax * (bottom - top);
        for (let i = 0; i <= 4; i++) {
            const n = i * 250, v = i * ymax / 4;
            line(s, x(n), top, x(n), bottom);
            line(s, left, y(v), right, y(v));
            txt(s, x(n), bottom + 22, n, 'middle', 15, MUTED);
            txt(s, left - 6, y(v) + 5, v, 'end', 15, MUTED);
        }
        txt(s, left, 18, '累计命中数', 'start', 16, MUTED);
        txt(s, (left + right) / 2, bottom + 50, '生成顺序（第 n 个有效结构）', 'middle', 16, MUTED);
        // 数据点沿用 508 × 212 坐标系，按当前绘图区映射
        const series = svgNode('g', {
            transform: 'translate(' + left + ' ' + bottom + ') scale(' + (right - left) / 508 + ' ' + (bottom - top) / 212 + ') translate(-55 -237)'
        }, s);
        const endLabels = [];
        for (const r of arms) {
            const [stroke, dashes] = armStyle[r.arm];
            svgNode('polyline', {
                points: r.curve.map(p => (55 + p[0] * .508) + ',' + (237 - p[key] * (212 / ymax))).join(' '),
                fill: 'none', stroke, 'stroke-width': r.arm === '千晶终版' ? 3 : 2.2,
                'stroke-dasharray': dashes, 'vector-effect': 'non-scaling-stroke'
            }, series);
            if (wide) {
                const last = r.curve.at(-1);
                endLabels.push({
                    arm: r.arm,
                    y: y(last[key]),
                    stroke,
                    text: last[key] + '（' + (last[key] / last[0] * 100).toFixed(1) + '%）'
                });
            }
        }
        // 宽屏标注末值：仅对间距足够或不重叠的关键曲线标注（避免 776/781 或 647/655 互相压字）
        if (wide) {
            endLabels.sort((a, b) => a.y - b.y);
            const shown = [];
            for (const item of endLabels) {
                if (item.arm === '千晶终版' || item.arm === '单点替位基线' || !shown.some(p => Math.abs(p.y - item.y) < 18)) {
                    // 优先保障终版与基线显示；若已有非重点标签太近则跳过非重点标签
                    if ((item.arm === '千晶终版' || item.arm === '单点替位基线') && shown.length && Math.abs(shown.at(-1).y - item.y) < 18) {
                        shown.pop();
                    }
                    shown.push(item);
                }
            }
            for (const item of shown) {
                txt(s, right + 8, item.y + 5, item.text, 'start', 15, item.arm === '千晶终版' ? '#8a3a1e' : INK);
            }
        }
        return bottom + 60;
    }, summary);
    const legend = el('div', '', figure);
    legend.className = 'legend';
    function legendItem(label, stroke, dashes) {
        const item = el('span', '', legend);
        const sample = svgNode('svg', {viewBox: '0 0 26 12', 'aria-hidden': 'true'}, item);
        const seg = line(sample, 0, 6, 26, 6, stroke);
        seg.setAttribute('stroke-width', 2.5);
        seg.setAttribute('stroke-dasharray', dashes);
        item.append(label);
    }
    for (const r of arms) {
        const last = r.curve.at(-1);
        legendItem(
            armName(r.arm) + ' · ' + last[key] + ' 个（' + (last[key] / last[0] * 100).toFixed(1) + '%）',
            ...armStyle[r.arm]
        );
    }
    return figure;
}

//============================================================
//                       首页：成绩卡片与主曲线
//============================================================
const end = ledger.at(-1);
const baseline = byArm('单点替位基线');

// 右上深色摘要卡直接呈现核心数字 655 / 1,000 及构成
$('breakdownTotal').innerHTML = end.strict + '<span class="total-denom">/ ' + end.exports.toLocaleString('zh-CN') + '</span>';
$('breakdownRate').textContent = '占有效结构的 ' + (end.strict / end.exports * 100).toFixed(1) + '%';
for (const [label, value, color, cls] of [
    ['拓扑半金属', end.TSM, '#d97757', ''],
    ['拓扑绝缘体类', end.TI, '#6a9bcc', ''],
    ['未命中', end.exports - end.strict, '#7a7870', 'comp-miss']
]) {
    const segment = el('span', '', document.querySelector('.composition'));
    segment.style.flexGrow = value;
    const item = el('div', '', $('compositionKey'));
    if (cls) item.className = cls;
    for (const node of [segment, item]) node.style.setProperty('--segment', color);
    el('dt', label, item);
    el('dd', value + ' 个', item);
}

// KPI 小字保持白话一行，具体阈值与公式统一在下方“指标定义”
const kpis = [
    ['公开 V5 普通 S.U.N.', 'ordinary', '', '公开评估程序按单条判定稳定、新颖'],
    ['严格拓扑 S.U.N.', 'strict', '核心指标', '为基线的 ' + (end.strict / baseline.strict).toFixed(2) + ' 倍'],
    ['高置信拓扑', 'invest', '自设', '其中 ' + end.dualTI + ' 个原胞与惯用胞均判为拓扑绝缘体类'],
    [physicalLabels.joint, 'joint', '', physics.academic.strict.self_hull.formulas + NB + '个化学式位于联合凸包，其中 ' + end.joint + NB + '个末态低磁矩，覆盖 ' + end.frameworks + NB + '类骨架'],
    [physicalLabels.pressure, 'press', '', '候选能量统一偏移 +24.5' + NB + 'meV/atom，再与 MP 参考相重算联合凸包'],
    [physicalLabels.pairs, 'pairs', '', '排除参考相稀疏体系后剩 ' + end.dense + ' 个化学式，再排除指定同族元素共存的配方']
];
for (const [name, key, badgeText, caption] of kpis) {
    const a = el('article', '', $(['ordinary', 'strict', 'invest'].includes(key) ? 'officialMetrics' : 'physicalMetrics'));
    if (key === 'strict') a.className = 'metric-core';
    const title = el('div', '', a);
    title.className = 'metric-title';
    el('span', name, title);
    if (badgeText) {
        const badge = el('em', badgeText, title);
        badge.className = key === 'strict' ? 'badge-core' : 'badge-extra';
    }
    el('b', end[key], a);
    el('small', caption, a);
}
$('runline').textContent = (
    (end.seconds / 60).toFixed(1) + ' 分钟生成 1,000 个有效结构（含终评，墙钟均值 ' + end.per_crystal.toFixed(2)
    + ' 秒/个）；调用语言模型 ' + end.calls + ' 次，共 ' + (end.tokens / 10000).toFixed(1) + ' 万 tokens，无重试。'
    + '最终 1,000 个结构中无未通过体积/近邻连通性检查者、无末态磁矩无法确定者、无奇电子却判为拓扑绝缘体类者。'
);

cumulative('heroCurve', '严格拓扑 S.U.N. 累计数：最终方案与基线', [baseline, end], 2, 800);

//============================================================
//                       首页：候选明细
//============================================================
const filters = [
    ['label', '拓扑类别：全部'],
    ['strict', '严格拓扑 S.U.N.：全部'],
    ['invest', '高置信拓扑：全部'],
    ['joint', physicalLabels.joint + '：全部'],
    ['pressure', physicalLabels.pressure + '：全部'],
    ['tier', '电子分档：全部']
];
for (const [key, label] of filters) {
    const s = el('select', '', $('filters'));
    s.id = 'f-' + key;
    s.setAttribute('aria-label', label);
    s.add(new Option(label, ''));
    for (const v of new Set(rows.map(r => r[key]))) {
        s.add(new Option(key === 'label' ? displayClass(v) : display(v), String(v)));
    }
    s.onchange = () => { offset = 0; list(); };
}

const labels = {
    id: '编号',
    formula: '化学式',
    root: '种子编号',
    sg: '空间群编号',
    label: '拓扑类别（保存胞）',
    ordinary: '公开 V5 普通 S.U.N.',
    strict: '严格拓扑 S.U.N.',
    invest: '高置信拓扑',
    mp_ed: '相对 MP 凸包的能量差（eV/atom，稳定 < 0）',
    joint_ed: '相对联合凸包的距离（eV/atom，通过阈值 ≤ 1e-7）',
    moment: '末态预测最大原子磁矩（μB，低磁矩 < 0.10）',
    tier: '互斥电子分档（奇电子优先归入末档）',
    framework: '几何骨架编号',
    joint: physicalLabels.joint,
    pressure: physicalLabels.pressure,
    cif_sha256: '最终结构 CIF 的 SHA-256'
};
let offset = 0;

function details(r) {
    $('details').replaceChildren();
    $('detailTitle').innerHTML = formulaHTML(r.formula) + ' · ' + r.id;
    for (const [k, l] of Object.entries(labels)) {
        el('dt', l, $('details'));
        let value = k === 'label' ? displayClass(r[k]) : display(r[k]);
        if (k === 'mp_ed' || k === 'joint_ed') value = formatEnergy(r[k]);
        if (r[k] != null && k === 'moment') value = r[k].toFixed(4);
        const dd = el('dd', value, $('details'));
        if (k === 'formula') dd.innerHTML = formulaHTML(r.formula);
    }
    $('detail').showModal();
}

function list() {
    const q = $('query').value.trim().toLowerCase();
    const selection = rows.filter(r => (
        [r.id, r.formula, r.root].join(' ').toLowerCase().includes(q)
        && filters.every(([k]) => !$('f-' + k).value || String(r[k]) === $('f-' + k).value)
    ));
    const body = $('candidates').tBodies[0];
    body.replaceChildren();
    for (const r of selection.slice(offset, offset + 10)) {
        const tr = body.insertRow();
        el('button', r.id, tr.insertCell()).onclick = () => details(r);
        tr.insertCell().innerHTML = formulaHTML(r.formula);
        tr.insertCell().textContent = displayClass(r.label);
        for (const k of ['strict', 'invest', 'joint', 'pressure']) {
            const cell = tr.insertCell();
            const pill = el('span', r[k] ? '是' : '否', cell);
            pill.className = r[k] ? 'pill-yes' : 'pill-no';
        }
    }
    $('count').textContent = (
        (selection.length ? (offset + 1) + '–' + Math.min(offset + 10, selection.length) : '0')
        + ' / ' + selection.length + ' 个'
    );
    $('prev').disabled = offset === 0;
    $('next').disabled = offset + 10 >= selection.length;
}
$('close').onclick = () => $('detail').close();
$('query').oninput = () => { offset = 0; list(); };
$('prev').onclick = () => { offset -= 10; list(); };
$('next').onclick = () => { offset += 10; list(); };
list();

//============================================================
//                       实验页
//============================================================
const compare = ledger.filter(r => ['单点替位基线', '并发搜索', '58元素配方排重', '四重物理筛选', '并发物理筛选', '995晶对照', '千晶终版'].includes(r.arm));
bars(
    'comparison',
    '严格拓扑 S.U.N. 占有效结构的比例（%）',
    compare.map(r => [armName(r.arm), Number((r.strict / r.exports * 100).toFixed(1)), armBarColor(r.arm)]),
    '%',
    100
);

// 运行速度（卡片 + 柱图）
const speedArms = ledger.filter(r => ['单点替位基线', '并发搜索', '四重物理筛选', '并发物理筛选', '千晶终版'].includes(r.arm));
const perHour = r => r.strict * 3600 / r.seconds;
for (const [name, value, caption] of [
    ['每个结构耗时', end.per_crystal.toFixed(2) + NB + '秒', '基线为 ' + baseline.per_crystal.toFixed(2) + NB + '秒，快 ' + (baseline.per_crystal / end.per_crystal).toFixed(1) + NB + '倍'],
    ['1,000 个总耗时', (end.seconds / 60).toFixed(1) + NB + '分钟', '基线为 ' + (baseline.seconds / 3600).toFixed(2) + NB + '小时'],
    ['每小时严格命中', Math.round(perHour(end)).toLocaleString('zh-CN') + NB + '个', '基线为 ' + Math.round(perHour(baseline)) + NB + '个，约 ' + (perHour(end) / perHour(baseline)).toFixed(1) + NB + '倍']
]) {
    const a = el('article', '', $('speedCards'));
    el('span', name, a);
    el('b', value, a);
    el('small', caption, a);
}
bars('speed', '每个结构的平均耗时（秒，越短越好）', speedArms.map(r => [armName(r.arm), Number(r.per_crystal.toFixed(2)), armBarColor(r.arm)]), '秒');

function curves() {
    const key = Number($('curveMetric').value);
    const previous = $('curve').querySelector('.chart > svg');
    if (previous) {
        chartObserver.unobserve(previous);
        activeLayouts.delete(previous);
    }
    $('curve').replaceChildren();
    const title = key === 2 ? '严格拓扑 S.U.N. 累计数' : '普通 S.U.N. 累计数';
    cumulative('curve', title, compare.filter(r => ['单点替位基线', '并发搜索', '58元素配方排重', '并发物理筛选', '千晶终版'].includes(r.arm)), key, 1000);
}
$('curveMetric').onchange = curves;
curves();

const prefixTable = $('prefix');
const prefixHead = prefixTable.createTHead().insertRow();
for (const label of ['实验', '普通 S.U.N.', '严格拓扑', '高置信', physicalLabels.joint, physicalLabels.pressure, '排除稀疏体系', physicalLabels.pairsShort]) {
    el('th', label, prefixHead);
}
const prefixBody = prefixTable.createTBody();
for (const [arm, run] of Object.entries(window.STAGE.prefix)) {
    const row = prefixBody.insertRow();
    if (arm === '千晶终版') row.className = 'current';
    const pressure = run.pressures.development;
    for (const value of [
        armName(arm),
        run.ordinary,
        run.strict,
        run.investment,
        run.pressures.unshifted.joint_low.formulas,
        pressure.joint_low.formulas,
        pressure.dense.formulas,
        pressure.no_core_pair.formulas
    ]) row.insertCell().textContent = display(value);
}

const concentrationArms = ['单点替位基线', '千晶终版'].map(byArm);
bars(
    'concentration',
    '产出最多的种子占全部结构的比例（%）',
    concentrationArms.flatMap(r => [['top1', '第 1'], ['top3', '前 3']].map(([k, lbl]) => [
        armName(r.arm) + ' · ' + lbl, Number((100 * r[k]).toFixed(1)), armBarColor(r.arm)
    ])),
    '%',
    100
);
bars(
    'concentration',
    '命中最多的种子占严格拓扑命中的比例（%）',
    concentrationArms.flatMap(r => [['strict_top1', '第 1'], ['strict_top3', '前 3']].map(([k, lbl]) => [
        armName(r.arm) + ' · ' + lbl, Number((100 * r[k]).toFixed(1)), armBarColor(r.arm)
    ])),
    '%',
    100
);

const fields = {
    name: '实验',
    roots: '种子',
    exports: '有效结构',
    per_crystal: '秒/个',
    ordinary: '普通 S.U.N.',
    strict: '严格拓扑',
    invest: '高置信',
    joint: physicalLabels.joint,
    press: physicalLabels.pressure,
    pairs: physicalLabels.pairsShort,
    scope: '备注'
};
const header = $('ledger').createTHead().insertRow();
for (const l of Object.values(fields)) el('th', l, header);
const ledgerBody = $('ledger').createTBody();

// 备注栏按归档停止收据补充状态与历史区间
function ledgerNote(r) {
    if (r.arm === '76元素部分终评' && r.bounds) {
        return '前 451 导出含 4 个隔离待判，另 7 个后续导出未评；全量 458 对应严格 '
            + r.bounds.strict.join('–') + '、高置信 ' + r.bounds.invest.join('–') + '。';
    }
    if (r.arm === '76元素千步基线') {
        return '完成 1,000 次正式尝试（980 导出）；历史区间严格 771–776、高置信 450–455。';
    }
    if (r.arm === '分折验证一组') return '达请求数上限停止（已完成结算）。';
    if (r.arm === '995晶对照') return '搜索前沿耗尽停止（已完成结算）。';
    if (r.bounds) {
        return '另有 ' + r.bounds.pending_exports + ' 个未判定；全量对应严格 '
            + r.bounds.strict.join('–') + '、高置信 ' + r.bounds.invest.join('–') + '。';
    }
    return r.scope;
}
// 将底层实验记录的 DD-MM-YY 日期前缀规范化为 YYYY/MM/DD（如 18-11-26 → 2026/11/18）
function formatExpDate(name) {
    const m = /^(\d{2})-(\d{2})-(\d{2})/.exec(name);
    return m ? '20' + m[3] + '/' + m[2] + '/' + m[1] : name.slice(0, 8);
}
function renderLedger() {
    const core = $('ledgerScope').value === 'core';
    ledgerBody.replaceChildren();
    for (const r of core ? ledger.filter(v => coreArms.has(v.arm)) : ledger) {
        const tr = ledgerBody.insertRow();
        if (r.arm === '千晶终版') tr.className = 'current';
        if (r.arm === '单点替位基线') tr.className = 'baseline';
        for (const k of Object.keys(fields)) {
            const cell = tr.insertCell();
            let value = r[k];
            if (k === 'name') value = formatExpDate(r.name) + '\n' + armName(r.arm);
            if (k === 'scope') value = ledgerNote(r);
            if (value == null || value === '') {
                cell.textContent = '—';
                cell.className = 'cell-empty';
                cell.title = '未提供';
            } else {
                cell.textContent = k === 'per_crystal' ? value.toFixed(2) : display(value);
            }
        }
    }
}
$('ledgerScope').onchange = renderLedger;
renderLedger();

//============================================================
//                       物理页（理化信息特征）
//============================================================
// 按具名字段显式绑定六档互斥分档，避免依赖键序
const subtierSpec = [
    ['valence_balanced_and_gap_prob_ge_050', '价态平衡且 p ≥ 0.5'],
    ['valence_balanced_only', '仅价态平衡'],
    ['gap_prob_ge_050_only', '仅分数 p ≥ 0.5'],
    ['typical_anion_only_narrow_gap_pool', '仅含典型阴离子'],
    ['intermetallic_metal_or_semimetal', '其余金属或半金属'],
    ['odd_filling_metal_or_semimetal', '奇电子金属/半金属']
];
const subtierCounts = physics.electronic_subtiers_on_strict_joint_low_moment;
bars(
    'electrons',
    physicalLabels.joint + '化学式的电子分档',
    subtierSpec.map(([k, label]) => [label, subtierCounts[k], k === 'odd_filling_metal_or_semimetal' ? ACCENT : NEUTRAL]),
    '不重复化学式数',
    null,
    '分档顺序：92 个奇电子化学式先归入末档，其余 444 个偶电子候选再按带隙分数与价态分档。'
);
bars(
    'elements',
    '含 V、Fe、Co、Ni 的化学式数',
    ['V', 'Fe', 'Co', 'Ni'].map(k => ['含 ' + k, physics.recovered_elements[k].strict_joint_low, k === 'Ni' ? ACCENT : NEUTRAL]),
    '不重复化学式数',
    null,
    '在 536 个联合凸包非磁化学式内逐元素计数，四类无交集。'
);
bars(
    'funnel',
    '最终方案逐项物理筛选后的数量',
    [
        ['严格拓扑 S.U.N.（结构）', end.strict, ACCENT],
        [physicalLabels.joint, end.joint],
        [physicalLabels.pressure, end.press],
        ['排除稀疏体系', end.dense],
        [physicalLabels.pairs, end.pairs]
    ],
    '',
    null,
    '第一行按结构计（655 个结构对应 584 个化学式），其余各行按不重复化学式计。'
);

//============================================================
//                       搜索方法页：闭环流程图
//============================================================
const stages = [
    ['1. 选择种子', '依次扫描 400 个可选种子'],
    ['2. 列出替换方案', '单点、整轨道、双轨道'],
    ['3. 物理预筛', '磁矩、电子数、能量、结构'],
    ['4. 语言模型排序', '仅从上屏 ≤ 24 项中选号'],
    ['5. 弛豫与评估', '4 常驻物理进程并行计算'],
    ['6. 记录与反馈', '更新相图、骨架计数、得分']
];
const flowSummary = '一轮搜索闭环：' + stages.map(([t, s]) => t + '（' + s + '）').join(' → ');
const flowFigure = plot('flow', '一轮搜索的流程', (s, width) => {
    const compact = width < 810;
    const margin = compact ? 8 : 12;
    const gap = compact ? 30 : 42;
    const box = compact ? width - 34 : (width - 2 * margin - 2 * gap) / 3;
    const height = 80;
    const positions = stages.map((_, i) => {
        const col = i < 3 ? i : 5 - i;
        return [compact ? margin : margin + col * (box + gap), 8 + (compact ? i : Number(i >= 3)) * (height + gap)];
    });
    function arrow(x1, y1, x2, y2, stroke = '#8a877d') {
        svgNode('line', {x1, y1, x2, y2, stroke, 'stroke-width': 2, 'stroke-linecap': 'round'}, s);
        const a = Math.atan2(y2 - y1, x2 - x1), sz = 7;
        const p1 = (x2 - sz * Math.cos(a - .45)) + ',' + (y2 - sz * Math.sin(a - .45));
        const p2 = (x2 - sz * Math.cos(a + .45)) + ',' + (y2 - sz * Math.sin(a + .45));
        svgNode('polygon', {points: x2 + ',' + y2 + ' ' + p1 + ' ' + p2, fill: stroke}, s);
    }
    stages.forEach(([title, sub], i) => {
        const [x, y] = positions[i];
        const isModelStep = i === 3;
        svgNode('rect', {
            x, y, width: box, height, rx: 10,
            fill: isModelStep ? '#f7ebe4' : '#f0eee6',
            stroke: isModelStep ? '#d97757' : '#dcd8cc',
            'stroke-width': isModelStep ? 1.8 : 1
        }, s);
        txt(s, x + box / 2, y + 33, title, 'middle', 18, INK);
        txt(s, x + box / 2, y + 58, sub, 'middle', 15, MUTED);
        if (compact && i < stages.length - 1) arrow(x + box / 2, y + height + 5, x + box / 2, y + height + gap - 5);
        if (!compact) {
            if (i < 2) arrow(x + box + 6, y + height / 2, x + box + gap - 6, y + height / 2);
            if (i === 2) arrow(x + box / 2, y + height + 6, x + box / 2, y + height + gap - 6);
            if (i === 3 || i === 4) arrow(x - 6, y + height / 2, x - gap + 6, y + height / 2);
            if (i === 5) arrow(x + box / 2, y - 6, x + box / 2, y - gap + 6, '#c96442');
        }
    });
    if (compact) {
        const edge = margin + box, side = width - 6, y = positions[5][1] + height / 2;
        svgNode('path', {d: 'M' + edge + ' ' + y + ' H' + side + ' V48 H' + (edge + 6),
            fill: 'none', stroke: '#c96442', 'stroke-width': 2}, s);
        arrow(edge + 12, 48, edge + 2, 48, '#c96442');
    }
    return positions[5][1] + height + 8;
}, flowSummary);
const flowLegend = el('div', '', flowFigure);
flowLegend.className = 'legend';
for (const [bg, border, label] of [
    ['#f7ebe4', '#d97757', '调用语言模型（仅第 4 步，8 并发选号通道）'],
    ['#f0eee6', '#dcd8cc', '确定性程序与 4 常驻物理计算进程']
]) {
    const item = el('span', '', flowLegend);
    const sw = el('i', '', item);
    sw.className = 'legend-swatch';
    sw.style.background = bg;
    sw.style.borderColor = border;
    item.append(label);
}

// 随包字体加载完成后重绘仍在 DOM 中的图表，使柱状图标签按实际字体测宽
if (document.fonts) document.fonts.ready.then(() => { for (const f of activeLayouts.values()) f(); });

renderMathInElement(document.querySelector('main'), {
    delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '$', right: '$', display: false }
    ],
    throwOnError: true
});
