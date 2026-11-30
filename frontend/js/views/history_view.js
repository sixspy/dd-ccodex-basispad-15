window.HistoryView = {
  props: ["events"],
  methods: {
    kindText(k) {
      return {
        ticket: "正式委托",
        fill: "成交",
        funding: "费率计提",
        settle: "结算批次",
        liq: "强平队列",
        ticket_contention: "同簿同标争用痕",
      }[k] || k;
    },
    kindClass(k) {
      return k === "ticket_contention" ? "warn" : "";
    },
    fmtTime(ts) {
      return ts ? new Date(ts * 1000).toLocaleString() : "";
    }
  },
  template: `
  <div class="panel">
    <h3>业务时间线</h3>
    <table>
      <thead><tr><th>类型</th><th>编码</th><th>状态/锁键</th><th>时间</th></tr></thead>
      <tbody>
        <tr v-for="(r,i) in events" :key="i">
          <td><span class="tag" :class="kindClass(r.kind)">{{ kindText(r.kind) }}</span></td>
          <td>{{ r.code }}</td><td>{{ r.status }}</td>
          <td>{{ fmtTime(r.created_at) }}</td>
        </tr>
      </tbody>
    </table>
    <p class="meta">争用痕单独成类：败方正式委托零增，仅记录锁键与请求编码，不计入正式委托口径。</p>
  </div>`
};
