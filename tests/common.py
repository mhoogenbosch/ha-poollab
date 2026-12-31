"""Helpers for the tests."""

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bluetooth_data_tools import monotonic_time_coarse
from habluetooth import BluetoothServiceInfoBleak

SERVICE_UUID = "a7ee04a9-507b-4910-a528-b619d5501924"


def make_service_info(
    address: str,
    name: str = "PoolLab",
    service_uuids: tuple[str, ...] = (SERVICE_UUID,),
    rssi: int = -60,
) -> BluetoothServiceInfoBleak:
    """Build an advertisement."""
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=rssi,
        manufacturer_data={},
        service_data={},
        service_uuids=list(service_uuids),
        source="AA:BB:CC:DD:EE:FF",
        device=BLEDevice(address, name, {}),
        advertisement=AdvertisementData(
            local_name=name,
            manufacturer_data={},
            service_data={},
            service_uuids=list(service_uuids),
            tx_power=None,
            rssi=rssi,
            platform_data=(),
        ),
        connectable=True,
        time=monotonic_time_coarse(),
        tx_power=None,
    )
