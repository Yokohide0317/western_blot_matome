"""Read-only analyses of stored measurements, separate from RAW results."""
from math import isfinite

from pydantic import BaseModel, ConfigDict, PositiveInt

from wb import quantification as Q


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int


class NormalizationRequest(AnalysisRequest):
    control_group_id: str
    pairs: dict[int, PositiveInt]


class RelativeRequest(AnalysisRequest):
    reference_lane_id: PositiveInt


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
