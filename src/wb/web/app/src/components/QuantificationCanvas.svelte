<script>
  import { zoomedView } from '../lib/editing.js';
  import { apply, svgMatrix } from '../lib/coordinates.js';
  import { alignSelectedRois, arrowDelta, moveSelectedRois, overlapIssues, resizeFromDrag } from '../lib/quantification.js';
  import Icon from './Icon.svelte';
  export let layout = null;
  export let panelId = '';
  export let captureId = '';
  export let selectionKey = '';
  export let editable = false;
  export let image = null;       // {width, height} from the server, never from the browser
  export let imageUrl = '';
  export let saturationUrl = '';
  export let lanes = [];
  export let selectedLaneId = null;
  export let loadError = '';
  export let onselect;
  export let onedit;             // (changeLanes, when)
  export let oncommit;
  export let ondrag;
  export let onresize;
  export let busy = false;
  let resize = null, resizePreview = null;
  let selection = [];
  $: resetSelection(selectionKey);
  $: activeSelection = selection.filter(box => lanes.some(lane => lane.lane_id === box.laneId));
  function resetSelection(_key) { selection = []; }
  const handles = [[-1,-1], [0,-1], [1,-1], [-1,0], [1,0], [-1,1], [0,1], [1,1]];

  const MAX_ZOOM = 40;
  let inverted = true; // Display preference only; never sent to the measurement API.
  let showSaturation = false, saturationError = '';
  let svg, roiLayer, vb = null, viewerWidth = 1, viewerHeight = 1, drag = null, pan = null, broken = false;
  let viewportContext = null, zoomLocked = false;
  let displayMode = 'auto', commonRange = null, manualRange = [0, 65535];
  let manualLower = 0, manualUpper = 65535, rangeError = '';

  $: baseSize = {width: layout?.width_px ?? 1, height: layout?.height_px ?? 1};
  $: size = resizePreview?.size || baseSize;
  $: visibleLanes = resizePreview?.lanes || lanes;
  $: orientation = image?.view;
  $: whole = {x: 0, y: 0, width: orientation?.width || image?.width || 1, height: orientation?.height || image?.height || 1};
  $: view = vb || whole;
  $: scale = Math.min(viewerWidth / view.width, viewerHeight / view.height) || 1;
  $: zoom = whole.width / view.width;
  $: issues = overlapIssues(visibleLanes, size);
  $: selectedLane = visibleLanes.find(l => l.lane_id === selectedLaneId);
  $: if (image) vb = syncViewport({panelId, captureId, whole, angle: orientation?.rotation_deg ?? 0});
  $: displayRange = displayMode === 'common' ? commonRange : displayMode === 'manual' ? manualRange : null;
  $: displayUrl = imageUrl && displayRange ? `${imageUrl}&lower=${displayRange[0]}&upper=${displayRange[1]}` : imageUrl;
  $: if (displayUrl) broken = false;

  function syncViewport(next) {
    const previous = viewportContext;
    viewportContext = next;
    if (!previous || previous.panelId !== next.panelId) return null;
    const changedExposure = previous.captureId !== next.captureId;
    const changedSize = previous.whole.width !== next.whole.width || previous.whole.height !== next.whole.height;
    if (changedExposure && zoomLocked) {
      if (vb && changedSize) {
        const sx = next.whole.width / previous.whole.width, sy = next.whole.height / previous.whole.height;
        return {x: vb.x * sx, y: vb.y * sy, width: vb.width * sx, height: vb.height * sy};
      }
      return vb;
    }
    return changedExposure || changedSize || previous.angle !== next.angle ? null : vb;
  }

  function setDisplayMode(mode) {
    if (mode === 'common') {
      const [lo, hi] = image.display_range;
      commonRange = hi > lo ? [lo, hi] : lo < 65535 ? [lo, lo + 1] : [65534, 65535];
    }
    displayMode = mode;
    rangeError = '';
  }

  function applyManualRange() {
    if (!Number.isInteger(manualLower) || !Number.isInteger(manualUpper) || manualLower < 0 || manualUpper > 65535 || manualLower >= manualUpper) {
      rangeError = '0〜65535の整数を入力し、上限を下限より大きくしてください';
      return;
    }
    manualRange = [manualLower, manualUpper];
    rangeError = '';
  }

  function svgPoint(event, layer = svg) {
    const point = svg.createSVGPoint();
    point.x = event.clientX; point.y = event.clientY;
    const mapped = point.matrixTransform(layer.getScreenCTM().inverse());
    return [mapped.x, mapped.y];
  }
  function wheelZoom(node) {
    const handler = event => {
      event.preventDefault();
      vb = zoomedView(view, whole, svgPoint(event), Math.exp(-event.deltaY * 0.0018), MAX_ZOOM);
    };
    node.addEventListener('wheel', handler, {passive: false});
    return {destroy: () => node.removeEventListener('wheel', handler)};
  }
  function zoomBy(factor) {
    vb = zoomedView(view, whole, [view.x + view.width / 2, view.y + view.height / 2], factor, MAX_ZOOM);
  }
  function focusLane() {
    if (!selectedLane || !image) return;
    const corners = [[selectedLane.x, selectedLane.y], [selectedLane.background_x, selectedLane.background_y]]
      .flatMap(([x, y]) => [[x,y], [x+size.width,y], [x,y+size.height], [x+size.width,y+size.height]])
      .map(point => orientation ? apply(orientation.roi_matrix, point) : point);
    const xs = corners.map(p => p[0]), ys = corners.map(p => p[1]);
    const margin = Math.max(size.width, size.height) * 1.5;
    const x0 = Math.max(0, Math.min(...xs) - margin), x1 = Math.min(whole.width, Math.max(...xs) + margin);
    const y0 = Math.max(0, Math.min(...ys) - margin), y1 = Math.min(whole.height, Math.max(...ys) + margin);
    const aspect = viewerWidth / viewerHeight;
    let width = Math.max(x1 - x0, (y1 - y0) * aspect), height = width / aspect;
    width = Math.min(width, whole.width); height = Math.min(height, whole.height);
    vb = width >= whole.width - 1e-9 ? null : {x: Math.min(Math.max(0, (x0 + x1) / 2 - width / 2), whole.width - width),
      y: Math.min(Math.max(0, (y0 + y1) / 2 - height / 2), whole.height - height), width, height};
  }

  // Arrow keys follow the screen axes, even when a saved ROI is shown at a new angle.
  function roiArrow(event) {
    const delta = arrowDelta(event);
    if (!delta || !orientation) return delta;
    const [[a,b], [c,d]] = orientation.roi_matrix;
    return [a*delta[0] + c*delta[1], b*delta[0] + d*delta[1]].map(Math.round);
  }

  // Convert pointer coordinates back to the fixed measurement frame before editing.
  const includesBox = (boxes, laneId, kind) => boxes.some(box => box.laneId === laneId && box.kind === kind);
  function toggleBox(laneId, kind) {
    selection = includesBox(activeSelection, laneId, kind)
      ? activeSelection.filter(box => box.laneId !== laneId || box.kind !== kind)
      : [...activeSelection, {laneId, kind}];
    onselect(laneId);
  }
  function startBox(event, lane, kind) {
    if (!editable || event.button !== 0 || resize || busy) return;
    event.preventDefault(); event.stopPropagation();
    event.currentTarget.focus({preventScroll: true});
    if (event.shiftKey || event.ctrlKey || event.metaKey) { toggleBox(lane.lane_id, kind); return; }
    selection = includesBox(activeSelection, lane.lane_id, kind) ? activeSelection : [{laneId: lane.lane_id, kind}];
    event.currentTarget.setPointerCapture(event.pointerId);
    onselect(lane.lane_id);
    drag = {boxes: selection, lanes, from: svgPoint(event, roiLayer), moved: false};
    ondrag(true);
  }
  function moveBox(event) {
    if (!drag) return;
    const [px, py] = svgPoint(event, roiLayer);
    drag.moved = true;
    const {boxes, lanes: initial, from} = drag;
    onedit(() => moveSelectedRois(initial, boxes, px - from[0], py - from[1], baseSize, image));
  }
  function endBox() {
    if (!drag) return;
    const moved = drag.moved;
    drag = null;
    ondrag(false);
    if (moved) oncommit();
  }
  function keyBox(event, lane, kind) {
    if (!editable || resize || busy) return;
    if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault();
      if (!event.repeat) toggleBox(lane.lane_id, kind);
      return;
    }
    const delta = roiArrow(event);
    if (!delta) return;
    event.preventDefault();
    const boxes = includesBox(activeSelection, lane.lane_id, kind) ? activeSelection : [{laneId: lane.lane_id, kind}];
    selection = boxes;
    onedit(current => moveSelectedRois(current, boxes, ...delta, baseSize, image), 'soon');
  }

  function alignBoxes(axis) {
    onedit(current => alignSelectedRois(current, activeSelection, axis, baseSize, image), 'now');
  }

  function startResize(event, horizontal, vertical) {
    if (event.button !== 0 || busy || resize) return;
    event.preventDefault(); event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.focus({preventScroll: true});
    resize = {horizontal, vertical, from: svgPoint(event, roiLayer), size: {...baseSize}, lanes: lanes.map(l => ({...l}))};
    ondrag(true);
  }
  function moveResize(event) {
    if (!resize) return;
    event.stopPropagation();
    const [x,y] = svgPoint(event, roiLayer);
    resizePreview = resizeFromDrag(resize.lanes, resize.size, image, resize.horizontal, resize.vertical, x-resize.from[0], y-resize.from[1]);
  }
  async function endResize(event) {
    if (!resize) return;
    event?.stopPropagation();
    const target = resizePreview?.size;
    const before = resize.size;
    resize = null;
    ondrag(false);
    try {
      if (target && (target.width !== before.width || target.height !== before.height)) {
        await onresize({width_px: target.width, height_px: target.height});
      }
    } finally { resizePreview = null; }
  }
  function keyResize(event, horizontal, vertical) {
    const delta = roiArrow(event);
    if (!delta) return;
    event.stopPropagation();
    if (busy || resize) return;
    event.preventDefault();
    const next = resizeFromDrag(lanes, baseSize, image, horizontal, vertical, ...delta).size;
    if (next.width !== baseSize.width || next.height !== baseSize.height) onresize({width_px: next.width, height_px: next.height});
  }

  function startPan(event) {
    if (event.button !== 0 || !vb) return;
    svg.setPointerCapture(event.pointerId);
    pan = {x: event.clientX, y: event.clientY, view: {...view}};
  }
  function movePan(event) {
    if (!pan) return;
    const x = pan.view.x - (event.clientX - pan.x) / scale, y = pan.view.y - (event.clientY - pan.y) / scale;
    vb = {...pan.view, x: Math.min(Math.max(0, x), whole.width - pan.view.width), y: Math.min(Math.max(0, y), whole.height - pan.view.height)};
  }
  const endPan = () => { pan = null; };

  const boxName = (lane, kind) => `レーン ${lane.lane_id} ${kind === 'band' ? 'バンド' : '背景'}の枠`;
  const boxValue = (lane, kind) => kind === 'band' ? `x ${lane.x}, y ${lane.y}` : `x ${lane.background_x}, y ${lane.background_y}`;
</script>

<svelte:window on:blur={() => { endBox(); endPan(); endResize(); }}/>

<div class="quant-canvas" class:inverted>
  <div class="bar">
    <div class="seg" role="group" aria-label="拡大">
      <button class="view" aria-label="縮小" title="縮小" disabled={!image || !vb} on:click={() => zoomBy(1 / 1.6)}>−</button>
      <button class="view" aria-label="拡大" title="拡大" disabled={!image} on:click={() => zoomBy(1.6)}><Icon name="plus"/></button>
      <button class="view" aria-label="全体" title="画像全体を表示" aria-pressed={!vb} disabled={!image} on:click={() => vb = null}><Icon name="zoom-whole"/></button>
      <button class="view" aria-label="選択レーンに寄る" title="選択レーンに寄る" disabled={!selectedLane} on:click={focusLane}><Icon name="zoom-membrane"/></button>
    </div>
    <button class="invert" aria-pressed={zoomLocked} disabled={!image} on:click={() => zoomLocked = !zoomLocked}>露光間でズームを固定</button>
    <button class="invert" aria-pressed={inverted} disabled={!image || !!loadError || broken}
      title="表示だけを反転します。定量値と信号の向きは変わりません。" on:click={() => inverted = !inverted}>白黒反転</button>
    <button class="invert" aria-pressed={showSaturation} disabled={!image || !!loadError || broken}
      title={editable ? '保存済みの信号の向きと飽和値を使います。' : '保存済みグループのない露光では65535を赤く表示します。'}
      on:click={() => { showSaturation = !showSaturation; saturationError = ''; }}>飽和画素を赤で表示</button>
    {#if showSaturation && saturationError === saturationUrl}<span class="warning" role="status">飽和画素を表示できません</span>{/if}
    <span class="legend" aria-hidden="true"><i class="swatch band"></i>バンド <i class="swatch bg"></i>背景</span>
    <span class="grow"></span>
    {#if image}<span class="pill" aria-label="表示倍率">{zoom.toFixed(1)}×</span>{/if}
  </div>
  <div class="bar" role="group" aria-label="画像の明暗">
    <label>明暗の範囲
      <select value={displayMode} disabled={!image?.display_range} on:change={event => setDisplayMode(event.currentTarget.value)}>
        <option value="auto">自動（露光ごと）</option>
        <option value="common">共通（現在の自動範囲を固定）</option>
        <option value="manual">手動</option>
      </select>
    </label>
    {#if displayRange}<span class="pill">表示範囲: {displayRange[0]}〜{displayRange[1]}</span>{/if}
    {#if displayMode === 'manual'}
      <form class="range" novalidate on:submit|preventDefault={applyManualRange}>
        <label>下限 <input aria-label="明暗の下限" type="number" min="0" max="65535" step="1" bind:value={manualLower}></label>
        <label>上限 <input aria-label="明暗の上限" type="number" min="0" max="65535" step="1" bind:value={manualUpper}></label>
        <button type="submit">明暗の範囲を適用</button>
        {#if rangeError}<span class="warning" role="alert">{rangeError}</span>{/if}
      </form>
    {/if}
  </div>
  {#if editable}
    <div class="bar" role="group" aria-label="枠の一括編集">
      <span>Shift＋クリックまたは Space で枠を追加・解除</span>
      <span aria-live="polite">{activeSelection.length}枠を選択</span>
      <button disabled={busy || !image || activeSelection.length < 2} on:click={() => alignBoxes(1)}>上端をそろえる</button>
      <button disabled={busy || !image || activeSelection.length < 2} on:click={() => alignBoxes(0)}>左端をそろえる</button>
      <button disabled={busy || !activeSelection.length} on:click={() => selection = []}>枠の選択を解除</button>
      <span>サイズは全レーンで共通</span>
    </div>
  {/if}
  <div class="stage">
    {#if imageUrl && image && !loadError}
      <svg bind:this={svg} class="canvas" class:zoomed={!!vb} class:panning={!!pan} viewBox={`${view.x} ${view.y} ${view.width} ${view.height}`} preserveAspectRatio="xMidYMid meet"
        bind:clientWidth={viewerWidth} bind:clientHeight={viewerHeight} data-zoom={zoom.toFixed(3)} aria-label="定量用の元画像" role="group" use:wheelZoom
        on:pointerdown={startPan} on:pointermove={movePan} on:pointerup={endPan} on:pointercancel={endPan} on:lostpointercapture={endPan} on:dblclick={() => vb = null}>
        <image preserveAspectRatio="none" class:inverted class:crisp={zoom > 4} href={displayUrl}
          width={orientation?.raw_width ?? image.width} height={orientation?.raw_height ?? image.height}
          transform={orientation ? svgMatrix(orientation.raw_matrix) : undefined} on:error={() => broken = true}/>
        {#if showSaturation && saturationUrl && !broken}
          {#key saturationUrl}
            <image preserveAspectRatio="none" class="crisp" pointer-events="none" href={saturationUrl} aria-hidden="true"
              width={orientation?.raw_width ?? image.width} height={orientation?.raw_height ?? image.height}
              transform={orientation ? svgMatrix(orientation.raw_matrix) : undefined} on:error={() => saturationError = saturationUrl}/>
          {/key}
        {/if}
        <g bind:this={roiLayer} transform={orientation ? svgMatrix(orientation.roi_matrix) : undefined}>
        {#each visibleLanes as lane (lane.lane_id)}
          {#each ['background', 'band'] as kind}
            {@const x = kind === 'band' ? lane.x : lane.background_x}
            {@const y = kind === 'band' ? lane.y : lane.background_y}
            {@const chosen = includesBox(activeSelection, lane.lane_id, kind)}
            <g class={`roi ${kind}`} class:selected={chosen} class:excluded={lane.excluded} class:warn={!!issues[lane.lane_id]}
              data-lane={lane.lane_id} data-kind={kind} data-x={x} data-y={y}
              role="button" tabindex={editable ? 0 : -1} aria-disabled={!editable} aria-pressed={editable ? chosen : undefined} aria-roledescription={editable ? '移動できる枠' : '引き継ぐ枠'} aria-label={`${boxName(lane, kind)}${lane.excluded ? '（除外）' : ''}、${boxValue(lane, kind)}${editable ? '。矢印キーで移動、Shiftで10px' : ''}`}
              on:pointerdown={event => startBox(event, lane, kind)} on:pointermove={moveBox} on:pointerup={endBox} on:pointercancel={endBox} on:lostpointercapture={endBox}
              on:keydown={event => keyBox(event, lane, kind)} on:focus={() => onselect(lane.lane_id)}>
              <rect {x} {y} width={size.width} height={size.height} vector-effect="non-scaling-stroke"/>
              {#if editable && lane.lane_id === selectedLaneId}
                {#each handles as [horizontal, vertical]}
                  <rect class="resize-handle" data-resize={`${horizontal},${vertical}`} role="button" tabindex="0"
                    aria-label="全レーンの枠サイズを変更" aria-disabled={busy}
                    x={x + (horizontal+1)*size.width/2 - 5/scale} y={y + (vertical+1)*size.height/2 - 5/scale}
                    width={10/scale} height={10/scale} vector-effect="non-scaling-stroke"
                    style={`cursor: ${!horizontal ? 'ns' : !vertical ? 'ew' : horizontal === vertical ? 'nwse' : 'nesw'}-resize`}
                    on:pointerdown={event => startResize(event, horizontal, vertical)} on:pointermove={moveResize}
                    on:pointerup={endResize} on:pointercancel={endResize} on:lostpointercapture={endResize}
                    on:keydown={event => keyResize(event, horizontal, vertical)}/>
                {/each}
              {/if}
              <text x={x + 3 / scale} y={y - 4 / scale} font-size={12 / scale} pointer-events="none">{lane.lane_id}{kind === 'background' ? ' 背景' : ''}{issues[lane.lane_id] ? ' !' : ''}{lane.excluded ? ' 除外' : ''}</text>
            </g>
          {/each}
        {/each}
        </g>
      </svg>
    {:else if loadError}<div class="blank" role="alert">{loadError}</div>
    {:else if imageUrl}<div class="blank" role="status">画像を読み込み中</div>
    {:else}<div class="blank">定量に使う露光を選択してください</div>{/if}
    {#if broken}<div class="blank over" role="alert">定量用の画像を表示できません</div>{/if}
  </div>
  {#if selectedLane}
    <div class="readout" aria-live="polite" data-testid="quant-readout">
      <b>レーン {selectedLane.lane_id}</b>
      {#if issues[selectedLane.lane_id]}<span class="warning">▲ {issues[selectedLane.lane_id].join('、')}</span>{/if}
    </div>
  {/if}
</div>

<style>
  .quant-canvas { display: flex; flex-direction: column; min-height: 0; height: 100%; }
  .bar { display: flex; align-items: center; gap: 8px; padding: 8px 10px; flex-wrap: wrap; border-bottom: 1px solid var(--border); background: #fff; }
  .bar label, .range { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .range input { width: 7em; }
  .grow { flex: 1; }
  .invert { font-size: var(--text-meta); }
  .invert[aria-pressed='true'] { background: var(--teal); color: #fff; border-color: var(--teal); }
  .pill { font-size: var(--text-meta); background: #eef3f4; border-radius: 99px; padding: 2px 9px; white-space: nowrap; }
  .seg { display: inline-flex; border: 1px solid #c8d3d8; border-radius: 7px; overflow: hidden; }
  .seg button { border: 0; border-radius: 0; padding: 3px 11px; font-size: var(--text-meta); background: #fff; }
  .seg button[aria-pressed='true'] { background: var(--teal); color: #fff; }
  .seg button + button { border-left: 1px solid #c8d3d8; }
  .seg .view { display: inline-flex; align-items: center; justify-content: center; min-width: 38px; height: 26px; }
  .legend { display: inline-flex; align-items: center; gap: 4px; font-size: var(--text-meta); color: var(--secondary); }
  .swatch { display: inline-block; width: 14px; height: 10px; margin-left: 6px; }
  .swatch.band { border: 2px solid var(--roi-band, #36e0d6); }
  .swatch.bg { border: 2px dashed var(--roi-background, #ffb454); }
  .stage { flex: 1; min-height: 340px; background: #1c2428; position: relative; }
  .canvas { position: absolute; inset: 0; width: 100%; height: 100%; display: block; touch-action: none; user-select: none; cursor: default; }
  .canvas.zoomed { cursor: grab; }
  .canvas.panning { cursor: grabbing; }
  .canvas image.crisp { image-rendering: pixelated; }
  .canvas image.inverted { filter: invert(1); }
  .quant-canvas.inverted { --roi-band: #286b6c; --roi-background: #9a4d00; }
  .blank { color: #9fb0b7; display: grid; place-items: center; height: 100%; padding: 16px; text-align: center; font-size: var(--text-body); }
  .blank.over { position: absolute; inset: 0; background: #1c2428e6; }
  .roi { cursor: move; outline: none; }
  .roi rect { fill: transparent; stroke-width: 1.5; pointer-events: all; }
  .roi .resize-handle { fill: #fff; stroke: #193238; stroke-width: 1.5; stroke-dasharray: none; }
  .roi .resize-handle:focus-visible { fill: #ffd23f; outline: none; }
  .roi text { font-weight: 700; paint-order: stroke; stroke: #0d1a1f; stroke-width: 3px; stroke-linejoin: round; }
  .roi.band rect { stroke: var(--roi-band, #36e0d6); fill: #36e0d610; }
  .roi.band text { fill: #d9fffa; }
  .roi.background rect { stroke: var(--roi-background, #ffb454); stroke-dasharray: 6 4; fill: #ffb45410; }
  .roi.background text { fill: #ffe6c2; }
  .roi.selected rect { stroke-width: 3; }
  .roi.excluded { opacity: .45; }
  .roi.excluded rect { stroke-dasharray: 2 4; }
  .roi.warn rect { stroke: #ff6b5a; }
  .roi:focus-visible rect { stroke: #ffd23f; stroke-width: 4; stroke-dasharray: none; }
  .readout { display: flex; gap: 6px 14px; flex-wrap: wrap; align-items: baseline; padding: 6px 12px; border-top: 1px solid var(--border); background: #fff; font-size: var(--text-meta); color: var(--secondary); }
  .readout b { color: #193238; }
  .warning { color: #9a3412; font-weight: 600; }
</style>
