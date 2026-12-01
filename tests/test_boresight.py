import json

import pytest

from config import BORESIGHT_MAX_OFFSET
from turret.boresight import Boresight, CENTER


def test_defaults_to_center_without_file(tmp_path) -> None:
    assert Boresight(str(tmp_path / 'cal.json')).point() == CENTER


def test_set_persists_across_restarts(tmp_path) -> None:
    path = str(tmp_path / 'cal.json')
    Boresight(path).set(0.55, 0.43)
    assert Boresight(path).point() == (0.55, 0.43)


def test_clamps_to_max_offset(tmp_path) -> None:
    b = Boresight(str(tmp_path / 'cal.json'))
    assert b.set(0.99, 0.0) == pytest.approx((0.5 + BORESIGHT_MAX_OFFSET, 0.5 - BORESIGHT_MAX_OFFSET))


def test_corrupt_file_falls_back_to_center(tmp_path) -> None:
    path = tmp_path / 'cal.json'
    path.write_text('{not json')
    assert Boresight(str(path)).point() == CENTER
    path.write_text(json.dumps({'boresight': 'nope'}))
    assert Boresight(str(path)).point() == CENTER


def test_reset(tmp_path) -> None:
    b = Boresight(str(tmp_path / 'cal.json'))
    b.set(0.6, 0.6)
    assert b.reset() == CENTER
