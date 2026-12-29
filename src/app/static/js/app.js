/* Personal System Inspector 2.0 — root Vue application.
 * Loaded after vue.global.prod.js, charts.js, ai-access.js and monitoring.js.
 */
(function () {
  'use strict';

  const C = window.InspectorCharts;
  const { createApp } = Vue;
  const PAGE_SIZE = 60;

  const CATEGORY_LABELS = {
    host: '主机', service: '服务和接口', docker: 'Docker', database: '数据库',
    log: '日志', jenkins: 'Jenkins 和定时任务', business: '业务指标'
  };
  const CATEGORY_ORDER = ['host', 'service', 'docker', 'database', 'log', 'jenkins', 'business'];
  const LAYER_LABELS = { server: '服务器层', application: '应用层', business: '业务层' };
  const LIMIT_FIELDS = [
    { key: 'timeout_seconds', label: '检查超时（秒）', step: '0.5' },
    { key: 'failure_threshold', label: '连续失败阈值', step: '1' },
    { key: 'warning_response_ms', label: '响应时间预警（毫秒）', step: '100' },
    { key: 'tls_warning_days', label: 'TLS 预警天数', step: '1' },
    { key: 'tls_critical_days', label: 'TLS 严重天数', step: '1' },
    { key: 'disk_warning_percent', label: '磁盘预警（%）', step: '1' },
    { key: 'disk_critical_percent', label: '磁盘严重（%）', step: '1' },
    { key: 'inode_warning_percent', label: 'Inode 预警（%）', step: '1' },
    { key: 'max_log_bytes', label: '日志最大读取（字节）', step: '1024' }
  ];

  const TrendChart = C.TrendChart;

  const CheckTable = {
    name: 'CheckTable',
    props: { items: { type: Array, default: function () { return []; } } },
    methods: {
      fmtTime: C.fmtTime,
      fmtLatency: C.fmtLatency,
      statusClass: C.statusClass,
      statusLabel: function (value) { return C.statusLabel(value); },
      categoryLabel: function (value) { return CATEGORY_LABELS[value] || value || '—'; }
    },
    template: `<table>
      <thead><tr><th>状态</th><th>名称</th><th>类别</th><th>类型</th><th>最近检查</th><th>响应</th><th>连续失败</th><th>摘要</th></tr></thead>
      <tbody>
        <tr v-if="!items.length"><td colspan="8" class="muted">暂无巡检项</td></tr>
        <tr v-for="item in items" :key="item.check_id" :class="{ disabled: item.enabled === false }">
          <td><span :class="['status', statusClass(item.enabled === false ? 'UNKNOWN' : item.status)]">{{ item.enabled === false ? '已停用' : statusLabel(item.status) }}</span></td>
          <td>
            <strong>{{ item.name }}</strong>
            <div class="subtle"><code>{{ item.check_id }}</code></div>
            <div class="subtle" v-if="item.description">{{ item.description }}</div>
          </td>
          <td>{{ categoryLabel(item.category) }}</td>
          <td>{{ item.type }}</td>
          <td>{{ fmtTime(item.last_checked_at) }}</td>
          <td>{{ fmtLatency(item.latency_ms) }}</td>
          <td>{{ item.consecutive_failures || 0 }}</td>
          <td class="message">{{ item.message }}</td>
        </tr>
      </tbody>
    </table>`
  };

  const MonitoringComponent = window.MonitoringView || {
    name: 'MonitoringView',
    props: ['refreshTick'],
    template: '<div class="error-block">监控总览组件未加载，请刷新页面或检查静态资源。</div>'
  };
  const AiAccessComponent = (typeof AiAccess !== 'undefined' && AiAccess)
    ? AiAccess
    : (window.AiAccess || {
      name: 'AiAccess',
      template: '<section class="panel"><div class="empty">AI 接入组件未加载，请刷新页面或检查静态资源。</div></section>'
    });

  createApp({
    components: {
      MonitoringView: MonitoringComponent,
      AiAccess: AiAccessComponent,
      TrendChart: TrendChart,
      CheckTable: CheckTable
    },
    data: function () {
      const bootstrap = window.INSPECTOR_BOOTSTRAP || {};
      return {
        bootstrap: bootstrap,
        pagesCatalog: bootstrap.pages_catalog || [],
        view: 'dashboard',
        sidebarOpen: false,
        expanded: { 'inspection-group': true, 'config-group': true },
        summary: { counts: {}, states: [], categories: [], open_incidents: [], recovered_incidents: [] },
        inspection: { schedule: {}, limits: {}, jobs: [] },
        scheduleForm: {
          enabled: true, mode: 'interval', interval_minutes: 15, times: ['09:00'],
          window_start: '00:00', window_end: '23:59', daily_report_enabled: true,
          daily_report_time: '09:00', run_on_startup: true
        },
        limitsForm: {},
        timesText: '09:00',
        scheduleDirty: false,
        limitsDirty: false,
        history: [],
        tasks: { scheduled: [], history: [] },
        config: {},
        users: [],
        running: false,
        loading: false,
        savingSchedule: false,
        savingLimits: false,
        checkSearch: '',
        checkCategoryFilter: '',
        trendDays: 30,
        monitoringRefresh: 0,
        toast: '',
        toastError: false,
        limitFields: LIMIT_FIELDS,
        categoryViews: {
          hosts: 'host', services: 'service', docker: 'docker',
          databases: 'database', logs: 'log', jenkins: 'jenkins'
        },
        allNav: [
          { id: 'dashboard', label: '监控总览', icon: 'dashboard' },
          {
            id: 'inspection-group', label: '巡检管理', icon: 'inspection', page: 'inspection',
            children: [
              { id: 'hosts', label: '主机', icon: 'hosts' },
              { id: 'services', label: '服务和接口', icon: 'services' },
              { id: 'docker', label: 'Docker', icon: 'docker' },
              { id: 'databases', label: '数据库', icon: 'databases' },
              { id: 'logs', label: '日志', icon: 'logs' },
              { id: 'jenkins', label: 'Jenkins 和定时任务', icon: 'jenkins' }
            ]
          },
          { id: 'history', label: '历史记录', icon: 'history' },
          { id: 'tasks', label: '任务中心', icon: 'tasks' },
          {
            id: 'config-group', label: '系统配置', icon: 'config', page: 'config',
            children: [{ id: 'ai', label: 'AI 接入', icon: 'ai' }]
          },
          { id: 'users', label: '权限管理', icon: 'users' }
        ]
      };
    },
    computed: {
      isAdmin: function () { return this.bootstrap.user && this.bootstrap.user.role === 'admin'; },
      roleLabel: function () { return this.isAdmin ? '管理员' : '普通用户'; },
      navigation: function () {
        return this.allNav.map(function (item) {
          if (item.children) {
            const children = item.children.filter(function (child) { return this.allowed(child.id); }, this);
            if (!this.allowed(item.page) && !children.length) return null;
            return Object.assign({}, item, { children: children });
          }
          return this.allowed(item.id) ? item : null;
        }, this).filter(Boolean);
      },
      flatNavigation: function () {
        const result = [];
        this.navigation.forEach(function (item) {
          if (item.children) {
            result.push({ id: item.page, label: item.label });
            item.children.forEach(function (child) { result.push(child); });
          } else {
            result.push(item);
          }
        });
        return result;
      },
      currentTitle: function () {
        const found = this.flatNavigation.find(function (item) { return item.id === this.view; }, this);
        return found ? found.label : '监控总览';
      },
      categoryStates: function () {
        const category = this.categoryViews[this.view];
        if (!category) return [];
        return (this.summary.states || []).filter(function (item) { return item.category === category; });
      },
      categoryEnabledCount: function () {
        return this.categoryStates.filter(function (item) { return item.enabled !== false; }).length;
      },
      filteredInspectionChecks: function () {
        const keyword = this.checkSearch.trim().toLowerCase();
        return (this.summary.states || []).filter(function (item) {
          if (this.checkCategoryFilter && item.category !== this.checkCategoryFilter) return false;
          if (!keyword) return true;
          return String(item.name || '').toLowerCase().includes(keyword) || String(item.check_id || '').toLowerCase().includes(keyword);
        }, this);
      },
      lastInspectionText: function () {
        const last = this.summary.last_inspection;
        if (!last) return '尚无';
        return C.fmtTime(last.finished_at || last.started_at);
      }
    },
    methods: {
      icon: function (name) { return C.icon(name); },
      statusClass: function (value) { return C.statusClass(value); },
      statusLabel: function (value) { return C.statusLabel(value); },
      formatTime: function (value) { return C.fmtTime(value); },
      latency: function (value) { return C.fmtLatency(value); },
      categoryLabel: function (value) { return CATEGORY_LABELS[value] || value || '—'; },
      layerLabel: function (value) { return LAYER_LABELS[value] || value || '—'; },
      allowed: function (id) {
        if (this.isAdmin) return true;
        const pages = this.bootstrap.pages || [];
        return pages.includes('*') || pages.includes(id);
      },
      select: function (id) {
        const ai = this.$refs.aiAccess;
        if (ai && ai.secret) {
          this.notify('请先保存并关闭一次性密钥窗口', true);
          return;
        }
        this.view = id;
        this.sidebarOpen = false;
        try { window.history.replaceState(null, '', '#' + id); } catch (error) { /* ignore */ }
        if (typeof window.scrollTo === 'function') {
          try { window.scrollTo({ top: 0, behavior: 'smooth' }); } catch (error) { window.scrollTo(0, 0); }
        }
      },
      openGroup: function (item) {
        if (this.allowed(item.page)) this.select(item.page);
        else if (item.children.length) this.select(item.children[0].id);
        this.expanded[item.id] = true;
      },
      toggleGroup: function (item) {
        this.expanded[item.id] = !this.expanded[item.id];
      },
      notify: function (message, error) {
        this.toast = message;
        this.toastError = Boolean(error);
        window.clearTimeout(this._toastTimer);
        this._toastTimer = window.setTimeout(function () { this.toast = ''; }.bind(this), 4000);
      },
      async parseError(response) {
        let text = '';
        try { text = await response.text(); } catch (error) { text = ''; }
        let data = null;
        try { data = text ? JSON.parse(text) : null; } catch (error) { data = null; }
        if (data) {
          if (data.error && typeof data.error.message === 'string') return data.error.message;
          if (typeof data.detail === 'string') return data.detail;
          if (Array.isArray(data.detail)) {
            return data.detail.map(function (entry) {
              if (entry && typeof entry.msg === 'string') return entry.msg;
              return '参数错误';
            }).join('；');
          }
          if (typeof data.message === 'string') return data.message;
        }
        return text || ('请求失败（' + response.status + '）');
      },
      async json(url, options) {
        let response;
        try {
          response = await fetch(url, Object.assign({ cache: 'no-store', credentials: 'same-origin' }, options || {}));
        } catch (error) {
          throw new Error('无法连接服务，请检查网络后重试');
        }
        if (response.status === 401) {
          window.location.assign('/login');
          const authError = new Error('登录已过期，请重新登录');
          authError.isAuth = true;
          throw authError;
        }
        if (!response.ok) throw new Error(await this.parseError(response));
        if (response.status === 204) return null;
        return response.json();
      },
      async put(url, payload) {
        return this.json(url, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      },
      syncForms: function (force) {
        if (force || !this.scheduleDirty) {
          const schedule = this.inspection.schedule || {};
          this.scheduleForm = Object.assign({}, schedule, { times: Array.isArray(schedule.times) ? schedule.times.slice() : [] });
          this.timesText = (this.scheduleForm.times || []).join(', ');
          this.scheduleDirty = false;
        }
        if (force || !this.limitsDirty) {
          this.limitsForm = Object.assign({}, this.inspection.limits || {});
          this.limitsDirty = false;
        }
      },
      async loadAll(full) {
        if (this.loading) return;
        this.loading = true;
        try {
          const canSummary = this.allowed('dashboard') || this.allowed('inspection') || Object.keys(this.categoryViews).some(function (id) { return this.allowed(id); }, this);
          const canInspection = this.allowed('inspection');
          const [summary, history, tasks, inspection] = await Promise.all([
            canSummary ? this.json('/api/summary') : Promise.resolve({ counts: {}, states: [], categories: [] }),
            this.allowed('history') ? this.json('/api/history?days=30') : Promise.resolve([]),
            this.allowed('tasks') ? this.json('/api/tasks') : Promise.resolve({ scheduled: [], history: [] }),
            canInspection ? this.json('/api/inspection') : Promise.resolve({ schedule: {}, limits: {}, jobs: [] })
          ]);
          this.summary = summary || { counts: {}, states: [], categories: [] };
          this.history = Array.isArray(history) ? history : [];
          this.tasks = tasks || { scheduled: [], history: [] };
          this.inspection = inspection || { schedule: {}, limits: {}, jobs: [] };
          this.syncForms(Boolean(full));
          if (this.isAdmin) {
            const [config, users] = await Promise.all([this.json('/api/config'), this.json('/api/users')]);
            this.config = config || {};
            this.users = Array.isArray(users) ? users : [];
          }
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '加载失败', true);
        } finally {
          this.loading = false;
        }
      },
      async refreshAll() {
        if (this.loading || this.running) return;
        this.monitoringRefresh += 1;
        await this.loadAll(false);
      },
      async runInspection() {
        if (this.running) return;
        this.running = true;
        try {
          const result = await this.json('/api/run', { method: 'POST' });
          this.notify(result && result.status === 'SKIPPED' ? (result.message || '已有巡检正在执行') : '巡检完成');
          this.monitoringRefresh += 1;
          await this.loadAll(true);
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '巡检失败', true);
        } finally {
          this.running = false;
        }
      },
      async saveSchedule() {
        this.savingSchedule = true;
        try {
          const times = this.timesText.split(',').map(function (value) { return value.trim(); }).filter(Boolean);
          const payload = Object.assign({}, this.scheduleForm, { times: times });
          const result = await this.put('/api/inspection/schedule', payload);
          this.inspection.schedule = result.schedule;
          this.inspection.jobs = result.jobs || this.inspection.jobs;
          this.scheduleForm = Object.assign({}, result.schedule, { times: (result.schedule.times || []).slice() });
          this.timesText = (result.schedule.times || []).join(', ');
          this.scheduleDirty = false;
          if (this.allowed('tasks')) {
            try { this.tasks = await this.json('/api/tasks'); } catch (error) { /* keep prior jobs */ }
          }
          this.notify('巡检计划已保存并立即生效');
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '保存失败', true);
        } finally {
          this.savingSchedule = false;
        }
      },
      async saveLimits() {
        this.savingLimits = true;
        try {
          const result = await this.put('/api/inspection/limits', this.limitsForm);
          this.inspection.limits = result.limits;
          this.limitsForm = Object.assign({}, result.limits);
          this.limitsDirty = false;
          this.notify('巡检参数已保存');
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '保存失败', true);
        } finally {
          this.savingLimits = false;
        }
      },
      async toggleCheck(item, enabled) {
        try {
          await this.put('/api/inspection/checks/' + encodeURIComponent(item.check_id), { enabled: enabled });
          await this.loadAll(true);
          this.notify((enabled ? '已启用：' : '已停用：') + item.name);
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '操作失败', true);
          await this.loadAll(true);
        }
      },
      async bulkToggle(items, enabled) {
        if (!items.length) return;
        if (!enabled && !window.confirm('确认停用当前列表中的 ' + items.length + ' 个巡检项？停用后将不再执行巡检，也不会出现在异常统计中。')) return;
        try {
          await this.put('/api/inspection/checks', { ids: items.map(function (item) { return item.check_id; }), enabled: enabled });
          await this.loadAll(true);
          this.notify('已批量' + (enabled ? '启用' : '停用') + ' ' + items.length + ' 个巡检项');
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '批量操作失败', true);
        }
      },
      async updateUserPage(user, pageId, checked) {
        const pages = new Set((user.pages || []).filter(function (value) { return value !== '*'; }));
        if (checked) pages.add(pageId); else pages.delete(pageId);
        try {
          const result = await this.put('/api/users/' + encodeURIComponent(user.username) + '/permissions', { pages: Array.from(pages) });
          user.pages = result.pages;
          this.notify('已更新 ' + user.username + ' 的页面权限');
        } catch (error) {
          if (!error || !error.isAuth) this.notify((error && error.message) || '更新权限失败', true);
          await this.loadAll(true);
        }
      }
    },
    mounted: function () {
      const requested = window.location.hash.slice(1);
      if (this.flatNavigation.some(function (item) { return item.id === requested; })) this.view = requested;
      else if (!this.allowed(this.view) && this.flatNavigation.length) this.view = this.flatNavigation[0].id;
      this.loadAll(true);
      this._pollTimer = window.setInterval(function () {
        if (this._unmounted || this.loading || this.running || document.hidden) return;
        this.loadAll(false);
      }.bind(this), PAGE_SIZE * 1000);
      this._onKeydown = function (event) {
        if (event.key === 'Escape' && this.sidebarOpen) this.sidebarOpen = false;
      }.bind(this);
      window.addEventListener('keydown', this._onKeydown);
    },
    beforeUnmount: function () {
      this._unmounted = true;
      if (this._pollTimer) window.clearInterval(this._pollTimer);
      window.clearTimeout(this._toastTimer);
      if (this._onKeydown) window.removeEventListener('keydown', this._onKeydown);
    },
    template: `<div class="layout">
      <div v-if="sidebarOpen" class="sidebar-backdrop" @click="sidebarOpen = false"></div>
      <aside class="sidebar" :class="{ open: sidebarOpen }">
        <div class="brand"><span>{{ bootstrap.app_name || '统一监控中心' }}</span><small>INSPECTOR · 三层监控</small></div>
        <nav class="nav" aria-label="主导航">
          <template v-for="item in navigation" :key="item.id">
            <button v-if="!item.children" type="button" :class="{ active: view === item.id }" @click="select(item.id)">
              <span class="nav-icon" v-html="icon(item.icon)"></span><span class="nav-label">{{ item.label }}</span>
            </button>
            <div v-else class="nav-group">
              <button type="button" class="nav-group-title" :class="{ active: view === item.page || item.children.some(c => view === c.id) }" @click="openGroup(item)">
                <span class="nav-icon" v-html="icon(item.icon)"></span><span class="nav-label">{{ item.label }}</span>
                <span class="chevron" role="button" aria-label="展开或收起" @click.stop="toggleGroup(item)">{{ expanded[item.id] ? '▾' : '▸' }}</span>
              </button>
              <div v-show="expanded[item.id]" class="nav-children">
                <button v-for="child in item.children" :key="child.id" type="button" :class="{ active: view === child.id }" @click="select(child.id)">
                  <span class="nav-icon" v-html="icon(child.icon)"></span><span class="nav-label">{{ child.label }}</span>
                </button>
              </div>
            </div>
          </template>
        </nav>
        <div class="account">
          <div class="account-user">{{ bootstrap.user.username }}</div>
          <div class="account-meta">角色：{{ roleLabel }} · 版本：v{{ bootstrap.version }}</div>
          <div class="account-actions">
            <form method="post" action="/logout"><button type="submit">退出登录</button></form>
          </div>
        </div>
      </aside>

      <main class="main">
        <header class="topbar">
          <div class="topbar-title">
            <button type="button" class="icon-btn menu-btn" aria-label="打开或关闭导航" @click="sidebarOpen = !sidebarOpen">☰</button>
            <div>
              <h1>{{ currentTitle }}</h1>
              <div class="muted">最近巡检：{{ lastInspectionText }}<span v-if="summary.last_inspection && summary.last_inspection.detail"> · {{ summary.last_inspection.detail }}</span></div>
            </div>
          </div>
          <div class="actions">
            <button type="button" class="secondary" @click="refreshAll" :disabled="loading || running">{{ loading ? '刷新中…' : '刷新' }}</button>
            <button v-if="isAdmin" type="button" class="primary" @click="runInspection" :disabled="running">{{ running ? '巡检中…' : '立即巡检' }}</button>
          </div>
        </header>

        <template v-if="!flatNavigation.length">
          <section class="panel"><div class="empty">当前账号尚未分配可访问的页面，请联系管理员在“权限管理”中授权。</div></section>
        </template>

        <template v-else-if="view === 'dashboard'">
          <MonitoringView :refresh-tick="monitoringRefresh"></MonitoringView>
        </template>

        <template v-else-if="view === 'inspection'">
          <section class="cards compact">
            <div class="card"><div class="muted">巡检项总数</div><div class="value">{{ summary.configured_total || 0 }}</div></div>
            <div class="card accent-ok"><div class="muted">已启用</div><div class="value ok">{{ summary.total || 0 }}</div></div>
            <div class="card"><div class="muted">已停用</div><div class="value muted-value">{{ summary.disabled || 0 }}</div></div>
            <div class="card" :class="'accent-' + statusClass(summary.overall_status).toLowerCase()"><div class="muted">当前异常</div><div class="value warn">{{ (summary.open_incidents || []).length }}</div></div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <h2>巡检计划</h2>
              <span class="muted">修改后立即生效，无需重启服务</span>
            </div>
            <div class="form-grid" @input="scheduleDirty = true" @change="scheduleDirty = true">
              <label class="switch-field"><input type="checkbox" v-model="scheduleForm.enabled" :disabled="!isAdmin"><span>启用定时巡检</span></label>
              <label>调度模式
                <select v-model="scheduleForm.mode" :disabled="!isAdmin">
                  <option value="interval">固定间隔</option>
                  <option value="cron">每日定时</option>
                </select>
              </label>
              <label v-if="scheduleForm.mode === 'interval'">巡检间隔（分钟）
                <input type="number" min="1" max="1440" v-model.number="scheduleForm.interval_minutes" :disabled="!isAdmin">
              </label>
              <label v-else>巡检时间点（逗号分隔）
                <input v-model="timesText" placeholder="08:00,12:00,18:00" :disabled="!isAdmin">
              </label>
              <label>时间窗口开始
                <input type="time" v-model="scheduleForm.window_start" :disabled="!isAdmin">
              </label>
              <label>时间窗口结束
                <input type="time" v-model="scheduleForm.window_end" :disabled="!isAdmin">
              </label>
              <label>每日报告时间
                <input type="time" v-model="scheduleForm.daily_report_time" :disabled="!isAdmin">
              </label>
              <label class="switch-field"><input type="checkbox" v-model="scheduleForm.daily_report_enabled" :disabled="!isAdmin"><span>启用每日报告</span></label>
              <label class="switch-field"><input type="checkbox" v-model="scheduleForm.run_on_startup" :disabled="!isAdmin"><span>启动时立即巡检</span></label>
            </div>
            <p class="hint">时间窗口支持跨天（如 22:00 - 06:00）。固定间隔模式下，只有落在窗口内的触发才会执行；每日定时模式同样受窗口约束。</p>
            <div class="form-actions" v-if="isAdmin">
              <button type="button" class="primary" @click="saveSchedule" :disabled="savingSchedule">{{ savingSchedule ? '保存中…' : '保存巡检计划' }}</button>
            </div>
            <div class="jobs">
              <div class="panel-head sub"><h3>当前调度任务</h3></div>
              <div class="table-wrap">
                <table>
                  <thead><tr><th>任务</th><th>下次执行</th><th>触发器</th></tr></thead>
                  <tbody>
                    <tr v-if="!(tasks.scheduled || []).length"><td colspan="3" class="muted">暂无调度任务</td></tr>
                    <tr v-for="job in tasks.scheduled" :key="job.id"><td>{{ job.name }}</td><td>{{ formatTime(job.next_run_time) }}</td><td class="message">{{ job.trigger }}</td></tr>
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head"><h2>巡检参数</h2><span class="muted">作为 checks.yaml 中未单独配置时的默认值</span></div>
            <div class="form-grid" @input="limitsDirty = true" @change="limitsDirty = true">
              <label v-for="field in limitFields" :key="field.key">{{ field.label }}
                <input type="number" :step="field.step" v-model.number="limitsForm[field.key]" :disabled="!isAdmin">
              </label>
            </div>
            <div class="form-actions" v-if="isAdmin">
              <button type="button" class="primary" @click="saveLimits" :disabled="savingLimits">{{ savingLimits ? '保存中…' : '保存巡检参数' }}</button>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <h2>巡检项开关</h2>
              <div class="filters">
                <input class="search" v-model="checkSearch" placeholder="搜索名称 / ID" aria-label="搜索巡检项">
                <select v-model="checkCategoryFilter" aria-label="按类别筛选">
                  <option value="">全部类别</option>
                  <option v-for="item in summary.categories || []" :key="item.id" :value="item.id">{{ item.label }}</option>
                </select>
              </div>
            </div>
            <div class="bulk-actions" v-if="isAdmin">
              <button type="button" class="secondary" @click="bulkToggle(filteredInspectionChecks, true)" :disabled="!filteredInspectionChecks.length">启用当前列表</button>
              <button type="button" class="secondary danger" @click="bulkToggle(filteredInspectionChecks, false)" :disabled="!filteredInspectionChecks.length">停用当前列表</button>
              <span class="muted">停用后保留历史数据，但不再执行巡检，也不会出现在异常与 KPI 统计中。</span>
            </div>
            <div class="check-list">
              <div v-for="item in filteredInspectionChecks" :key="item.check_id" :class="['check-row', { disabled: item.enabled === false }]">
                <label class="toggle" :title="isAdmin ? '启用 / 停用' : '仅管理员可修改'">
                  <input type="checkbox" :checked="item.enabled !== false" @change="toggleCheck(item, $event.target.checked)" :disabled="!isAdmin">
                  <span class="toggle-track"></span>
                </label>
                <div class="check-main">
                  <div class="check-title">
                    <strong>{{ item.name }}</strong>
                    <span class="tag">{{ categoryLabel(item.category) }}</span>
                    <span class="tag" v-if="item.layer" :class="'layer-' + item.layer">{{ layerLabel(item.layer) }}</span>
                    <code>{{ item.check_id }}</code>
                  </div>
                  <div class="check-meta">最近检查 {{ formatTime(item.last_checked_at) }} · 响应 {{ latency(item.latency_ms) }}</div>
                  <div class="check-message">{{ item.message }}</div>
                </div>
                <span :class="['status', item.enabled === false ? 'UNKNOWN' : statusClass(item.status)]">{{ item.enabled === false ? '已停用' : statusLabel(item.status) }}</span>
              </div>
              <div v-if="!filteredInspectionChecks.length" class="empty">没有匹配的巡检项</div>
            </div>
          </section>
        </template>

        <section v-else-if="categoryViews[view]" class="panel">
          <div class="panel-head">
            <h2>{{ currentTitle }}</h2>
            <span class="muted">启用 {{ categoryEnabledCount }} / {{ categoryStates.length }} 项</span>
          </div>
          <div class="table-wrap">
            <CheckTable :items="categoryStates"></CheckTable>
          </div>
        </section>

        <template v-else-if="view === 'history'">
          <section class="panel">
            <div class="panel-head"><h2>最近 30 天总体状态</h2><span class="muted">每天所有巡检结果的状态计数</span></div>
            <TrendChart :rows="history" :days="30"></TrendChart>
          </section>
          <section class="panel">
            <div class="panel-head"><h2>每日明细</h2><span class="muted">{{ history.length }} 天记录</span></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>日期</th><th>OK</th><th>WARNING</th><th>CRITICAL</th><th>UNKNOWN</th></tr></thead>
                <tbody>
                  <tr v-if="!history.length"><td colspan="5" class="muted">暂无历史记录</td></tr>
                  <tr v-for="row in history" :key="row.date"><td>{{ row.date }}</td><td>{{ row.OK || 0 }}</td><td>{{ row.WARNING || 0 }}</td><td>{{ row.CRITICAL || 0 }}</td><td>{{ row.UNKNOWN || 0 }}</td></tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <template v-else-if="view === 'tasks'">
          <section class="panel">
            <div class="panel-head"><h2>调度计划</h2><span class="muted">{{ (tasks.scheduled || []).length }} 个任务</span></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>任务</th><th>下次执行</th><th>触发器</th></tr></thead>
                <tbody>
                  <tr v-if="!(tasks.scheduled || []).length"><td colspan="3" class="muted">暂无调度任务</td></tr>
                  <tr v-for="job in tasks.scheduled" :key="job.id"><td>{{ job.name }}</td><td>{{ formatTime(job.next_run_time) }}</td><td class="message">{{ job.trigger }}</td></tr>
                </tbody>
              </table>
            </div>
            <h2 class="section-title">执行历史</h2>
            <div class="table-wrap">
              <table>
                <thead><tr><th>任务</th><th>状态</th><th>开始</th><th>结束</th><th>结果</th></tr></thead>
                <tbody>
                  <tr v-if="!(tasks.history || []).length"><td colspan="5" class="muted">暂无执行记录</td></tr>
                  <tr v-for="task in tasks.history" :key="task.id">
                    <td>{{ task.name }}</td>
                    <td><span :class="['status', task.status === 'SUCCESS' ? 'OK' : task.status === 'FAILED' ? 'CRITICAL' : 'UNKNOWN']">{{ task.status }}</span></td>
                    <td>{{ formatTime(task.started_at) }}</td>
                    <td>{{ formatTime(task.finished_at) }}</td>
                    <td class="message">{{ task.detail }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>

        <AiAccess v-else-if="view === 'ai'" ref="aiAccess"></AiAccess>

        <section v-else-if="view === 'config'" class="panel">
          <div class="panel-head"><h2>系统配置</h2><span class="muted">敏感字段已脱敏</span></div>
          <p class="muted">包含 config/app.json、checks.yaml 默认值以及数据库中保存的巡检管理配置。</p>
          <div v-if="!isAdmin" class="empty">仅管理员可查看完整系统配置。</div>
          <pre v-else>{{ JSON.stringify(config, null, 2) }}</pre>
        </section>

        <section v-else-if="view === 'users'" class="panel">
          <div class="panel-head"><h2>权限管理</h2><span class="muted">{{ users.length }} 个账号</span></div>
          <p class="muted">用户账号来自 data/password.txt；管理员固定拥有全部页面。普通用户可访问的页面可在此维护。</p>
          <div v-if="!isAdmin" class="empty">仅管理员可维护用户权限。</div>
          <div v-else class="table-wrap">
            <table>
              <thead><tr><th>用户名</th><th>角色</th><th>可访问页面</th></tr></thead>
              <tbody>
                <tr v-if="!users.length"><td colspan="3" class="muted">暂无用户</td></tr>
                <tr v-for="user in users" :key="user.username">
                  <td>{{ user.username }}</td>
                  <td>{{ user.role === 'admin' ? '管理员' : '普通用户' }}</td>
                  <td>
                    <span v-if="user.role === 'admin'" class="muted">全部页面</span>
                    <div v-else class="permission-grid">
                      <label v-for="page in pagesCatalog" :key="page.id">
                        <input type="checkbox" :checked="(user.pages || []).includes(page.id)" @change="updateUserPage(user, page.id, $event.target.checked)">
                        {{ page.label }}
                      </label>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section v-else class="panel">
          <div class="empty">未找到页面“{{ currentTitle }}”，请从左侧导航选择。</div>
        </section>
      </main>

      <div v-if="toast" :class="['toast', { error: toastError }]" role="status" @click="toast = ''">{{ toast }}</div>
    </div>`
  }).mount('#app');
})();
