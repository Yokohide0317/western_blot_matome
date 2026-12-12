import io

from PIL import Image
from playwright.sync_api import expect

from wb import project as P
from test_app_ui import browser_page
from test_quantification_api import LANES, configure, quant_project, start  # noqa: F401


def prepare(client, project):
    project, group = start(client, project)
    gid = group['group_id']
    return configure(client, project, gid, lanes=LANES), gid


def assert_overlay(png):
    with Image.open(png) as image:
        assert image.format == 'PNG' and image.mode == 'RGB'
        assert image.size == (96, 64)
        assert image.getpixel((6, 24)) == (0, 210, 220)
        assert image.getpixel((6, 4)) == (255, 181, 36)
        assert image.getpixel((9, 26)) == (3, 3, 3)


def test_overlay_uses_saved_boxes_and_does_not_edit_source(quant_project):
    _, client, project, _, source = quant_project
    project, gid = prepare(client, project)
    before = source.read_bytes()
    response = client.get(f'/api/quantification_overlay/{gid}.png')
    assert response.status_code == 200, response.text if not response.is_success else ''
    assert response.headers['content-disposition'] == 'attachment; filename="quantification-rois.png"'
    assert_overlay(io.BytesIO(response.content))
    assert source.read_bytes() == before
    assert client.get('/api/project').json() == project
    source.unlink()
    assert client.get(f'/api/quantification_overlay/{gid}.png').status_code == 422


def test_rotated_overlay_places_boxes_in_saved_coordinate_frame(quant_project):
    root, client, project, _, _ = quant_project
    project, gid = prepare(client, project)
    location = P.locate(root)
    stored = P.load_project(location)
    group = stored.quantification_groups[0]
    group.roi_rotation_deg = 90
    for lane, x in zip(group.lanes, (6, 26, 46)):
        lane.x = lane.background_x = x
    P.save_project(stored, location, stored.project_revision)
    response = client.get(f'/api/quantification_overlay/{gid}.png')
    assert response.status_code == 200
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (64, 96)
        assert image.getpixel((26, 24)) == (0, 210, 220)
        assert image.getpixel((26, 4)) == (255, 181, 36)
        # RAW coordinate (20, 48), away from any ROI, maps to (15, 20).
        assert image.getpixel((15, 20)) == (0, 0, 0)


def test_browser_downloads_overlay_before_computing(quant_project):
    root, client, project, _, _ = quant_project
    project, _ = prepare(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        link = page.get_by_role('link', name='定量枠付きPNG')
        expect(link).to_be_visible()
        with page.expect_download() as download:
            link.click()
        assert download.value.suggested_filename == 'quantification-rois.png'
        assert_overlay(download.value.path())
    assert client.get('/api/project').json() == project
