"""Independent fixed-area measurements of verified raw pixels."""
import hashlib
import json
import numpy as np
import tifffile
from pathlib import Path
from wb.model import QuantificationGroup
from wb.quantification_geometry import RoiFrame

RAW16_REQUIRED = 'raw16元画像がないため定量できません。raw16 TIFFを取り込んでください。'


def find(items, key, value):
    item = next((i for i in items if getattr(i, key) == value), None)
    if item is None:
        raise ValueError(f"Unknown {key}")
    return item


def capture_frame(project, capture):
    source_id = capture.analysis_source_asset_id
    if not source_id:
        raise ValueError(RAW16_REQUIRED)
    frames = [f for f in project.frames if f.source_asset_id == source_id]
    if len(frames) != 1:
        raise ValueError('定量用画像のページを一意に指定できません')
    return frames[0]


def load(project, root, group):
    return _load_raw16(project, root, group.source_asset_id, group.frame_id, group.capture_id)


def load_capture(project, root, capture_id):
    capture = find(project.captures, 'capture_id', capture_id)
    frame = capture_frame(project, capture)
    return _load_raw16(project, root, frame.source_asset_id, frame.frame_id, capture_id)


def _load_raw16(project, root, source_id, frame_id, capture_id):
    source = next((s for s in project.sources if s.source_asset_id == source_id), None)
    if source is None or source.representation_kind != 'analysis_export_candidate' or not source.relative_path:
        raise ValueError(RAW16_REQUIRED)
    frame = find(project.frames, 'frame_id', frame_id)
    capture = find(project.captures, 'capture_id', capture_id)
    if not capture.analysis_source_asset_id:
        raise ValueError(RAW16_REQUIRED)
    if capture.analysis_source_asset_id != source.source_asset_id:
        raise ValueError('撮影と定量用画像の対応が変わっています')
    if frame.source_asset_id != source.source_asset_id or not source.relative_path:
        raise ValueError('定量用の元画像が見つかりません')
    if source.quant_eligibility == 'presentation_only':
        raise ValueError('表示用画像は定量できません')
    path = (Path(root) / source.relative_path).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError('元画像の保存場所を確認してください')
    from wb.project import require_local
    require_local([path])
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(RAW16_REQUIRED) from exc
    except OSError as exc:
        raise ValueError('元画像を読み込めません。保存場所を確認してください') from exc
    if hashlib.sha256(data).hexdigest() != source.sha256 or len(data) != source.size_bytes:
        raise ValueError('元画像が変更されています。取り込みから確認してください')
    import io
    with tifffile.TiffFile(io.BytesIO(data)) as tif:
        index = frame.page_index
        if index is None:
            if len(tif.pages) != 1:
                raise ValueError('定量する画像のページを指定してください')
            index = 0
        if index < 0 or index >= len(tif.pages):
            raise ValueError('画像のページ指定を確認してください')
        if source.image and source.image.page_count is not None and len(tif.pages) != source.image.page_count:
            raise ValueError('元画像のページ数が変わっています')
        a = tif.pages[index].asarray()
    if a.ndim != 2 or a.dtype != np.dtype('uint16'):
        raise ValueError('定量には16-bitグレースケールの元画像が必要です')
    h, w = a.shape
    if source.image and (source.image.width != w or source.image.height != h or source.image.dtype != str(a.dtype)):
        raise ValueError('元画像の寸法または画素形式が変わっています')
    if (frame.width is not None and frame.width != w) or (frame.height is not None and frame.height != h):
        raise ValueError('元画像の寸法が変わっています')
    return a


def identity(project, g):
    p = find(project.panels, 'panel_id', g.panel_id)
    sample = next((s for s in project.sample_groups if s.sample_group_id == p.sample_group_id), None)
    count = p.display_geometry.lane_layout.lane_count if p.display_geometry else None
    if count is None:
        count = find(project.membrane_regions, 'region_id', p.region_id).lane_count
    if count is not None and [l.lane_id for l in g.lanes] != list(range(1, count + 1)):
        raise ValueError('レーン構成が変わっています。定量を作成し直してください')
    return [sample.samples[l.lane_id - 1].name if sample and l.lane_id <= len(sample.samples) else None for l in g.lanes]


def fingerprint(project, g):
    return hashlib.sha256(json.dumps(['1.0', g.model_dump(exclude={'results'}), identity(project, g), find(project.sources, 'source_asset_id', g.source_asset_id).sha256, find(project.frames, 'frame_id', g.frame_id).model_dump(), find(project.captures, 'capture_id', g.capture_id).model_dump()], sort_keys=True).encode()).hexdigest()


def validate(a, g):
    frame = RoiFrame(a.shape, g.roi_rotation_deg or 0)
    boxes = []
    for l in g.lanes:
        for x, y in ((l.x, l.y), (l.background_x, l.background_y)):
            if x < 0 or y < 0 or x + g.width_px > frame.width or y + g.height_px > frame.height:
                raise ValueError('ROI outside raw image')
            if frame.degrees % 90:
                low, high = frame.y_limits(x, g.width_px, g.height_px)
                if not low <= y <= high:
                    raise ValueError('定量枠を回転後の元画像内に置いてください')
        boxes.append(l)
    for bg in boxes:
        for band in boxes:
            if bg.background_x < band.x + g.width_px and band.x < bg.background_x + g.width_px and bg.background_y < band.y + g.height_px and band.y < bg.background_y + g.height_px:
                raise ValueError('Background overlaps band ROI')
    return frame


def saturation_mask(raw: np.ndarray, polarity: str = 'high', threshold: int | None = None) -> np.ndarray:
    max_value = np.iinfo(raw.dtype).max
    if threshold is None:
        threshold = max_value if polarity == 'high' else 0
    if not 0 <= threshold <= max_value:
        raise ValueError('飽和値は0〜65535で指定してください')
    return raw >= threshold if polarity == 'high' else raw <= threshold


def compute(project, root, g):
    a = load(project, root, g)
    frame = validate(a, g)
    names = identity(project, g)
    rows = []
    for l, name in zip(g.lanes, names):
        band = frame.pixels(a, l.x, l.y, g.width_px, g.height_px)
        bg = frame.pixels(a, l.background_x, l.background_y, g.width_px, g.height_px)
        if not band.size or not bg.size:
            raise ValueError('元画像の画素が入るよう定量枠を広げてください')
        raw, mean = float(band.sum()), float(bg.mean())
        saturated = int(sum(saturation_mask(pixels, g.signal_polarity, g.saturation_value).sum() for pixels in (band, bg)))
        status = 'excluded' if l.excluded else 'saturated' if saturated else 'ok'
        net = (raw - band.size * mean) * (1 if g.signal_polarity == 'high' else -1)
        rows.append(dict(lane_id=l.lane_id, sample_name=name, area_px=band.size, raw_sum=raw, background_mean=mean, net_signal=net if status == 'ok' else None, saturated_pixels=saturated, status=status, saturation_limit_verified=g.saturation_value is not None))
    g.results = dict(fingerprint=fingerprint(project, g), rows=rows, algorithm_version='1.1' if frame.degrees else '1.0')


def raw_display_range(raw: np.ndarray) -> tuple[int, int]:
    return int(raw.min()), int(raw.max())


def overlay_png(project, root, group):
    """Render the saved ROI frame without resampling any measurement pixels."""
    import io
    import cv2
    from PIL import Image, ImageDraw
    from wb.geometry import warp

    raw = load(project, root, group)
    frame = validate(raw, group)
    low, high = raw_display_range(raw)
    if high > low:
        preview = ((raw.astype(np.float64) - low) * 255 / (high - low)).astype(np.uint8)
    else:
        preview = np.zeros_like(raw, dtype=np.uint8)
    if frame.degrees:
        preview = warp(preview, frame.transform, frame.width, frame.height, interpolation=cv2.INTER_NEAREST)
    image = Image.fromarray(preview).convert('RGB')
    draw = ImageDraw.Draw(image)
    for lane in group.lanes:
        for x, y, color in ((lane.x, lane.y, (0, 210, 220)), (lane.background_x, lane.background_y, (255, 181, 36))):
            draw.rectangle((x, y, x + group.width_px - 1, y + group.height_px - 1), outline=color)
    output = io.BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def current(project, root, g, *, include_display_range=False):
    from wb.quantification_placement import view_angle
    info = dict(width=0, height=0)
    try:
        a = load(project, root, g)
        panel = find(project.panels, 'panel_id', g.panel_id)
        angle = view_angle(project, panel, g.capture_id, g.frame_id)
        info = RoiFrame(a.shape, g.roi_rotation_deg or 0).view_info(angle)
        if include_display_range:
            info['display_range'] = raw_display_range(a)
        validate(a, g)
        ok = bool(g.results and g.results['fingerprint'] == fingerprint(project, g))
        return dict(info, results_current=ok, **({} if ok else {'reason':'未計算または再計算が必要です'}))
    except (ValueError, OSError) as e:
        return dict(info, results_current=False, reason=str(e))


def _group_conditions(group):
    conditions = group.model_dump(exclude={'results', 'lanes'})
    if group.roi_rotation_deg:
        conditions['roi_coordinates'] = 'Rotated RAW bounds, top-left origin; count original pixel centers inside each ROI'
    return conditions


def csv_bytes(project, root, group):
    import csv
    import io
    if not current(project, root, group)['results_current']:
        raise ValueError('定量結果がありません。現在の条件で再計算してください')
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
            return "'" + value
        return value
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['condition', 'value'])
    for key, value in _group_conditions(group).items():
        writer.writerow([key, safe(value)])
    source = find(project.sources, 'source_asset_id', group.source_asset_id)
    writer.writerow(['source_sha256', source.sha256])
    writer.writerow(['formula', 'raw_sum - area_px * background_mean' if group.signal_polarity == 'high' else 'area_px * background_mean - raw_sum'])
    keys = list(group.results['rows'][0])
    coords = ['x', 'y', 'background_x', 'background_y']
    writer.writerow(keys + coords)
    for row, lane in zip(group.results['rows'], group.lanes):
        writer.writerow([safe(row[k]) for k in keys] + [getattr(lane, k) for k in coords])
    return output.getvalue().encode('utf-8-sig')


def _result_sheet(book, group, title):
    results = book.create_sheet(title)
    keys = ['lane_id', 'sample_name', 'area_px', 'raw_sum', 'background_mean', 'net_signal', 'saturated_pixels', 'status']
    results.append(['レーン', 'サンプル', '面積 (px)', '積分強度', '背景平均', '背景補正後', '飽和画素数', '状態', 'バンド x', 'バンド y', '背景 x', '背景 y', '幅 (px)', '高さ (px)'])
    for row, lane in zip(group.results['rows'], group.lanes):
        values = [row.get(key) for key in keys]
        values[7] = {'ok': '背景以下' if row['net_signal'] is not None and row['net_signal'] < 0 else '有効', 'excluded': '除外', 'saturated': '飽和'}.get(row['status'], row['status'])
        results.append(values + [lane.x, lane.y, lane.background_x, lane.background_y, group.width_px, group.height_px])
    results.auto_filter.ref = results.dimensions
    return results


def _conditions(project, group):
    source = find(project.sources, 'source_asset_id', group.source_asset_id)
    capture = find(project.captures, 'capture_id', group.capture_id)
    conditions = _group_conditions(group)
    conditions.update(source_sha256=source.sha256, exposure_s=capture.exposure_s,
                      algorithm_version=group.results.get('algorithm_version', '1.0'),
                      fingerprint=group.results['fingerprint'],
                      formula='raw_sum - area_px * background_mean' if group.signal_polarity == 'high' else 'area_px * background_mean - raw_sum',
                      saturation_limit_verified=group.saturation_value is not None,
                      effective_saturation_value=group.saturation_value if group.saturation_value is not None else (65535 if group.signal_polarity == 'high' else 0))
    return conditions


def workbook_bytes(book):
    from io import BytesIO
    from openpyxl.styles import Font, PatternFill, Alignment
    for sheet in book:
        sheet.freeze_panes = sheet.freeze_panes or 'A2'
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = 's'  # Preserve literal names such as =1+1, never execute them.
                if cell.row == 1:
                    cell.font = Font(bold=True, color='FFFFFF')
                    cell.fill = PatternFill('solid', fgColor='286B6C')
                elif isinstance(cell.value, float):
                    cell.number_format = '0.00'
                cell.alignment = Alignment(vertical='top')
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(48, max(14, max(len(str(c.value or '')) for c in col) + 2))
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def excel(project, root, group):
    """Export a single group's numeric results and reproducible settings."""
    from openpyxl import Workbook
    if not current(project, root, group)['results_current']:
        raise ValueError('定量結果がありません。現在の条件で再計算してください')
    book = Workbook()
    book.remove(book.active)
    _result_sheet(book, group, '定量結果')
    settings = book.create_sheet('解析条件')
    settings.append(['項目', '値'])
    for key, value in _conditions(project, group).items():
        settings.append([key, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value])
    return workbook_bytes(book)


def excel_all(project, root):
    """One workbook, one result tab per group, and shared per-tab analysis conditions.

    Every group must be current: never silently omit an unfinished measurement
    or export stale values alongside fresh ones.
    """
    import re
    from openpyxl import Workbook
    if not project.quantification_groups:
        raise ValueError('定量グループがありません。定量を開始して計算してください')
    rank = {p.panel_id: i for i, p in enumerate(sorted(project.panels, key=lambda p: p.display_order or 0))}
    groups = sorted(project.quantification_groups, key=lambda g: rank.get(g.panel_id, len(rank)))
    for group in groups:
        info = current(project, root, group)
        if not info['results_current']:
            panel = find(project.panels, 'panel_id', group.panel_id)
            raise ValueError(f"{panel.label or panel.panel_id}の定量を出力できません。{info.get('reason', '再計算してください')}")
    book = Workbook()
    book.remove(book.active)
    settings = book.create_sheet('解析条件')
    settings.append(['シート', '項目', '値'])
    used = {'解析条件'.casefold(), 'history'}
    for group in groups:
        panel = find(project.panels, 'panel_id', group.panel_id)
        capture = find(project.captures, 'capture_id', group.capture_id)
        exposure = f' ({capture.exposure_s:g}s)' if capture.exposure_s is not None else ''
        base = re.sub(r'[\\/*?:\[\]\x00-\x1f]', '_', (panel.label or panel.panel_id) + exposure).strip(" '") or '定量結果'
        title = base[:31].rstrip(" '")
        index = 2
        while title.casefold() in used:
            suffix = f' ({index})'
            title = base[:31-len(suffix)].rstrip(" '") + suffix
            index += 1
        used.add(title.casefold())
        _result_sheet(book, group, title)
        for key, value in _conditions(project, group).items():
            settings.append([title, key, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value])
    # Result tabs come first; the shared conditions tab stays at the end.
    book.move_sheet(settings, offset=len(groups))
    book.active = 0
    return workbook_bytes(book)
