window.SleevesView = {
  props: ["rows", "tickets", "contentions"],
  emits: ["refresh"],
  computed: {
    openBySleeve() {
      const m = {};
      for (const t of this.tickets || []) {
        if (t.status === "open" || t.status === "partial") {
          m[t.sleeve_id] = (m[t.sleeve_id] || 0) + 1;
        }
      }
      return m;
    },
    contentionBySleeve() {
      const m = {};
      for (const c of this.contentions || []) {
        m[c.sleeve_id] = (m[c.sleeve_id] || 0) + 1;
      }
      return m;
    }
  },
  template: `
  <div class="panel">
    <h3>策略纸面簿</h3>
    <table>
      <thead><tr><th>编码</th><th>名称</th><th>负责人</th><th>权益</th><th>敞口上限</th><th>未完成正式委托</th><th>同簿同标争用痕</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-for="r in rows" :key="r.id">
          <td>{{ r.code }}</td><td>{{ r.title }}</td><td>{{ r.owner }}</td>
          <td>{{ r.base_equity }}</td><td>{{ r.max_gross_exposure }}</td>
          <td>{{ openBySleeve[r.id] || 0 }}</td>
          <td>
            <span class="tag" :class="(contentionBySleeve[r.id] || 0) > 0 ? 'warn' : 'ok'">
              {{ contentionBySleeve[r.id] || 0 }}
            </span>
          </td>
          <td><span class="tag" :class="r.status==='active'?'ok':(r.status==='frozen'?'warn':'')">{{ r.status }}</span></td>
        </tr>
      </tbody>
    </table>
    <p class="meta">未完成正式委托按全标的合计；争用痕为同簿同标互斥拒写留档，败方不产生正式委托。</p>
  </div>`
};
