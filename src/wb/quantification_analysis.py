"""Read-only analyses of stored measurements, separate from RAW results."""
from math import isfinite

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from wb import quantification as Q


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int


class NormalizationRequest(AnalysisRequest):
    control_group_id: str
    pairs: dict[int, PositiveInt]


class RelativeRequest(AnalysisRequest):
    reference_lane_id: PositiveInt


class ExposureSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id: str
    lane_id: PositiveInt | None = None


class ExposurePlotRequest(AnalysisRequest):
    selections: list[ExposureSelection] = Field(min_length=2, max_length=128)


def current_rows(project, root, group):
    if group is None:
        return {}, 'グループなし'
    state = Q.current(project, root, group)
    if not state['results_current']:
        return {}, state['reason']
    return {row['lane_id']: row for row in group.results['rows']}, None


def eligible_signal(rows, error, lane_id):
    if error:
        return None, error
    row = rows.get(lane_id)
    if row is None:
        return None, 'レーンなし'
    if row.get('status') == 'excluded':
        return None, '除外'
    if row.get('status') == 'saturated' or row.get('saturated_pixels', 0):
        return None, '飽和'
    value = row.get('net_signal')
    if row.get('status') != 'ok' or not isinstance(value, (int, float)) or not isfinite(value):
        return None, '有効な強度なし'
    return value, None


def ratio(numerator, denominator):
    if denominator == 0:
        return None, 'ゼロ除算'
    value = numerator / denominator
    return (value, None) if isfinite(value) else (None, '有効な比を計算できません')


def normalization(project, root, target, control, pairs):
    target_rows, target_error = current_rows(project, root, target)
    control_rows, control_error = current_rows(project, root, control)
    results = []
    for lane in target.lanes:
        control_id = pairs.get(lane.lane_id)
        signal, target_reason = eligible_signal(target_rows, target_error, lane.lane_id)
        base, control_reason = eligible_signal(control_rows, control_error, control_id)
        value = None
        if target_reason:
            reason = f'対象: {target_reason}'
        elif control_id is None:
            reason = '対応未指定'
        elif control_reason:
            reason = f'コントロール: {control_reason}'
        else:
            value, reason = ratio(signal, base)
        results.append(dict(lane_id=lane.lane_id, control_lane_id=control_id, value=value, reason=reason))
    return results


def relative_values(project, root, group, reference_lane_id):
    rows, error = current_rows(project, root, group)
    baseline, reference_reason = eligible_signal(rows, error, reference_lane_id)
    results = []
    for lane in group.lanes:
        signal, target_reason = eligible_signal(rows, error, lane.lane_id)
        value, percent = None, None
        if target_reason:
            reason = f'対象: {target_reason}'
        elif reference_reason:
            reason = f'基準: {reference_reason}'
        else:
            value, reason = ratio(signal, baseline)
            if value is not None:
                percent = value * 100
                if not isfinite(percent):
                    value, percent, reason = None, None, '有効な百分率を計算できません'
        results.append(dict(lane_id=lane.lane_id, value=value, percent=percent, reason=reason))
    return results


def selected_exposures(project, panel_id, selections):
    """Resolve only explicitly selected groups; a capture cannot appear twice."""
    groups = {g.group_id: g for g in project.quantification_groups if g.panel_id == panel_id}
    captures = {c.capture_id: c for c in project.captures}
    seen = set()
    resolved = []
    for selection in selections:
        group = groups.get(selection.group_id)
        if group is None:
            raise ValueError('同じ段にある定量グループを選んでください')
        if group.capture_id in seen:
            raise ValueError('同じ露光から選べる定量グループは1件です')
        seen.add(group.capture_id)
        capture = captures.get(group.capture_id)
        seconds = capture.exposure_s if capture else None
        if seconds is not None and (not isfinite(seconds) or seconds <= 0):
            seconds = None
        resolved.append((group, selection, seconds))
    return sorted(resolved, key=lambda item: (item[2] is None, item[2] or 0, item[0].capture_id))


def exposure_points(project, root, anchor, selections):
    points = []
    for group, selection, seconds in selected_exposures(project, anchor.panel_id, selections):
        rows, error = current_rows(project, root, group)
        lane = selection.lane_id
        if lane is None:
            value, reason = None, '対応未指定'
        else:
            value, reason = eligible_signal(rows, error, lane)
        if seconds is None:
            value = None
            reason = '露光時間不明' if reason is None else f'露光時間不明・{reason}'
        points.append(dict(group_id=group.group_id, capture_id=group.capture_id, exposure_s=seconds,
                           lane_id=lane, value=value, reason=reason))
    return points
