from __future__ import annotations

import pytest

from run_demo import load_packs
from runtime.engine import Engine
from runtime.models import C2APack, Case, SupportPack
from runtime.providers import MockProvider


@pytest.fixture
def packs() -> tuple[SupportPack, C2APack]:
    return load_packs()


@pytest.fixture
def mock() -> MockProvider:
    return MockProvider()


@pytest.fixture
def engine(packs, mock) -> Engine:
    return Engine(mock, *packs)


@pytest.fixture
def cases(packs) -> dict[str, Case]:
    support, c2a = packs
    return {case.id: case for case in [*support.cases, *c2a.cases]}
