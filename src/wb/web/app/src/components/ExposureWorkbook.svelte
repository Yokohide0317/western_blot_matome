<script>
  import { onDestroy } from 'svelte';
  import { groupTitle } from '../lib/quantification.js';

  export let project;
  export let group;
  export let groups;
  export let locked;

  let included = [], pairs = {}, pending = null, error = '';
  $: candidates = groups.filter(g => g.capture_id !== group.capture_id);
  $: chosen = candidates.filter(g => included.includes(g.group_id));
  $: captures = new Set(chosen.map(g => g.capture_id));
  const label = (g, peers, saved) => `${groupTitle(g, saved, peers.filter(o => o.capture_id === g.capture_id).indexOf(g) + 1)} [${g.capture_id}]`;

  onDestroy(() => pending?.abort());

  function selectLane(groupId, anchorLane, value) {
    pairs = {...pairs, [groupId]: {...pairs[groupId], [anchorLane]: value}};
    error = '';
  }

  function laneTaken(mapping, anchorLane, lane) {
    return Object.entries(mapping || {}).some(([anchor, peer]) => Number(anchor) !== anchorLane && peer === lane);
  }

  async function download() {
    const revision = project.project_revision;
    const mapping = Object.fromEntries(group.lanes.map(lane => [lane.lane_id, Object.fromEntries(chosen.flatMap(g => {
      const peer = pairs[g.group_id]?.[lane.lane_id];
      return peer ? [[g.group_id, peer]] : [];
    }))]));
    const controller = new AbortController();
    pending = controller;
    error = '';
    try {
      const response = await fetch(`api/quantification_exposure_workbook/${encodeURIComponent(group.group_id)}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, signal: controller.signal,
        body: JSON.stringify({revision, group_ids: chosen.map(g => g.group_id), pairs: mapping}),
      });
      if (!response.ok) {
        const detail = (await response.json().catch(() => ({}))).detail;
        throw new Error(typeof detail === 'string' ? detail : '比較Excelを作成できませんでした。');
      }
      const blob = await response.blob();
      if (controller.signal.aborted || locked || project.project_revision !== revision) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'quantification-exposure-comparison.xlsx';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (!controller.signal.aborted) error = e.message;
    } finally {
      pending = null;
    }
  }
</script>

<details data-testid="exposure-workbook">
  <summary>Excelで露光を横並び比較</summary>
  <p>基準は {label(group, groups, project)} です。比較するグループを露光ごとに1件選び、基準の各レーンに対応するレーンを指定してください。</p>
  <fieldset disabled={locked || !!pending}>
    <legend>比較する露光</legend>
    {#each candidates as candidate (candidate.group_id)}
      {@const selected = included.includes(candidate.group_id)}
      {@const title = label(candidate, groups, project)}
      <div class="choice">
        <label><input type="checkbox" checked={selected} disabled={!selected && (captures.has(candidate.capture_id) || chosen.length >= 127)}
          on:change={e => {included = e.currentTarget.checked ? [...included, candidate.group_id] : included.filter(id => id !== candidate.group_id); error = '';}}> {title}</label>
        {#if selected}
          <div class="pairs">
            {#each group.lanes as anchor (anchor.lane_id)}
              <label>基準レーン {anchor.lane_id}
                <select aria-label={`${title}・基準レーン ${anchor.lane_id} の対応レーン`}
                  value={pairs[candidate.group_id]?.[anchor.lane_id] || ''}
                  on:change={e => selectLane(candidate.group_id, anchor.lane_id, Number(e.currentTarget.value))}>
                  <option value="">対応未指定</option>
                  {#each candidate.lanes as lane (lane.lane_id)}
                    <option value={lane.lane_id} disabled={laneTaken(pairs[candidate.group_id], anchor.lane_id, lane.lane_id)}>レーン {lane.lane_id}</option>
                  {/each}
                </select>
              </label>
            {/each}
          </div>
        {/if}
      </div>
    {/each}
    <button disabled={!chosen.length} on:click={download}>{pending ? '作成中…' : '比較Excelをダウンロード'}</button>
  </fieldset>
  {#if error}<p role="alert">{error}</p>{/if}
</details>

<style>
  details { margin-top: 8px; font-size: var(--text-meta); }
  summary { cursor: pointer; color: var(--secondary); }
  fieldset, .choice { display: grid; gap: 6px; justify-items: start; }
  fieldset { border: 0; padding: 0; }
  .pairs { display: flex; flex-wrap: wrap; gap: 6px 12px; padding-inline-start: 1.5em; }
  select { font: inherit; }
</style>
