"""Fixtures for the tests."""

from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from functools import partial
import time
from types import SimpleNamespace
from unittest.mock import patch

from freezegun import freeze_time
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.poollab_local.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from tests.fakes import ADDRESS, FakePoolLab
from tests.fakes2 import FakePoolLab2

# Wrapped, because freezegun replaces the bare function in every module.
REAL_MONOTONIC = partial(time.monotonic)

type Press = Callable[[str], Awaitable[None]]


@pytest.fixture
def freezer() -> Generator[FrozenDateTimeFactory]:
    """Freeze the time on a summer day."""
    with freeze_time("2026-07-01T10:00:00+00:00") as frozen:
        yield frozen


@pytest.fixture(autouse=True)
async def _environment(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    enable_bluetooth: None,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Load custom integrations, with the house in Amsterdam: local time is 12:00."""
    # Timeouts must run out, also while the time is frozen.
    monkeypatch.setattr(hass.loop, "time", REAL_MONOTONIC)
    monkeypatch.setattr("custom_components.poollab_local.device.RETRY_DELAY", 0)
    await hass.config.async_set_time_zone("Europe/Amsterdam")


@contextmanager
def in_the_room(device: FakePoolLab) -> Generator[None]:
    """Let Home Assistant meet the device."""
    bluetooth = "homeassistant.components.bluetooth"
    with (
        patch(
            "custom_components.poollab_local.client.establish_connection",
            device.connect,
        ),
        patch(f"{bluetooth}.async_last_service_info", lambda *_, **__: device.info),
        patch(
            f"{bluetooth}.async_ble_device_from_address",
            lambda *_, **__: device.info and device.info.device,
        ),
        patch(
            f"{bluetooth}.async_scanner_by_source",
            lambda *_: SimpleNamespace(name="Pool proxy"),
        ),
    ):
        yield


@pytest.fixture
def poollab() -> Generator[FakePoolLab]:
    """Put a PoolLab in the room, switched off."""
    device = FakePoolLab()
    with in_the_room(device):
        yield device


@pytest.fixture
def poollab2() -> Generator[FakePoolLab2]:
    """Put a PoolLab 2.0 in the room, switched off."""
    device = FakePoolLab2()
    with in_the_room(device):
        yield device


@pytest.fixture
def entry2(hass: HomeAssistant) -> MockConfigEntry:
    """Return the config entry of a PoolLab 2.0, not set up yet."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id=ADDRESS,
        title="PoolLab2",
        data={"address": ADDRESS, "model": "2.0"},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup2(
    hass: HomeAssistant, entry2: MockConfigEntry, poollab2: FakePoolLab2
) -> Callable[[], Awaitable[None]]:
    """Return a function that sets up the PoolLab 2.0."""

    async def run() -> None:
        assert await hass.config_entries.async_setup(entry2.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    return run


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return the config entry, not set up yet."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id=ADDRESS,
        title="PoolLab",
        data={"address": ADDRESS},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup(
    hass: HomeAssistant, entry: MockConfigEntry, poollab: FakePoolLab
) -> Callable[[], Awaitable[None]]:
    """Return a function that sets up the entry and waits for the startup read."""

    async def run() -> None:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

    return run


@pytest.fixture
def entity_id(hass: HomeAssistant) -> Callable[[str, str], str]:
    """Return a function that finds an entity by its unique ID."""

    def find(platform: str, suffix: str) -> str:
        found = er.async_get(hass).async_get_entity_id(
            platform, DOMAIN, f"{ADDRESS}_{suffix}"
        )
        assert found, f"no {platform} {suffix}"
        return found

    return find


@pytest.fixture
def press(hass: HomeAssistant, entity_id: Callable[[str, str], str]) -> Press:
    """Return a function that presses a button."""

    async def run(suffix: str) -> None:
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id("button", suffix)},
            blocking=True,
        )
        await hass.async_block_till_done()

    return run
