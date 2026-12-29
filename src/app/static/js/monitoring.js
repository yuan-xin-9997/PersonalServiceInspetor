/* Personal System Inspector 2.0 — three-layer monitoring dashboard component.
 * Exposes window.MonitoringView (Vue component options) for app.js.
 */
(function () {
  'use strict';

  const C = window.InspectorCharts;
  const StatusDonut = C.StatusDonut;
  const TrendChart = C.TrendChart;
  const LineChart = C.LineChart;
  const STATUS_KEYS = C.STATUS_KEYS;
  const LAYER_ORDER = C.LAYER_ORDER;
  const LAYER_LABELS = C.LAYER_LABELS;
  const LAYER_COLORS = C.LAYER_COLORS;

  const TABS = [
    { id: 'overview', label: '总览', icon: 'overview' },
    { id: 'server', label: '服务器', icon: 'server' },
    { id: 'application', label: '应用', icon: 'application' },
    { id: 'business', label: '业务', icon: 'business' }
  ];
  const HOUR_OPTIONS = [
    { value: 6, label: '6 小时' },
    { value: 24, label: '24 小时' },
    { value: 72, label: '3 天' },
    { value: 168, label: '7 天' },
    { value: 720, label: '30 天' }
  ];
  const POLL_MS = 60000;

  const IncidentTable = {
    name: 'IncidentTable',
    props: { items: { type: Array, default: function () { return []; } } },
    methods: {
      fmtTime: function (value) { return C.fmtTime(value); },
      reason: function (item) { return item.last_error || item.message || '—'; },
      incidentClass: function (item) {
        if (item.status === 'RECOVERED') return 'OK';
        if (item.status === 'CLOSED') return 'UNKNOWN';
        return C.statusClass(item.severity || item.status);
      },
      incidentLabel: function (item) {
        if (item.status === 'RECOVERED') return '已恢复';
        if (item.status === 'CLOSED') return '已关闭';
        return C.statusLabel(item.severity || item.status);
      },
      duration: function (item) {
        const seconds = Math.max(0, Number(item.duration_seconds || 0));
        if (seconds < 60) return Math.round(seconds) + ' 秒';
        if (seconds < 3600) return Math.round(seconds / 60) + ' 分钟';
        if (seconds < 86400) return (seconds / 3600).toFixed(1).replace(/\.0$/, '') + ' 小时';
        return (seconds / 86400).toFixed(1).replace(/\.0$/, '') + ' 天';
      }
    },
    template: `<div class="table-wrap">
      <table>
        <thead><tr><th>状态</th><th>系统</th><th>首次发生</th><th>失败次数</th><th>持续时间</th><th>最近错误</th></tr></thead>
        <tbody>
          <tr v-if="!items.length"><td colspan="6" class="muted">暂无记录</td></tr>
          <tr v-for="item in items" :key="item.id">
            <td><span :class="['status', incidentClass(item)]">{{ incidentLabel(item) }}</span></td>
            <td>{{ item.name || item.check_id }}<div class="subtle" v-if="item.category">{{ item.category }}</div></td>
            <td>{{ fmtTime(item.first_seen_at || item.opened_at) }}</td>
            <td>{{ item.failure_count || 1 }}</td>
            <td>{{ duration(item) }}</td>
            <td class="message">{{ reason(item) }}</td>
          </tr>
        </tbody>
      </table>
    </div>`
  };

  const MonitoringView = {
    name: 'MonitoringView',
    components: { StatusDonut: StatusDonut, TrendChart: TrendChart, LineChart: LineChart, IncidentTable: IncidentTable },
    props: { refreshTick: { type: Number, default: 0 } },
    data: function () {
      return {
        loading: true,
        error: '',
        overview: null,
        activeTab: 'overview',
        hours: 24,
        hourOptions: HOUR_OPTIONS,
        statusKeys: STATUS_KEYS,
        selectedMetric: null,
        selectedService: '',
        series: null,
        seriesLoading: false,
        seriesError: '',
        lastLoaded: null
      };
    },
    computed: {
      tabs: function () {
        const overview = this.overview;
        return TABS.map(function (tab) {
          let count;
          if (overview) {
            if (tab.id === 'overview') count = Number(overview.total || 0);
            else {
              const layer = (overview.layers || []).find(function (item) { return item.id === tab.id; });
              count = layer ? Number(layer.total || 0) : 0;
            }
          }
          return { id: tab.id, label: tab.label, icon: tab.icon, count: count };
        });
      },
      overallStatus: function () {
        if (!this.overview) return 'UNKNOWN';
        return this.overview.overall_status || C.aggregateStatus(this.overview.counts || {}, this.overview.total || 0);
      },
      counts: function () { return (this.overview && this.overview.counts) || {}; },
      layers: function () {
        const source = (this.overview && this.overview.layers) || [];
        return LAYER_ORDER.map(function (id) {
          return source.find(function (layer) { return layer.id === id; });
        }).filter(Boolean);
      },
      services: function () { return (this.overview && this.overview.services) || []; },
      kpis: function () { return (this.overview && this.overview.kpis) || []; },
      catalog: function () { return (this.overview && this.overview.metric_catalog) || []; },
      activeLayer: function () {
        if (this.activeTab === 'overview') return null;
        return (this.overview && this.overview.layers || []).find(function (layer) { return layer.id === this.activeTab; }, this) || null;
      },
      overviewKpis: function () {
        const all = this.kpis;
        const seen = new Set();
        const result = [];
        const push = function (rows) {
          rows.forEach(function (row) {
            const id = row.id || (row.check_id + ':' + row.key);
            if (!seen.has(id)) { seen.add(id); result.push(row); }
          });
        };
        const business = all.filter(function (row) { return row.layer === 'business'; });
        push(business);
        push(all.filter(function (row) { return row.layer === 'server'; }).slice(0, 4));
        push(all.filter(function (row) { return row.layer === 'application'; }).slice(0, 4));
        return result;
      },
      activeKpis: function () {
        if (!this.activeLayer) return [];
        return this.kpis.filter(function (row) { return row.layer === this.activeTab; }, this);
      },
      activeServices: function () {
        if (!this.activeLayer) return [];
        return this.services.filter(function (row) { return row.layer === this.activeTab; }, this);
      },
      layerChecks: function () {
        if (!this.activeLayer) return [];
        const checks = this.activeLayer.checks || [];
        if (!this.selectedService) return checks;
        return checks.filter(function (item) { return item.service === this.selectedService; }, this);
      },
      metricGroups: function () {
        const groups = new Map();
        (this.catalog || []).forEach(function (item) {
          if (!groups.has(item.check_id)) {
            groups.set(item.check_id, {
              check_id: item.check_id,
              label: (C.LAYER_LABELS[item.layer] || item.layer || '') + ' · ' + (item.check_name || item.check_id),
              layer: item.layer,
              metrics: []
            });
          }
          groups.get(item.check_id).metrics.push(item);
        });
        return Array.from(groups.values()).sort(function (a, b) {
          return (LAYER_ORDER.indexOf(a.layer) - LAYER_ORDER.indexOf(b.layer)) || String(a.label).localeCompare(String(b.label), 'zh-CN');
        });
      },
      selectedValue: function () {
        return this.selectedMetric ? this.selectedMetric.check_id + '::' + this.selectedMetric.metric_key : '';
      },
      seriesPoints: function () { return (this.series && this.series.items) || []; },
      seriesUnit: function () {
        if (this.selectedMetric && this.selectedMetric.unit !== undefined) return this.selectedMetric.unit || '';
        if (this.series && this.series.unit !== null && this.series.unit !== undefined) return this.series.unit;
        return '';
      },
      seriesColor: function () {
        const layer = this.selectedMetric && this.selectedMetric.layer;
        return LAYER_COLORS[layer] || '#2563eb';
      },
      selectedCheckName: function () {
        if (!this.selectedMetric) return '';
        return this.selectedMetric.check_name || '';
      },
      selectedServiceLabel: function () {
        if (!this.selectedMetric) return '';
        return this.selectedMetric.service || '';
      }
    },
    watch: {
      refreshTick: function () { this.load(); },
      activeTab: function (tab) { this.onTabChanged(tab); },
      hours: function () { this.loadSeries(); }
    },
    methods: {
      fmtTime: function (value) { return C.fmtTime(value); },
      fmtShortTime: function (value) { return C.fmtShortTime(value); },
      fmtValue: function (value, unit) { return C.fmtValue(value, unit); },
      fmtUnit: function (unit) { return C.fmtUnit(unit); },
      fmtNumber: function (value) { return C.fmtNumber(value); },
      fmtLatency: function (value) { return C.fmtLatency(value); },
      statusClass: function (value) { return C.statusClass(value); },
      statusLabel: function (value) { return C.statusLabel(value); },
      icon: function (name) { return C.icon(name); },
      layerLabel: function (id) { return LAYER_LABELS[id] || id || ''; },
      layerColor: function (id) { return LAYER_COLORS[id] || '#2563eb'; },
      itemStatusClass: function (item) { return C.statusClass(item.enabled === false ? 'UNKNOWN' : item.status); },
      itemStatusLabel: function (item) { return item.enabled === false ? '已停用' : C.statusLabel(item.status); },
      async fetchJSON(url) {
        let response;
        try {
          response = await fetch(url, { cache: 'no-store', credentials: 'same-origin' });
        } catch (error) {
          throw new Error('无法连接监控服务，请检查网络后重试');
        }
        if (response.status === 401) {
          window.location.assign('/login');
          const authError = new Error('登录已过期');
          authError.isAuth = true;
          throw authError;
        }
        let body = null;
        const text = await response.text();
        if (text) { try { body = JSON.parse(text); } catch (error) { body = null; } }
        if (!response.ok) {
          let message = '请求失败（' + response.status + '）';
          if (body) {
            if (typeof body.detail === 'string') message = body.detail;
            else if (body.error && typeof body.error.message === 'string') message = body.error.message;
            else if (Array.isArray(body.detail)) message = body.detail.map(function (entry) { return entry.msg || '参数错误'; }).join('；');
          }
          throw new Error(message);
        }
        if (body === null || typeof body !== 'object') throw new Error('服务响应异常，请稍后重试');
        return body;
      },
      async load() {
        if (this._loadingPromise) return this._loadingPromise;
        this.loading = true;
        this.error = '';
        const self = this;
        const promise = (async function () {
          try {
            const data = await self.fetchJSON('/api/monitoring/overview?days=30');
            if (self._unmounted) return;
            self.overview = data;
            self.lastLoaded = new Date();
            self.afterOverview();
          } catch (error) {
            if (error && error.isAuth) return;
            self.error = (error && error.message) || '加载监控数据失败';
          } finally {
            self.loading = false;
          }
        })();
        this._loadingPromise = promise;
        try { return await promise; } finally { this._loadingPromise = null; }
      },
      reload: function () { return this.load(); },
      metricFrom: function (item, layer) {
        return {
          check_id: item.check_id,
          check_name: item.check_name || item.check_id,
          service: item.service || '',
          layer: layer || item.layer || 'application',
          metric_key: item.metric_key !== undefined ? item.metric_key : item.key,
          label: item.label || item.metric_key || item.key,
          unit: item.unit === null || item.unit === undefined ? '' : String(item.unit)
        };
      },
      ensureMetricForTab: function (tab) {
        if (!tab || tab === 'overview') return;
        if (this.selectedMetric && this.selectedMetric.layer === tab) {
          this.loadSeries();
          return;
        }
        const layerKpis = this.kpis.filter(function (row) { return row.layer === tab; });
        const kpi = layerKpis.find(function (row) {
          return this.catalog.some(function (item) { return item.check_id === row.check_id && item.metric_key === row.key; });
        }, this);
        if (kpi) {
          this.selectedMetric = this.metricFrom(kpi, tab);
        } else {
          const metric = this.catalog.find(function (item) { return item.layer === tab; });
          if (!metric) { this.selectedMetric = null; this.series = null; return; }
          this.selectedMetric = this.metricFrom(metric, tab);
        }
        this.series = null;
        this.seriesError = '';
        this.loadSeries();
      },
      afterOverview: function () {
        if (this.selectedMetric) {
          const exists = this.catalog.some(function (item) {
            return item.check_id === this.selectedMetric.check_id && item.metric_key === this.selectedMetric.metric_key;
          }, this);
          if (!exists) { this.selectedMetric = null; this.series = null; }
        }
        if (this.activeTab !== 'overview') this.ensureMetricForTab(this.activeTab);
      },
      async loadSeries() {
        const metric = this.selectedMetric;
        if (!metric || !metric.check_id || !metric.metric_key) {
          this.series = null;
          this.seriesLoading = false;
          return;
        }
        const seq = (this._seriesSeq = (this._seriesSeq || 0) + 1);
        this.seriesLoading = true;
        this.seriesError = '';
        try {
          const query = new URLSearchParams({
            check_id: metric.check_id,
            metric_key: metric.metric_key,
            hours: String(this.hours)
          });
          const data = await this.fetchJSON('/api/monitoring/metrics?' + query.toString());
          if (this._unmounted || seq !== this._seriesSeq) return;
          this.series = data;
        } catch (error) {
          if (this._unmounted || seq !== this._seriesSeq || (error && error.isAuth)) return;
          this.seriesError = (error && error.message) || '加载指标趋势失败';
          this.series = null;
        } finally {
          if (seq === this._seriesSeq) this.seriesLoading = false;
        }
      },
      setTab: function (tab) {
        if (this.activeTab === tab) {
          if (tab === 'overview') this.selectedService = '';
          return;
        }
        this.selectedService = '';
        this.activeTab = tab;
      },
      onTabChanged: function (tab) {
        if (tab === 'overview') return;
        this.ensureMetricForTab(tab);
      },
      selectKpi: function (kpi) {
        const metric = this.metricFrom(kpi, kpi.layer);
        if (!metric.check_id || !metric.metric_key) return;
        const target = metric.layer || 'application';
        const changed = this.activeTab !== target;
        if (changed) {
          this.selectedService = '';
          this.activeTab = target;
        }
        this.selectedMetric = metric;
        this.series = null;
        this.seriesError = '';
        if (!changed) this.loadSeries();
        this.$nextTick(function () {
          const panel = this.$refs.metricPanel;
          if (panel && typeof panel.scrollIntoView === 'function') panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      },
      openService: function (service) {
        const target = service.layer || 'application';
        if (this.activeTab === target && this.selectedService === service.name) {
          this.selectedService = '';
          return;
        }
        if (this.activeTab !== target) this.activeTab = target;
        this.selectedService = service.name;
        this.$nextTick(function () {
          const panel = this.$refs.checksPanel;
          if (panel && typeof panel.scrollIntoView === 'function') panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      },
      clearService: function () { this.selectedService = ''; },
      onMetricChange: function (event) {
        const raw = event.target && event.target.value;
        if (!raw) return;
        const index = raw.indexOf('::');
        if (index < 0) return;
        const checkId = raw.slice(0, index);
        const metricKey = raw.slice(index + 2);
        const item = this.catalog.find(function (entry) {
          return entry.check_id === checkId && entry.metric_key === metricKey;
        });
        if (!item) return;
        this.selectedMetric = this.metricFrom(item, item.layer);
        this.series = null;
        this.seriesError = '';
        this.loadSeries();
      },
      isKpiActive: function (kpi) {
        return Boolean(this.selectedMetric && this.selectedMetric.check_id === kpi.check_id && this.selectedMetric.metric_key === kpi.key);
      }
    },
    mounted: function () {
      this.load();
      this._pollTimer = window.setInterval(function () {
        if (this._unmounted || document.hidden) return;
        this.load();
      }.bind(this), POLL_MS);
    },
    beforeUnmount: function () {
      this._unmounted = true;
      if (this._pollTimer) window.clearInterval(this._pollTimer);
      this._seriesSeq = (this._seriesSeq || 0) + 1;
    },
    template: `<section class="monitoring">
      <div class="monitor-head">
        <div>
          <div class="monitor-title">三层监控总览</div>
          <div class="monitor-sub">服务器层 · 应用层 · 业务层 <span v-if="overview && overview.generated_at">· 数据生成于 {{ fmtTime(overview.generated_at) }}</span></div>
        </div>
        <div class="monitor-toolbar">
          <span class="refresh-note" v-if="lastLoaded">最近刷新 {{ fmtTime(lastLoaded) }} · 每 60 秒自动更新</span>
          <button class="secondary" type="button" @click="reload" :disabled="loading">{{ loading ? '刷新中…' : '刷新数据' }}</button>
        </div>
      </div>

      <div class="monitor-tabs" role="tablist" aria-label="监控层级">
        <button v-for="tab in tabs" :key="tab.id" type="button" class="monitor-tab" :class="{ active: activeTab === tab.id }" role="tab" :aria-selected="activeTab === tab.id" @click="setTab(tab.id)">
          <span class="tab-icon" v-html="icon(tab.icon)"></span>
          <span>{{ tab.label }}</span>
          <span class="tab-count" v-if="overview && tab.count !== undefined">{{ tab.count }}</span>
        </button>
      </div>

      <div v-if="error && overview" class="error-block">
        <span>刷新失败：{{ error }}（当前显示上次加载的数据）</span>
        <button class="secondary" type="button" @click="reload">重试</button>
      </div>

      <div v-if="loading && !overview" class="loading-block">正在加载三层监控数据…</div>
      <div v-else-if="error && !overview" class="error-block">
        <span>无法加载监控数据：{{ error }}</span>
        <button class="secondary" type="button" @click="reload">重试</button>
      </div>

      <div v-else-if="overview" class="monitor-body">
        <template v-if="activeTab === 'overview'">
          <div class="layer-grid">
            <div class="layer-card overall">
              <div class="layer-icon" v-html="icon('dashboard')"></div>
              <div class="layer-info">
                <div class="layer-name">总体状态 <span :class="['status', statusClass(overallStatus)]">{{ statusLabel(overallStatus) }}</span></div>
                <div class="layer-desc" v-if="overview.last_inspection">最近巡检 {{ fmtTime(overview.last_inspection.finished_at || overview.last_inspection.started_at) }}</div>
                <div class="layer-desc" v-else>尚未执行巡检</div>
                <div class="layer-counts">
                  <span><strong>{{ overview.total || 0 }}</strong> 启用</span>
                  <span v-for="key in statusKeys" :key="key"><strong>{{ counts[key] || 0 }}</strong> {{ statusLabel(key) }}</span>
                  <span v-if="overview.disabled"><strong>{{ overview.disabled }}</strong> 已停用</span>
                </div>
              </div>
            </div>
            <div v-for="layer in layers" :key="layer.id" class="layer-card" :class="layer.id" role="button" tabindex="0" @click="setTab(layer.id)" @keydown.enter.prevent="setTab(layer.id)">
              <div class="layer-icon" v-html="icon(layer.id)"></div>
              <div class="layer-info">
                <div class="layer-name">{{ layer.label }} <span :class="['status', statusClass(layer.status)]">{{ statusLabel(layer.status) }}</span></div>
                <div class="layer-desc">{{ layer.description }}</div>
                <div class="layer-counts">
                  <span><strong>{{ layer.total || 0 }}</strong> 启用</span>
                  <span v-for="key in statusKeys" :key="key"><strong>{{ (layer.counts || {})[key] || 0 }}</strong> {{ statusLabel(key) }}</span>
                </div>
              </div>
            </div>
          </div>

          <section class="panel">
            <div class="panel-head">
              <h2>关键指标 KPI</h2>
              <span class="muted">点击卡片查看指标趋势 · 共 {{ kpis.length }} 项指标，总览展示 {{ overviewKpis.length }} 项</span>
            </div>
            <div v-if="overviewKpis.length" class="kpi-grid">
              <button v-for="kpi in overviewKpis" :key="kpi.id || (kpi.check_id + ':' + kpi.key)" type="button" class="kpi-card" :class="[statusClass(kpi.status), { active: isKpiActive(kpi) }]" @click="selectKpi(kpi)">
                <div class="kpi-head">
                  <span class="kpi-label" :title="kpi.label">{{ kpi.label }}</span>
                  <span :class="['status', statusClass(kpi.status)]">{{ statusLabel(kpi.status) }}</span>
                </div>
                <div class="kpi-value">{{ fmtNumber(kpi.value) }}<span class="kpi-unit" v-if="fmtUnit(kpi.unit)">{{ fmtUnit(kpi.unit) }}</span></div>
                <div class="kpi-meta">
                  <span class="kpi-check" :title="kpi.check_name + (kpi.service ? ' · ' + kpi.service : '')">{{ kpi.check_name }}</span>
                  <span class="tag" :class="'layer-' + kpi.layer" v-if="kpi.layer">{{ layerLabel(kpi.layer) }}</span>
                </div>
                <div class="kpi-observed" :title="'观察时间：' + fmtTime(kpi.observed_at)">观察于 {{ fmtShortTime(kpi.observed_at) }}</div>
              </button>
            </div>
            <div v-else class="empty">暂无 KPI 指标。完成一次巡检后，数值指标会自动出现在这里。</div>
          </section>

          <div class="chart-grid">
            <div class="panel chart-card">
              <div class="panel-head"><h2>状态分布</h2><span class="muted">仅启用检查项</span></div>
              <StatusDonut :counts="counts" :total="overview.total || 0" center-label="启用检查项"></StatusDonut>
            </div>
            <div class="panel chart-card wide">
              <div class="panel-head"><h2>近 30 天巡检趋势</h2><span class="muted">每日结果状态计数</span></div>
              <TrendChart :rows="overview.trend || []" :days="30"></TrendChart>
            </div>
          </div>

          <section class="panel">
            <div class="panel-head">
              <h2>服务健康</h2>
              <span class="muted">{{ services.length }} 个服务 · 点击卡片进入对应层级</span>
            </div>
            <div v-if="services.length" class="service-grid">
              <div v-for="svc in services" :key="svc.layer + ':' + svc.name" class="service-card" :class="svc.status" role="button" tabindex="0" @click="openService(svc)" @keydown.enter.prevent="openService(svc)">
                <div class="service-name"><span class="service-dot"></span><span>{{ svc.name }}</span></div>
                <div class="service-counts">
                  <span class="tag" :class="'layer-' + svc.layer">{{ svc.layer_label || layerLabel(svc.layer) }}</span>
                  <span :class="['status', statusClass(svc.status)]">{{ statusLabel(svc.status) }}</span>
                </div>
                <div class="service-counts">
                  <span>{{ svc.total }} 项</span>
                  <span v-for="key in statusKeys" :key="key" v-if="(svc.counts || {})[key]">{{ statusLabel(key) }} {{ svc.counts[key] }}</span>
                </div>
              </div>
            </div>
            <div v-else class="empty">暂无启用的服务</div>
          </section>

          <div class="grid-2">
            <section class="panel">
              <div class="panel-head"><h2>当前异常</h2><span class="tag">{{ (overview.open_incidents || []).length }} 项</span></div>
              <IncidentTable :items="overview.open_incidents || []"></IncidentTable>
            </section>
            <section class="panel">
              <div class="panel-head"><h2>最近恢复</h2><span class="muted">最近 20 条</span></div>
              <IncidentTable :items="overview.recovered_incidents || []"></IncidentTable>
            </section>
          </div>
        </template>

        <template v-else-if="activeLayer">
          <div class="layer-hero" :class="activeLayer.id">
            <div>
              <h2><span class="layer-icon" v-html="icon(activeLayer.id)"></span>{{ activeLayer.label }} <span :class="['status', statusClass(activeLayer.status)]">{{ statusLabel(activeLayer.status) }}</span></h2>
              <p>{{ activeLayer.description }}</p>
            </div>
            <div class="layer-hero-stats">
              <div class="hero-stat"><span>启用检查项</span><strong>{{ activeLayer.total || 0 }}</strong></div>
              <div class="hero-stat" v-for="key in statusKeys" :key="key"><span>{{ statusLabel(key) }}</span><strong :style="{ color: key === 'OK' ? 'var(--ok)' : key === 'WARNING' ? 'var(--warning)' : key === 'CRITICAL' ? 'var(--critical)' : 'var(--unknown)' }">{{ (activeLayer.counts || {})[key] || 0 }}</strong></div>
            </div>
          </div>

          <section class="panel">
            <div class="panel-head">
              <h2>{{ activeLayer.label }}关键指标</h2>
              <span class="muted">{{ activeKpis.length }} 项 KPI · 点击卡片查看趋势</span>
            </div>
            <div v-if="activeKpis.length" class="kpi-grid">
              <button v-for="kpi in activeKpis" :key="kpi.id || (kpi.check_id + ':' + kpi.key)" type="button" class="kpi-card" :class="[statusClass(kpi.status), { active: isKpiActive(kpi) }]" @click="selectKpi(kpi)">
                <div class="kpi-head">
                  <span class="kpi-label" :title="kpi.label">{{ kpi.label }}</span>
                  <span :class="['status', statusClass(kpi.status)]">{{ statusLabel(kpi.status) }}</span>
                </div>
                <div class="kpi-value">{{ fmtNumber(kpi.value) }}<span class="kpi-unit" v-if="fmtUnit(kpi.unit)">{{ fmtUnit(kpi.unit) }}</span></div>
                <div class="kpi-meta">
                  <span class="kpi-check" :title="kpi.check_name + (kpi.service ? ' · ' + kpi.service : '')">{{ kpi.check_name }}</span>
                  <span class="kpi-time" :title="fmtTime(kpi.observed_at)">{{ fmtShortTime(kpi.observed_at) }}</span>
                </div>
              </button>
            </div>
            <div v-else class="empty">该层级暂无 KPI 指标。完成一次巡检后，数值指标会自动汇总到这里。</div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <h2>{{ activeLayer.label }}服务健康</h2>
              <span class="muted">{{ activeServices.length }} 个服务</span>
            </div>
            <div v-if="activeServices.length" class="service-grid">
              <div v-for="svc in activeServices" :key="svc.name" class="service-card" :class="[svc.status, { active: selectedService === svc.name }]" role="button" tabindex="0" @click="openService(svc)" @keydown.enter.prevent="openService(svc)">
                <div class="service-name"><span class="service-dot"></span><span>{{ svc.name }}</span></div>
                <div class="service-counts">
                  <span :class="['status', statusClass(svc.status)]">{{ statusLabel(svc.status) }}</span>
                  <span>{{ svc.total }} 项</span>
                </div>
                <div class="service-counts">
                  <span v-for="key in statusKeys" :key="key" v-if="(svc.counts || {})[key]">{{ statusLabel(key) }} {{ svc.counts[key] }}</span>
                </div>
              </div>
            </div>
            <div v-else class="empty">该层级暂无启用的服务</div>
          </section>

          <section class="panel" ref="checksPanel">
            <div class="panel-head">
              <h2>检查项状态</h2>
              <div class="filters">
                <span v-if="selectedService" class="tag">服务：{{ selectedService }}</span>
                <button v-if="selectedService" type="button" class="secondary" @click="clearService">显示全部</button>
                <span class="muted" v-else>{{ layerChecks.length }} 项</span>
              </div>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>状态</th><th>检查项</th><th>服务</th><th>类型</th><th>最近检查</th><th>响应</th><th>摘要</th></tr></thead>
                <tbody>
                  <tr v-if="!layerChecks.length"><td colspan="7" class="muted">没有匹配的检查项</td></tr>
                  <tr v-for="item in layerChecks" :key="item.check_id" :class="{ disabled: item.enabled === false }">
                    <td><span :class="['status', itemStatusClass(item)]">{{ itemStatusLabel(item) }}</span></td>
                    <td>
                      <strong>{{ item.name }}</strong>
                      <div class="subtle"><code>{{ item.check_id }}</code></div>
                      <div class="subtle" v-if="item.description">{{ item.description }}</div>
                    </td>
                    <td>{{ item.service || '—' }}</td>
                    <td>{{ item.type }}</td>
                    <td>{{ fmtTime(item.last_checked_at) }}</td>
                    <td>{{ fmtLatency(item.latency_ms) }}</td>
                    <td class="message">{{ item.message }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section class="metric-panel" ref="metricPanel">
            <div class="monitor-section-title">
              <div>
                <h2>指标趋势</h2>
                <div class="subtle" v-if="selectedMetric">{{ selectedCheckName }}<span v-if="selectedServiceLabel"> · {{ selectedServiceLabel }}</span> · {{ selectedMetric.label }}</div>
              </div>
              <span class="tag" v-if="selectedMetric">{{ layerLabel(selectedMetric.layer) }}</span>
            </div>
            <div v-if="catalog.length" class="metric-controls">
              <label>选择指标
                <select class="select" :value="selectedValue" @change="onMetricChange" :disabled="seriesLoading">
                  <option value="" disabled>请选择指标</option>
                  <optgroup v-for="group in metricGroups" :key="group.check_id" :label="group.label">
                    <option v-for="metric in group.metrics" :key="metric.check_id + '::' + metric.metric_key" :value="metric.check_id + '::' + metric.metric_key">{{ metric.label }}（当前 {{ fmtValue(metric.latest, metric.unit) }}）</option>
                  </optgroup>
                </select>
              </label>
              <div>
                <div class="subtle">时间范围</div>
                <div class="hours-group" role="group" aria-label="时间范围">
                  <button v-for="option in hourOptions" :key="option.value" type="button" class="hours-btn" :class="{ active: hours === option.value }" @click="hours = option.value">{{ option.label }}</button>
                </div>
              </div>
            </div>

            <div v-if="seriesError" class="error-block">
              <span>加载趋势失败：{{ seriesError }}</span>
              <button class="secondary" type="button" @click="loadSeries">重试</button>
            </div>
            <div v-else-if="seriesLoading" class="loading-block">正在加载指标趋势…</div>
            <template v-else-if="series && series.summary">
              <div class="series-summary">
                <span>最新 <strong>{{ fmtValue(series.summary.latest, seriesUnit) }}</strong></span>
                <span>最小 <strong>{{ fmtValue(series.summary.min, seriesUnit) }}</strong></span>
                <span>最大 <strong>{{ fmtValue(series.summary.max, seriesUnit) }}</strong></span>
                <span>平均 <strong>{{ fmtValue(series.summary.avg, seriesUnit) }}</strong></span>
                <span>样本 <strong>{{ series.summary.count }}</strong></span>
                <span>最近 {{ fmtTime((series.items || []).length ? series.items[series.items.length - 1].observed_at : null) }}</span>
              </div>
              <LineChart :points="seriesPoints" :unit="seriesUnit" :color="seriesColor" :label="selectedMetric ? selectedMetric.label : ''"></LineChart>
            </template>
            <div v-else class="empty">请选择一个指标并等待巡检样本写入。</div>
            <p class="hint" v-if="selectedMetric && !seriesLoading && series && !(series.items || []).length">所选时间范围内暂无样本。可切换更长时间范围，或点击右上角“立即巡检”写入新样本。</p>
          </section>
        </template>
      </div>
    </section>`
  };

  window.MonitoringView = MonitoringView;
})();
