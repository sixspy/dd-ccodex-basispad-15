window.TicketsView = {
  props: ["rows", "instruments", "sleeves", "contentions"],
  emits: ["refresh"],
  data() {
    return { form: { code: "", sleeve_id: "", instrument_id: "", side: "buy", order_type: "limit", price: "", qty: "", leverage: 5 }, err: "" };
  },
  methods: {
    async submit() {
      this.err = "";
      try {
        const body = {
          code: this.form.code,
          sleeve_id: Number(this.form.sleeve_id),
          instrument_id: Number(this.form.instrument_id),
          side: this.form.side,
          order_type: this.form.order_type,
          price: this.form.price === "" ? null : Number(this.form.price),
          qty: Number(this.form.qty),
          leverage: Number(this.form.leverage),
        };
        await BasisAPI.createTicket(body);
        this.$emit("refresh");
      } catch (e) {
        // 争用落败是正式 409，整笔拒写；此处只显式呈现，不伪造成交
        this.err = e.status === 409 && (e.message || "").includes("争用")
          ? `委托被互斥拒写（正式委托零增，已留争用痕）：${e.message}`
          : e.message;
      }
    },
    async cancel(id) {
      try { await BasisAPI.cancelTicket(id); this.$emit("refresh"); }
      catch (e) { this.err = e.message; }
    },
    async match(id) {
      try { await BasisAPI.match({ ticket_id: id }); this.$emit("refresh"); }
      catch (e) { this.err = e.message; }
    },
    sleeveCode(id) {
      const s = (this.sleeves || []).find((x) => x.id === id);
      return s ? s.code : id;
    },
    symbol(id) {
      const i = (this.instruments || []).find((x) => x.id === id);
      return i ? i.symbol : id;
    },
    fmtTime(ts) {
      return ts ? new Date(ts * 1000).toLocaleString() : "";
    }
  },
  template: `
  <div>
    <div class="panel">
      <h3>新建委托</h3>
      <p class="meta">同簿同标的新开委托互斥（锁键 sleeve_inst_open:簿:标的）：资源上已有 open/partial 正式委托时，
        新委托整笔拒写、正式委托零增，仅在下方争用痕留档。</p>
      <div class="form-grid">
        <div><label>编码</label><input v-model="form.code" /></div>
        <div><label>策略簿</label>
          <select v-model="form.sleeve_id"><option value="">选择</option>
            <option v-for="s in sleeves" :value="s.id">{{ s.code }}</option></select></div>
        <div><label>标的</label>
          <select v-model="form.instrument_id"><option value="">选择</option>
            <option v-for="i in instruments" :value="i.id">{{ i.symbol }}</option></select></div>
        <div><label>方向</label><select v-model="form.side"><option>buy</option><option>sell</option></select></div>
        <div><label>类型</label><select v-model="form.order_type"><option>limit</option><option>market</option></select></div>
        <div><label>价格</label><input v-model="form.price" /></div>
        <div><label>数量</label><input v-model="form.qty" /></div>
        <div><label>杠杆</label><input v-model="form.leverage" /></div>
      </div>
      <div class="row"><button class="btn" @click="submit">提交委托</button></div>
      <div class="err" v-if="err">{{ err }}</div>
    </div>
    <div class="panel">
      <h3>委托列表（仅正式委托；争用落败不会出现在此）</h3>
      <table>
        <thead><tr><th>编码</th><th>簿</th><th>标的</th><th>方向</th><th>价格</th><th>数量</th><th>已成</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.id">
            <td>{{ r.code }}</td><td>{{ sleeveCode(r.sleeve_id) }}</td><td>{{ symbol(r.instrument_id) }}</td>
            <td>{{ r.side }}</td><td>{{ r.price }}</td><td>{{ r.qty }}</td><td>{{ r.filled_qty }}</td>
            <td><span class="tag" :class="r.status==='open'||r.status==='partial'?'ok':''">{{ r.status }}</span></td>
            <td>
              <button class="btn secondary" v-if="r.status==='open'||r.status==='partial'" @click="match(r.id)">撮合</button>
              <button class="btn danger" v-if="r.status==='open'||r.status==='partial'" @click="cancel(r.id)">撤单</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>同簿同标争用痕（败方正式委托零增，仅留痕）</h3>
      <table>
        <thead><tr><th>时间</th><th>败方委托编码</th><th>锁键</th><th>簿</th><th>标的</th><th>胜方会话</th><th>败方会话</th><th>胜方正式委托ID</th></tr></thead>
        <tbody>
          <tr v-for="c in contentions" :key="c.id">
            <td>{{ fmtTime(c.created_at) }}</td>
            <td>{{ c.requested_code }}</td>
            <td>{{ c.lock_resource }}</td>
            <td>{{ sleeveCode(c.sleeve_id) }}</td>
            <td>{{ symbol(c.instrument_id) }}</td>
            <td>{{ c.winner_session }}</td>
            <td>{{ c.loser_session }}</td>
            <td>{{ c.winner_ticket_id }}</td>
          </tr>
          <tr v-if="!contentions || !contentions.length">
            <td colspan="8" class="meta">暂无争用记录</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`
};
