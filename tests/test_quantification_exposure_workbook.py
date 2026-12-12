import csv
import io

from openpyxl import load_workbook
from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, compute, configure, start
from test_quantification_exposure_plot import plot_groups
from test_quantification_ui import distinct_exposures, quant_project  # noqa: F401
from wb import project as P


def export(client, project, ids, pairs, **overrides):
    return client.post(f'/api/quantification_exposure_workbook/{ids[0]}', json={
        'revision': project['project_revision'],
        'group_ids': ids[1:],
        'pairs': pairs,
        **overrides,
    })


def assert_comparison(source):
    book = load_workbook(source)
    try:
        assert book.sheetnames == ['露光比較', '露光情報']
        sheet = book['露光比較']
        assert sheet.freeze_panes == 'B3'
        assert (sheet['B1'].value, sheet['I1'].value) == ('1 秒 [C1]', '2 秒 [C2]')
        assert tuple(c.value for c in sheet[3]) == (
            1, 1, 66000, 100, 60000, 0, 60000, None,
            3, 186000, 100, 180000, 0, 180000, None,
        )
        assert sheet['O4'].value == '飽和' and sheet['N4'].value is None
        assert sheet['J4'].data_type == 'n' and sheet['J4'].value == 329340
        assert sheet['L4'].value is None and sheet['M4'].value == 4
        assert sheet['O5'].value == '対応未指定' and sheet['I5'].value is None
        assert sheet['G5'].value == -1200
        assert [book['露光情報'][cell].value for cell in ('B2', 'C2', 'D2', 'C3')] == ['C1', 1, '基準', 2]
    finally:
        book.close()


def test_exposure_workbook_aligns_only_explicit_lanes_and_preserves_original_outputs(distinct_exposures):
    root, client, project = distinct_exposures
    project, ids = plot_groups(client, project)
    csv_paths = [f'/api/quantification_csv/{gid}' for gid in ids]
    raw_csv_before = [client.get(path).content for path in csv_paths]
    assert list(csv.reader(io.StringIO(raw_csv_before[0].decode('utf-8-sig'))))
    saved = P.locate(root).read_bytes()
    response = export(client, project, ids, {'1': {ids[1]: 3}, '2': {ids[1]: 2}})
    assert response.status_code == 200, response.text if not response.is_success else ''
    assert response.headers['content-disposition'] == 'attachment; filename="quantification-exposure-comparison.xlsx"'
    assert_comparison(io.BytesIO(response.content))
    assert [client.get(path).content for path in csv_paths] == raw_csv_before
    assert P.locate(root).read_bytes() == saved
    assert client.get('/api/project').json() == project
    existing = client.get('/api/quantification_excel')
    assert existing.status_code == 200
    legacy = load_workbook(io.BytesIO(existing.content))
    assert '露光比較' not in legacy.sheetnames
    legacy.close()


def test_exposure_workbook_records_missing_excluded_and_unknown_time(distinct_exposures):
    root, client, project = distinct_exposures
    location = P.locate(root)
    stored = P.load_project(location)
    stored.captures[1].exposure_s = None
    P.save_project(stored, location, stored.project_revision)
    project, ids = plot_groups(client, client.get('/api/project').json())
    project = configure(client, project, ids[0], lanes=[dict(LANES[0], excluded=True), *LANES[1:]])
    project = compute(client, project, ids[0])
    response = export(client, project, ids, {'1': {ids[1]: 3}, '2': {ids[1]: 999}})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    sheet = book['露光比較']
    assert [sheet[c].value for c in ('G3', 'H3', 'L3', 'N3', 'O3')] == [None, '除外', 180000, None, '露光時間不明']
    assert [sheet[c].value for c in ('I4', 'N4', 'O4')] == [999, None, '露光時間不明・レーンなし']
    assert book['露光情報']['C3'].value is None
    book.close()


def test_exposure_workbook_rejects_duplicate_capture_mappings_and_stale_revision(distinct_exposures):
    _, client, project = distinct_exposures
    project, ids = plot_groups(client, project)
    project, duplicate = start(client, project, capture_id='C2')
    assert export(client, project, [*ids, duplicate['group_id']], {}).status_code == 422
    assert export(client, project, ids, {'1': {ids[1]: 3}, '2': {ids[1]: 3}}).status_code == 422
    assert export(client, project, ids, {'999': {ids[1]: 3}}).status_code == 422
    assert export(client, project, ids, {}, revision=project['project_revision'] - 1).status_code == 409
    response = export(client, project, [ids[0], duplicate['group_id']], {'1': {duplicate['group_id']: 1}})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    sheet = book['露光比較']
    assert sheet['J3'].value is None and sheet['N3'].value is None
    assert '計算' in sheet['O3'].value
    book.close()


def test_exposure_workbook_sorts_non_anchor_exposure_first_and_does_not_use_stale_raw(distinct_exposures):
    root, client, project = distinct_exposures
    project, ids = plot_groups(client, project)
    (root / 'synthetic-second.raw16.tif').unlink()
    response = export(client, project, ids[::-1], {'1': {ids[0]: 3}})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    sheet = book['露光比較']
    assert [sheet[c].value for c in ('B1', 'I1', 'B3', 'G3', 'I3', 'J3', 'N3')] == [
        '1 秒 [C1]', '2 秒 [C2]', 3, -1200, 1, None, None,
    ]
    assert '元画像' in sheet['O3'].value
    book.close()


def test_browser_downloads_the_exposure_comparison_workbook(distinct_exposures):
    root, client, project = distinct_exposures
    project, _ = plot_groups(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_text('Excelで露光を横並び比較', exact=True).click()
        panel = page.get_by_test_id('exposure-workbook')
        download = panel.get_by_role('button', name='比較Excelをダウンロード')
        expect(download).to_be_disabled()
        panel.get_by_role('checkbox').check()
        selects = panel.get_by_role('combobox')
        expect(selects.nth(0)).to_have_value('')
        selects.nth(0).select_option('3')
        assert selects.nth(1).locator('option[value="3"]').evaluate('option => option.disabled')
        selects.nth(1).select_option('2')
        with page.expect_download() as event:
            download.click()
        assert event.value.suggested_filename == 'quantification-exposure-comparison.xlsx'
        with event.value.path().open('rb') as downloaded:
            assert_comparison(downloaded)
    assert client.get('/api/project').json() == project
