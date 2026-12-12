<script>
  import { request } from '../lib/api.js';
  import { formatNumber } from '../lib/quantification.js';

  export let group;
  export let revision;
  export let current;

  let reference = '', running = false, preview = null;
  $: visible = current && preview?.revision === revision && preview.reference === reference ? preview : null;

  async function calculate() {
    const input = { revision, reference_lane_id: Number(reference) };
    const submitted = {revision, reference};
    preview = null;
    running = true;
    try {
      const data = await request(`quantification_relative/${encodeURIComponent(group.group_id)}`, input);
      preview = {...submitted, rows: data.rows};
    } catch (e) {
      preview = {...submitted, error: e.message};
    } finally {
      running = false;
    }
  }
</script>

<details>
  <summary>基準レーンに対する相対値</summary>
  <p>この定量グループの背景補正後強度を、指定した基準レーンの強度で割ります。基準は1（100%）です。</p>
  <label>基準レーン
    <select aria-label="基準レーン" value={reference} disabled={running} on:change={e => {reference = e.currentTarget.value; preview = null;}}>
      <option value="">選択してください</option>
      {#each group.lanes as lane (lane.lane_id)}
        <option value={lane.lane_id}>レーン {lane.lane_id}</option>
      {/each}
    </select>
  </label>
  <button disabled={!reference || !current || running} on:click={calculate}>相対値を表示</button>
  {#if visible?.error}<p role="alert">{visible.error}</p>{/if}
  {#if visible?.rows}
    <table data-testid="relative-results">
      <thead><tr><th scope="col">レーン</th><th scope="col">基準比</th><th scope="col">百分率</th><th scope="col">無効理由</th></tr></thead>
      <tbody>
        {#each visible.rows as row (row.lane_id)}
          <tr data-lane={row.lane_id}>
            <th scope="row">{row.lane_id}{Number(reference) === row.lane_id ? '（基準）' : ''}</th>
            <td>{formatNumber(row.value, 3)}</td><td>{row.percent === null ? '—' : `${formatNumber(row.percent, 2)}%`}</td><td>{row.reason ?? '—'}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
</details>

<style>
  details { margin-top: 8px; font-size: var(--text-meta); }
  summary { cursor: pointer; color: var(--secondary); }
  select { font: inherit; }
  td, th { padding: 3px 8px; text-align: left; }
</style>
