<script>
  import { request } from '../lib/api.js';
  import { formatNumber, groupTitle } from '../lib/quantification.js';

  export let project;
  export let group;
  export let current;

  let controlId = '', pairs = {}, result = null, error = null, running = false;
  $: options = project.quantification_groups.filter(g => g.group_id !== group.group_id);
  $: control = options.find(g => g.group_id === controlId);
  $: input = { revision: project.project_revision, control_group_id: controlId, pairs };
  $: key = JSON.stringify(input);
  $: visible = current && result?.key === key ? result.rows : null;

  function changeControl(id) {
    controlId = id;
    pairs = {};
    result = null;
    error = null;
  }

  function changePair(id, value) {
    const next = {...pairs};
    if (value) next[id] = Number(value);
    else delete next[id];
    pairs = next;
    result = null;
    error = null;
  }

  async function preview() {
    const sentKey = key;
    const sent = input;
    running = true;
    error = null;
    result = null;
    try {
      const data = await request(`quantification_normalization/${encodeURIComponent(group.group_id)}`, sent);
      result = {key: sentKey, rows: data.rows};
    } catch (e) {
      error = {key: sentKey, message: e.message};
    } finally {
      running = false;
    }
  }
</script>

<details>
  <summary>ローディングコントロール補正</summary>
  <p>対象の背景補正後強度を、対応するコントロールの背景補正後強度で割ります。対応は保存しません。</p>
  {#if !options.length}
    <p>コントロール用の定量グループを追加して計算してください。</p>
  {:else}
    <fieldset disabled={running}>
      <legend>レーンの対応</legend>
      <label>コントロールの定量グループ
        <select value={controlId} on:change={e => changeControl(e.currentTarget.value)}>
          <option value="">選択してください</option>
          {#each options as g (g.group_id)}
            <option value={g.group_id}>{groupTitle(g, project, project.quantification_groups.filter(o => o.panel_id === g.panel_id && o.capture_id === g.capture_id).indexOf(g) + 1)}</option>
          {/each}
        </select>
      </label>
      {#if control}
        {#each group.lanes as lane (lane.lane_id)}
          <label>対象レーン {lane.lane_id} のコントロール
            <select value={pairs[lane.lane_id] ?? ''} on:change={e => changePair(lane.lane_id, e.currentTarget.value)}>
              <option value="">対応未指定</option>
              {#each control.lanes as c (c.lane_id)}
                <option value={c.lane_id}>レーン {c.lane_id}</option>
              {/each}
            </select>
          </label>
        {/each}
      {/if}
      <button disabled={!control || !current || running} on:click={preview}>補正を表示</button>
    </fieldset>
  {/if}
  {#if error?.key === key}<p role="alert">{error.message}</p>{/if}
  {#if visible}
    <table data-testid="loading-control-results">
      <thead><tr><th scope="col">対象レーン</th><th scope="col">コントロール</th><th scope="col">補正値</th><th scope="col">無効理由</th></tr></thead>
      <tbody>
        {#each visible as row (row.lane_id)}
          <tr data-lane={row.lane_id}><th scope="row">{row.lane_id}</th><td>{row.control_lane_id ?? '—'}</td><td>{formatNumber(row.value, 3)}</td><td>{row.reason ?? '—'}</td></tr>
        {/each}
      </tbody>
    </table>
  {/if}
</details>

<style>
  details { margin-top: 8px; font-size: var(--text-meta); }
  summary { cursor: pointer; color: var(--secondary); }
  fieldset { border: 0; padding: 0; display: grid; gap: 6px; justify-items: start; }
  select { font: inherit; max-width: 100%; }
  td, th { padding: 3px 8px; text-align: left; }
</style>
