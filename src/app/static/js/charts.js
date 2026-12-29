/* Personal System Inspector 2.0 — shared chart components and formatting helpers.
 * Pure browser JavaScript, Vue 3 global build, native SVG, no external assets.
 */
(function () {
  'use strict';

  const STATUS_KEYS = ['OK', 'WARNING', 'CRITICAL', 'UNKNOWN'];
  const STATUS_COLORS = {
    OK: '#16a34a',
    WARNING: '#d97706',
    CRITICAL: '#dc2626',
    UNKNOWN: '#64748b'
  };
  const STATUS_LABELS = { OK: '正常', WARNING: '警告', CRITICAL: '严重', UNKNOWN: '未知', DISABLED: '已停用' };
  const LAYER_ORDER = ['server', 'application', 'business'];
  const LAYER_LABELS = { server: '服务器层', application: '应用层', business: '业务层' };
  const LAYER_COLORS = { server: '#2563eb', application: '#7c3aed', business: '#d97706' };

  const TIME_FMT = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
  });
  const SHORT_FMT = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
  });

  function parseDate(value) {
    if (value instanceof Date) return value;
    if (typeof value === 'number') return new Date(value);
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      return new Date(value + 'T00:00:00+08:00');
    }
    return new Date(value);
  }

  function fmtTime(value, fallback) {
    if (value === null || value === undefined || value === '') return fallback === undefined ? '尚无' : fallback;
    const date = parseDate(value);
    if (!isFinite(date.getTime())) return String(value);
    return TIME_FMT.format(date).replace(/\//g, '-');
  }

  function fmtShortTime(value) {
    if (value === null || value === undefined || value === '') return '';
    const date = parseDate(value);
    if (!isFinite(date.getTime())) return String(value);
    return SHORT_FMT.format(date).replace(/\//g, '-');
  }

  function fmtDate(value) {
    const text = fmtTime(value, '');
    return text ? text.split(' ')[0] : '';
  }

  function num(value) {
    if (value === null || value === undefined || value === '' || typeof value === 'boolean') return NaN;
    return Number(value);
  }

  function fmtNumber(value) {
    const n = num(value);
    if (!isFinite(n)) return '—';
    const abs = Math.abs(n);
    if (abs >= 100000000) return (n / 100000000).toFixed(abs >= 1000000000 ? 1 : 2).replace(/\.?0+$/, '') + '亿';
    if (abs >= 10000) return (n / 10000).toFixed(abs >= 1000000 ? 0 : 1).replace(/\.?0+$/, '') + '万';
    return n.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
  }

  function fmtBytes(value) {
    const n = num(value);
    if (!isFinite(n)) return '—';
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let size = Math.abs(n);
    let index = 0;
    while (size >= 1024 && index < units.length - 1) { size /= 1024; index += 1; }
    const sign = n < 0 ? '-' : '';
    return sign + (index === 0 ? Math.round(size) : size.toFixed(size >= 100 ? 0 : 1)) + ' ' + units[index];
  }

  // "0/1" describes a binary flag, not a physical unit. Raw values are shown
  // without appending it, otherwise 1 would render as the misleading "10/1".
  function fmtUnit(unit) {
    if (unit === null || unit === undefined) return '';
    const suffix = String(unit);
    return suffix === '0/1' ? '' : suffix;
  }

  function fmtValue(value, unit) {
    const n = num(value);
    if (!isFinite(n)) return '—';
    const suffix = fmtUnit(unit);
    if (suffix === 'bytes' || suffix === 'B') return fmtBytes(n);
    if (suffix === '%' || suffix === '％') return fmtNumber(n) + '%';
    if (!suffix) return fmtNumber(n);
    const spaced = /^[A-Za-z]/.test(suffix) ? ' ' : '';
    return fmtNumber(n) + spaced + suffix;
  }

  function fmtLatency(value) {
    const n = num(value);
    if (!isFinite(n)) return '—';
    if (Math.abs(n) < 1000) return Math.round(n) + ' ms';
    return (n / 1000).toFixed(2).replace(/\.?0+$/, '') + ' s';
  }

  function statusClass(value) {
    const key = String(value === null || value === undefined ? '' : value).toUpperCase();
    return STATUS_KEYS.indexOf(key) >= 0 ? key : 'UNKNOWN';
  }

  function statusLabel(value) {
    const key = String(value === null || value === undefined ? '' : value).toUpperCase();
    return STATUS_LABELS[key] || key || '未知';
  }

  function aggregateStatus(counts, total) {
    const normalized = counts || {};
    const enabled = total === undefined || total === null
      ? STATUS_KEYS.reduce(function (sum, key) { return sum + Number(normalized[key] || 0); }, 0)
      : Number(total);
    if (!enabled) return 'UNKNOWN';
    if (Number(normalized.CRITICAL || 0) > 0) return 'CRITICAL';
    if (Number(normalized.WARNING || 0) > 0) return 'WARNING';
    if (Number(normalized.UNKNOWN || 0) > 0) return Number(normalized.UNKNOWN) === enabled ? 'UNKNOWN' : 'WARNING';
    return 'OK';
  }

  function iso(value) {
    if (!value) return null;
    if (value._isAMomentObject) return value.toISOString();
    if (value instanceof Date) return value.toISOString();
    return String(value);
  }

  function iconSvg(body) {
    return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + '</svg>';
  }

  /* Static, trusted icon markup. Never pass API data into this map. */
  const ICONS = {
    dashboard: iconSvg('<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'),
    overview: iconSvg('<path d="M4 13h6V4H4zM14 20h6v-9h-6zM14 8h6V4h-6zM4 20h6v-3H4z"/>'),
    inspection: iconSvg('<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 10h6M9 14h6M9 18h4"/>'),
    'inspection-group': iconSvg('<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 10h6M9 14h6M9 18h4"/>'),
    host: iconSvg('<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/>'),
    hosts: iconSvg('<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/>'),
    service: iconSvg('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.5 3.5 5.5 3.5 9s-1 6.5-3.5 9c-2.5-2.5-3.5-5.5-3.5-9s1-6.5 3.5-9z"/>'),
    services: iconSvg('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.5 3.5 5.5 3.5 9s-1 6.5-3.5 9c-2.5-2.5-3.5-5.5-3.5-9s1-6.5 3.5-9z"/>'),
    docker: iconSvg('<path d="M3 12h18a7 7 0 0 1-7 7H8a5 5 0 0 1-5-5zM7 9V7h3v2M11 9V7h3v2M15 9V7h3v2M11 6V4h3v2"/><path d="M21 13.5c1-.5 1.7-1.2 2-2.2"/>'),
    database: iconSvg('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>'),
    databases: iconSvg('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>'),
    log: iconSvg('<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>'),
    logs: iconSvg('<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 12h7M9 16h7"/>'),
    jenkins: iconSvg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
    history: iconSvg('<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 4v4h4M12 7v5l3 2"/>'),
    tasks: iconSvg('<path d="M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2"/>'),
    config: iconSvg('<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>'),
    'config-group': iconSvg('<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>'),
    users: iconSvg('<circle cx="9" cy="8" r="3.5"/><path d="M3 20a6 6 0 0 1 12 0M16 5a3.5 3.5 0 0 1 0 7M17 14.5a5.5 5.5 0 0 1 4 5.5"/>'),
    ai: iconSvg('<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>'),
    server: iconSvg('<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/>'),
    application: iconSvg('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M7 6.5h.01M10 6.5h.01M8 13l-2 2 2 2M12 17h4"/>'),
    business: iconSvg('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/><path d="M4 10l6-6 6 9 5-4"/>')
  };

  function icon(name) {
    return Object.prototype.hasOwnProperty.call(ICONS, name) ? ICONS[name] : '';
  }

  const StatusDonut = {
    name: 'StatusDonut',
    props: {
      counts: { type: Object, default: function () { return {}; } },
      centerLabel: { type: String, default: '启用检查项' },
      total: { type: Number, default: null }
    },
    computed: {
      colors: function () { return STATUS_COLORS; },
      keys: function () { return STATUS_KEYS; },
      labels: function () { return STATUS_LABELS; },
      totalCount: function () {
        if (this.total !== null && this.total !== undefined) return Number(this.total);
        const counts = this.counts || {};
        return STATUS_KEYS.reduce(function (sum, key) { return sum + Number(counts[key] || 0); }, 0);
      },
      segments: function () {
        const circumference = 2 * Math.PI * 54;
        const total = this.totalCount;
        let offset = 0;
        return STATUS_KEYS.map(function (key) {
          const value = Number((this.counts || {})[key] || 0);
          const length = total ? circumference * value / total : 0;
          const segment = {
            key: key,
            value: value,
            color: STATUS_COLORS[key],
            dash: length + ' ' + (circumference - length),
            offset: -offset
          };
          offset += length;
          return segment;
        }, this);
      }
    },
    template: `<div class="donut-wrap">
      <svg viewBox="0 0 140 140" class="donut" role="img" :aria-label="'状态分布，共 ' + totalCount + ' 项'">
        <circle cx="70" cy="70" r="54" fill="none" stroke="#eef2f7" stroke-width="18"></circle>
        <circle v-for="segment in segments" :key="segment.key" cx="70" cy="70" r="54" fill="none" :stroke="segment.color" stroke-width="18" :stroke-dasharray="segment.dash" :stroke-dashoffset="segment.offset" transform="rotate(-90 70 70)"></circle>
        <text x="70" y="67" text-anchor="middle" class="donut-total">{{ totalCount }}</text>
        <text x="70" y="87" text-anchor="middle" class="donut-label">{{ centerLabel }}</text>
      </svg>
      <div class="legend vertical">
        <div v-for="key in keys" :key="key" class="legend-item"><i :style="{ background: colors[key] }"></i><span>{{ labels[key] }}</span><strong>{{ (counts || {})[key] || 0 }}</strong></div>
      </div>
    </div>`
  };

  const TrendChart = {
    name: 'TrendChart',
    props: {
      rows: { type: Array, default: function () { return []; } },
      history: { type: Array, default: function () { return []; } },
      days: { type: Number, default: 30 }
    },
    computed: {
      colors: function () { return STATUS_COLORS; },
      keys: function () { return STATUS_KEYS; },
      labels: function () { return STATUS_LABELS; },
      dataRows: function () {
        const source = (this.rows && this.rows.length) ? this.rows : (this.history || []);
        const limit = Math.max(1, Number(this.days || 30));
        return source.slice(-limit);
      },
      maxTotal: function () {
        return Math.max(1, ...this.dataRows.map(function (row) {
          return STATUS_KEYS.reduce(function (sum, key) { return sum + Number(row[key] || 0); }, 0);
        }));
      },
      bars: function () {
        const rows = this.dataRows;
        const width = 760; const left = 38; const right = 14; const top = 18; const plotHeight = 190;
        const plotWidth = width - left - right;
        const step = plotWidth / Math.max(1, rows.length);
        const barWidth = Math.max(4, Math.min(36, step * 0.62));
        const max = this.maxTotal;
        return rows.map(function (row, index) {
          const x = left + step * index + (step - barWidth) / 2;
          let bottom = top + plotHeight;
          const segments = [];
          STATUS_KEYS.forEach(function (key) {
            const value = Number(row[key] || 0);
            if (!value) return;
            const height = plotHeight * value / max;
            bottom -= height;
            segments.push({ key: key, color: STATUS_COLORS[key], x: x, y: bottom, width: barWidth, height: height });
          });
          return {
            x: x, width: barWidth, segments: segments,
            label: String(row.date || '').slice(5),
            total: STATUS_KEYS.reduce(function (sum, key) { return sum + Number(row[key] || 0); }, 0)
          };
        });
      },
      segments: function () {
        return this.bars.flatMap(function (bar) { return bar.segments; });
      },
      grid: function () {
        const lines = [];
        for (let index = 0; index <= 4; index += 1) {
          lines.push({ y: 18 + 190 * index / 4, value: Math.round(this.maxTotal * (1 - index / 4)) });
        }
        return lines;
      },
      labelEvery: function () {
        return Math.max(1, Math.ceil(this.dataRows.length / 8));
      }
    },
    methods: {
      tick: function (value) { return fmtNumber(value); }
    },
    template: `<div class="trend">
      <svg viewBox="0 0 760 248" class="trend-svg" role="img" aria-label="巡检状态趋势图">
        <line v-for="line in grid" :key="'g' + line.y" x1="38" :y1="line.y" x2="746" :y2="line.y" class="grid-line"></line>
        <text v-for="line in grid" :key="'gt' + line.y" x="4" :y="line.y + 4" class="axis-label">{{ tick(line.value) }}</text>
        <rect v-for="(segment, index) in segments" :key="'s' + index" :x="segment.x" :y="segment.y" :width="segment.width" :height="segment.height" :fill="segment.color" rx="1.5"></rect>
        <text v-for="(bar, index) in bars" v-show="index % labelEvery === 0" :key="'l' + index" :x="bar.x + bar.width / 2" y="231" text-anchor="middle" class="axis-label">{{ bar.label }}</text>
      </svg>
      <div v-if="!dataRows.length" class="empty chart-empty">暂无历史数据</div>
      <div class="legend">
        <div v-for="key in keys" :key="key" class="legend-item"><i :style="{ background: colors[key] }"></i><span>{{ labels[key] }}</span></div>
      </div>
    </div>`
  };

  const LineChart = {
    name: 'LineChart',
    props: {
      points: { type: Array, default: function () { return []; } },
      unit: { type: String, default: '' },
      color: { type: String, default: '#2563eb' },
      label: { type: String, default: '' }
    },
    computed: {
      plot: function () {
        const width = 760; const height = 250; const left = 50; const right = 16; const top = 20; const plotHeight = 168; const plotWidth = width - left - right;
        const values = (this.points || []).map(function (point) {
          return { time: parseDate(point.observed_at), value: num(point.value), raw: point.observed_at };
        }).filter(function (point) {
          return isFinite(point.value) && isFinite(point.time.getTime());
        });
        if (!values.length) return { width: width, height: height, values: [], path: '', area: '', dots: [], yTicks: [], xTicks: [], single: false };
        let min = Math.min.apply(null, values.map(function (p) { return p.value; }));
        let max = Math.max.apply(null, values.map(function (p) { return p.value; }));
        if (min === max) {
          const pad = Math.max(1, Math.abs(min) * 0.1);
          min -= pad; max += pad;
        } else {
          const pad = (max - min) * 0.12;
          min -= pad; max += pad;
        }
        const xAt = function (index) {
          return values.length === 1 ? left + plotWidth / 2 : left + plotWidth * index / (values.length - 1);
        };
        const yAt = function (value) {
          return top + plotHeight - plotHeight * (value - min) / (max - min);
        };
        const coords = values.map(function (point, index) {
          return { x: xAt(index), y: yAt(point.value), time: point.time, value: point.value, raw: point.raw };
        });
        const path = coords.map(function (point, index) {
          return (index ? 'L' : 'M') + point.x.toFixed(2) + ' ' + point.y.toFixed(2);
        }).join(' ');
        const baseline = top + plotHeight;
        const area = coords.length > 1
          ? 'M' + coords[0].x.toFixed(2) + ' ' + baseline + ' ' + coords.map(function (p) { return 'L' + p.x.toFixed(2) + ' ' + p.y.toFixed(2); }).join(' ') + ' L' + coords[coords.length - 1].x.toFixed(2) + ' ' + baseline + ' Z'
          : '';
        const yTicks = [];
        for (let index = 0; index <= 4; index += 1) {
          const value = max - (max - min) * index / 4;
          yTicks.push({ y: top + plotHeight * index / 4, value: value });
        }
        const tickCount = Math.min(5, coords.length);
        const indexes = [];
        for (let index = 0; index < tickCount; index += 1) {
          indexes.push(tickCount === 1 ? 0 : Math.round((coords.length - 1) * index / (tickCount - 1)));
        }
        const xTicks = Array.from(new Set(indexes)).map(function (index) {
          return { x: coords[index].x, label: fmtShortTime(values[index].raw), anchor: index === 0 ? 'start' : (index === coords.length - 1 ? 'end' : 'middle') };
        });
        const showAllDots = coords.length <= 80;
        const dots = coords.filter(function (_, index) {
          return showAllDots || index === coords.length - 1 || index === 0;
        });
        return {
          width: width, height: height, values: values, coords: coords, path: path, area: area,
          dots: dots, yTicks: yTicks, xTicks: xTicks, single: coords.length === 1
        };
      },
      pretty: function () { return fmtNumber; }
    },
    methods: {
      yLabel: function (value) { return fmtValue(value, this.unit); },
      pointTitle: function (point) {
        return fmtTime(point.raw) + ' · ' + fmtValue(point.value, this.unit);
      }
    },
    template: `<div class="line-chart">
      <div v-if="!plot.values.length" class="empty">所选时间范围内暂无指标样本</div>
      <svg v-else class="line-svg" :viewBox="'0 0 ' + plot.width + ' ' + plot.height" role="img" :aria-label="(label || '指标') + '趋势图'">
        <line v-for="tick in plot.yTicks" :key="'yg' + tick.y" x1="50" :y1="tick.y" x2="744" :y2="tick.y" class="grid-line"></line>
        <text v-for="tick in plot.yTicks" :key="'yt' + tick.y" x="44" :y="tick.y + 3" text-anchor="end" class="axis-label">{{ yLabel(tick.value) }}</text>
        <path v-if="plot.area" :d="plot.area" :fill="color" class="line-area"></path>
        <path :d="plot.path" :stroke="color" class="line-path"></path>
        <circle v-for="(point, index) in plot.dots" :key="'d' + index" :cx="point.x" :cy="point.y" :r="plot.single ? 4 : 2.6" :fill="color" class="line-dot"><title>{{ pointTitle(point) }}</title></circle>
        <text v-for="(tick, index) in plot.xTicks" :key="'xt' + index" :x="tick.x" y="222" :text-anchor="tick.anchor" class="axis-label">{{ tick.label }}</text>
        <text v-if="plot.single" :x="plot.coords[0].x" :y="plot.coords[0].y - 12" text-anchor="middle" class="axis-label">{{ pointTitle(plot.coords[0]) }}</text>
      </svg>
    </div>`
  };

  const Sparkline = {
    name: 'Sparkline',
    props: {
      points: { type: Array, default: function () { return []; } },
      color: { type: String, default: '#2563eb' }
    },
    computed: {
      path: function () {
        const values = (this.points || []).map(function (point) { return num(point.value); }).filter(function (value) { return isFinite(value); });
        if (values.length < 2) return '';
        const min = Math.min.apply(null, values);
        const max = Math.max.apply(null, values);
        const span = max - min || 1;
        return values.map(function (value, index) {
          const x = 1 + 118 * index / (values.length - 1);
          const y = 30 - 28 * (value - min) / span;
          return (index ? 'L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(1);
        }).join(' ');
      }
    },
    template: `<svg class="sparkline" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true"><path v-if="path" :d="path" fill="none" :stroke="color" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></path></svg>`
  };

  window.InspectorCharts = {
    STATUS_KEYS: STATUS_KEYS,
    STATUS_COLORS: STATUS_COLORS,
    STATUS_LABELS: STATUS_LABELS,
    LAYER_ORDER: LAYER_ORDER,
    LAYER_LABELS: LAYER_LABELS,
    LAYER_COLORS: LAYER_COLORS,
    fmtTime: fmtTime,
    fmtShortTime: fmtShortTime,
    fmtDate: fmtDate,
    fmtLatency: fmtLatency,
    fmtNumber: fmtNumber,
    fmtBytes: fmtBytes,
    fmtUnit: fmtUnit,
    fmtValue: fmtValue,
    statusClass: statusClass,
    statusLabel: statusLabel,
    aggregateStatus: aggregateStatus,
    iso: iso,
    icon: icon,
    ICONS: ICONS,
    StatusDonut: StatusDonut,
    TrendChart: TrendChart,
    LineChart: LineChart,
    Sparkline: Sparkline
  };
})();
