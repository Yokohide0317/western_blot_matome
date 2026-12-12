<script>
  import { request } from '../lib/api.js';
  import { groupTitle } from '../lib/quantification.js';

  export let project;
  export let group;
  export let groups;
  export let locked;

  let included = [], lanes = {}, running = false, preview = null;
  $: choices = groups.filter(g => included.includes(g.group_id));
  $: chosenCaptures = new Set(choices.map(g => g.capture_id));
  $: selections = choices.map(g => ({group_id: g.group_id, lane_id: lanes[g.group_id] || null}));
  $: visible = !locked && preview?.revision === project.project_revision ? preview : null;
  $: points = (visible?.points || []).filter(p => p.value !== null);
  $: maxX = Math.max(0, ...points.map(p => p.exposure_s)) || 1;
  $: minY = Math.min(0, ...points.map(p => p.value));
  $: maxY = Math.max(0, ...points.map(p => p.value)) || (minY === 0 ? 1 : 0);

  const x = (value, maximum) => 78 + (value / maximum) * 358;
  const y = (value, minimum, maximum) => 174 - ((value - minimum) / (maximum - minimum)) * 142;
  const tick = value => new Intl.NumberFormat('en-US', {maximumSignificantDigits: 4}).format(value);
  const label = (g, peers, saved) => `${groupTitle(g, saved, peers.filter(o => o.capture_id === g.capture_id).indexOf(g) + 1)} [${g.capture_id}]`;

  function toggle(id, checked) {
    included = checked ? [...included, id] : included.filter(value => value !== id);
    preview = null;
  }

  async function plot() {
    const revision = project.project_revision;
    preview = null;
    running = true;
    try {
      const data = await request(`quantification_exposure_plot/${encodeURIComponent(group.group_id)}`, {revision, selections});
      preview = {revision, points: data.points};
    } catch (e) {
      preview = {revision, error: e.message};
    } finally {
      running = false;
    }
  }
</script>

<details data-testid="exposure-plot">
  <summary>露光時間と強度のプロット</summary>
  <p>同じ対象を測った定量グループを露光ごとに1件選び、対応するレーンを指定してください。無効な値は点を描かず、表に理由を表示します。</p>
  <fieldset disabled={locked || running}>
    <legend>プロットする露光（2件以上）</legend>
    {#each groups as candidate (candidate.group_id)}
      {@const title = label(candidate, groups, project)}
      {@const selected = included.includes(candidate.group_id)}
      <div class="choice">
        <label><input type="checkbox" checked={selected} disabled={!selected && (chosenCaptures.has(candidate.capture_id) || choices.length >= 128)}
          on:change={e => toggle(candidate.group_id, e.currentTarget.checked)}> {title}</label>
        <select aria-label={`${title} の対応レーン`} disabled={!selected} value={lanes[candidate.group_id] ?? ''}
          on:change={e => {lanes = {...lanes, [candidate.group_id]: Number(e.currentTarget.value)}; preview = null;}}>
          <option value="">対応未指定</option>
          {#each candidate.lanes as lane (lane.lane_id)}
            <option value={lane.lane_id}>レーン {lane.lane_id}</option>
          {/each}
        </select>
      </div>
    {/each}
    <button disabled={choices.length < 2} on:click={plot}>プロットを表示</button>
  </fieldset>
  {#if visible?.error}<p role="alert">{visible.error}</p>{/if}
  {#if visible?.points}
    {#if points.length}
      <svg viewBox="0 0 462 225" role="img" aria-label="露光時間に対する背景補正後強度">
        <path d="M78 32 V174 H436" fill="none" stroke="currentColor"/>
        <text x="78" y="19">背景補正後強度</text>
        <text x="257" y="215" text-anchor="middle">露光時間（秒）</text>
        {#each [0, .25, .5, .75, 1] as step}
          {@const value = step * maxX}
          {@const vertical = minY + (maxY - minY) * step}
          <text x={x(value, maxX)} y="193" text-anchor="middle">{tick(value)}</text>
          <text x="72" y={y(vertical, minY, maxY) + 4} text-anchor="end">{tick(vertical)}</text>
        {/each}
        {#each points as point (point.group_id)}
          <circle cx={x(point.exposure_s, maxX)} cy={y(point.value, minY, maxY)} r="4" fill="#126c73">
            <title>{point.capture_id}・{point.exposure_s} 秒: {point.value}</title>
          </circle>
        {/each}
      </svg>
    {:else}<p role="status">表示できる点がありません。表の無効理由を確認してください。</p>{/if}
    <div class="table-wrap">
      <table>
        <thead><tr><th scope="col">定量グループ</th><th scope="col">露光時間（秒）</th><th scope="col">レーン</th><th scope="col">背景補正後強度</th><th scope="col">無効理由</th></tr></thead>
        <tbody>
          {#each visible.points as point (point.group_id)}
            {@const candidate = groups.find(g => g.group_id === point.group_id)}
            <tr><th scope="row">{candidate ? label(candidate, groups, project) : point.capture_id}</th><td>{point.exposure_s ?? '—'}</td><td>{point.lane_id ?? '—'}</td><td>{point.value ?? '—'}</td><td>{point.reason ?? '—'}</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</details>

<style>
  details { margin-top: 8px; font-size: var(--text-meta); }
  summary { cursor: pointer; color: var(--secondary); }
  fieldset { display: grid; gap: 6px; justify-items: start; border: 0; padding: 0; }
  .choice { display: flex; gap: 6px; flex-wrap: wrap; }
  select { font: inherit; }
  svg { display: block; width: min(100%, 32rem); margin: 8px 0; color: #33474f; }
  svg text { font-size: 12px; fill: currentColor; }
  .table-wrap { overflow-x: auto; }
  td, th { padding: 3px 6px; text-align: left; }
</style>
