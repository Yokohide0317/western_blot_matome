"""Read-only workbook for explicitly matched lanes across exposures."""
from pathlib import Path

from openpyxl import Workbook
from pydantic import Field, PositiveInt

from wb import quantification as Q
from wb.model import Project, QuantificationGroup
from wb.quantification_analysis import AnalysisRequest, ExposureSelection, current_rows, eligible_signal, selected_exposures


class ExposureWorkbookRequest(AnalysisRequest):
    group_ids: list[str] = Field(min_length=1, max_length=127)
    pairs: dict[PositiveInt, dict[str, PositiveInt]] = Field(default_factory=dict)


def _validate_pairs(anchor, group_ids, pairs):
    if pairs.keys() - {lane.lane_id for lane in anchor.lanes}:
        raise ValueError('基準の定量グループにあるレーンを指定してください')
    seen = set()
    for mapping in pairs.values():
        if mapping.keys() - group_ids:
            raise ValueError('比較対象に選んだ定量グループを指定してください')
        if seen.intersection(mapping.items()):
            raise ValueError('比較対象の各レーンは1回だけ指定してください')
        seen.update(mapping.items())


def _comparison_cells(rows, error, lane_id, seconds):
    raw = rows.get(lane_id, {})
    value, reason = eligible_signal(rows, error, lane_id) if lane_id is not None else (None, '対応未指定')
    if seconds is None:
        value = None
        reason = '露光時間不明' if reason is None else f'露光時間不明・{reason}'
    return [lane_id, raw.get('raw_sum'), raw.get('background_mean'), raw.get('net_signal'),
            raw.get('saturated_pixels'), value, reason]


def exposure_workbook(project: Project, root: Path, anchor: QuantificationGroup, request: ExposureWorkbookRequest) -> bytes:
    selections = [ExposureSelection(group_id=gid) for gid in [anchor.group_id, *request.group_ids]]
    exposures = selected_exposures(project, anchor.panel_id, selections)
    _validate_pairs(anchor, set(request.group_ids), request.pairs)

    book = Workbook()
    sheet = book.active
    sheet.title = '露光比較'
    sheet.freeze_panes = 'B3'
    settings = book.create_sheet('露光情報')
    settings.append(['定量グループID', '撮影ID', '露光時間（秒）', '対応の基準'])
    labels = ['基準レーン']
    columns = [None]
    resolved = []
    for group, _, seconds in exposures:
        base = group.group_id == anchor.group_id
        title = f'{seconds:g} 秒' if seconds is not None else '露光時間不明'
        columns.extend([f'{title} [{group.capture_id}]', *([None] * 6)])
        labels.extend(['レーン', '積分強度', '背景平均', '保存した背景補正後', '飽和画素数', '比較用強度', '無効理由'])
        settings.append([group.group_id, group.capture_id, seconds, '基準' if base else None])
        rows, error = current_rows(project, root, group)
        resolved.append((group.group_id, base, seconds, rows, error))
    sheet.append(columns)
    sheet.append(labels)
    for lane in anchor.lanes:
        cells = [lane.lane_id]
        mapping = request.pairs.get(lane.lane_id, {})
        for group_id, base, seconds, rows, error in resolved:
            lane_id = lane.lane_id if base else mapping.get(group_id)
            cells.extend(_comparison_cells(rows, error, lane_id, seconds))
        sheet.append(cells)
    return Q.workbook_bytes(book)
